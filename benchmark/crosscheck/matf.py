"""AIG extension for the frozen, registered MATF kernels only."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import random
import subprocess

from ispopt.intcode import compile_body, parse

from .__main__ import native_values
from .aig import AIG, Unsupported, WIDTH, constant, literal
from .translate import Translator


ROOT = Path(__file__).resolve().parents[2]
FROZEN = ROOT / "benchmark/matf/frozen.json"
ORIGINAL = "benchmark/matf/original.c"
LOCKS = {
    "direct1": "r3_2.c",
    "system1": "r3_1.c",
    "direct2": "r3_2.c",
    "system2": "r3_1.c",
}
SEED = 418912
RANDOM_CHECKS = 4096


class MatfAIG(AIG):
    def __init__(self):
        super().__init__(19, 10)
        # The extra slots for the cut flag are structurally unused.
        self.input_count = 18 * self.precision + 1
        self.variable_divisions = 0

    def pixel(self, index):
        if index == 18:
            return ((2 * self.input_count),) + (0,) * (WIDTH - 1)
        if index > 18:
            return constant(0)
        return super().pixel(index)

    def absolute(self, value):
        return self.choose(value[-1], self.subtract(constant(0), value), value)

    def variable_division(self, numerator, divisor, remainder_only):
        self.variable_divisions += 1
        magnitude = self.absolute(numerator)
        denominator = self.absolute(divisor)
        remainder = constant(0)
        quotient_bits = []
        # Before each step remainder < denominator for nonzero divisor.
        # The 32-bit shift can hold twice the largest valid remainder plus one.
        for bit in reversed(magnitude):
            remainder = (bit,) + remainder[:-1]
            fits = self.less(remainder, denominator, signed=False) ^ 1
            quotient_bits.append(fits)
            remainder = self.choose(
                fits, self.subtract(remainder, denominator), remainder
            )
        if remainder_only:
            result, neg = remainder, numerator[-1]
        else:
            result, neg = (
                tuple(reversed(quotient_bits)),
                self.xor(numerator[-1], divisor[-1]),
            )
        return self.choose(neg, self.subtract(constant(0), result), result)


class MatfTranslator(Translator):
    def __init__(self):
        super().__init__(25, 10)
        self.circuit = MatfAIG()

    def binary(self, op, left, right):
        if op in ("/", "%") and literal(right) is None:
            return self.circuit.variable_division(left, right, op == "%")
        return super().binary(op, left, right)


def validation_vectors():
    rng = random.Random(SEED)
    levels = (0, 1, 5, 8, 14, 40, 47, 64, 68, 74, 78, 90, 128, 511, 512, 1022, 1023)
    directed = []
    for cut in (0, 1):
        for a in levels:
            for b in levels:
                directed.append([a] * 9 + [b] * 9 + [cut] + [0] * 6)
        for phase in (0, 1):
            pattern = [1023 * ((i + j + phase) % 2) for i in range(3) for j in range(3)]
            directed.append(pattern + [1023 - p for p in pattern] + [cut] + [0] * 6)
        for value in (0, 512, 1023):
            for i in range(18):
                samples = [value] * 18
                samples[i] = 1023 if value < 1023 else 0
                directed.append(samples + [cut] + [0] * 6)
    vectors = directed.copy()
    for i in range(RANDOM_CHECKS):
        selection = i % 4
        if selection == 0:
            patch = [rng.randrange(1024) for _ in range(18)]
        elif selection == 1:
            patch = [rng.choice(levels) for _ in range(18)]
        else:
            pivot = rng.randrange(1024)
            temporal = rng.randint(-48, 48)
            span = 16 if selection == 2 else 96
            patch = [
                min(
                    1023,
                    max(
                        0,
                        pivot + (temporal if j >= 9 else 0) + rng.randint(-span, span),
                    ),
                )
                for j in range(18)
            ]
        vectors.append(patch + [rng.randrange(2)] + [0] * 6)
    return vectors, len(directed)


def measure(body, t, compiler):
    native, _ = compile_body(body, 5, 5)
    fn = parse(f"int candidate(const int *p, int t) {{\n{body}\n}}")
    translator = MatfTranslator()
    live, outputs = translator.block(fn.body, {"t": constant(t)})
    if live != 0:
        raise Unsupported("cannot establish that every path returns")
    circuit = translator.circuit
    vectors, directed = validation_vectors()
    simulated = circuit.simulate(outputs, vectors)
    fixed = (
        f"\nstatic int configured(const int *p, int) {{ return candidate(p, {t}); }}\n"
    )
    actual = native_values(native + fixed, "configured", 5, vectors, compiler)
    if len(actual) != len(simulated):
        raise Unsupported(
            f"native runner returned {len(actual)} of {len(simulated)} results"
        )
    for i, (expected, observed) in enumerate(zip(actual, simulated)):
        if observed != expected:
            raise Unsupported(
                f"validation vector {i} disagreed (native={expected}, AIG={observed})"
            )
    metrics = circuit.measurements(outputs, 5)
    return {
        "status": "measured",
        "and_nodes": metrics["and_nodes"],
        "and_depth": metrics["and_depth"],
        "data_dependent_divisions": circuit.variable_divisions,
        "connected_input_bits": sum(
            node <= circuit.input_count for node in circuit.reachable(outputs)
        ),
        "validation": {
            "seed": SEED,
            "directed": directed,
            "random": RANDOM_CHECKS,
            "native_ubsan": True,
        },
    }


def read_locked():
    frozen_bytes = FROZEN.read_bytes()
    frozen = json.loads(frozen_bytes)
    original = frozen["source_sha256"][ORIGINAL]
    registered = {
        "original": (ROOT / ORIGINAL, original, frozen["reference_resource"]),
    }
    for group, expected in LOCKS.items():
        folder = ROOT / ".runs/matf" / group
        lock = json.loads((folder / "state.json").read_bytes())["locked"]
        if lock["source"] != expected:
            raise ValueError(f"{group}: unexpected locked candidate {lock['source']}")
        registered[group] = (folder / expected, lock["sha256"], lock["cost"])
    records = {}
    for group, (path, digest, score) in registered.items():
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError(f"{group}: source SHA-256 mismatch")
        records[group] = {
            "source": str(path.relative_to(ROOT)),
            "sha256": digest,
            "main_locked_total": score["total"],
            "levels": {},
            "body": raw.decode("utf-8"),
        }
    return frozen, hashlib.sha256(frozen_bytes).hexdigest(), records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="clang++")
    args = parser.parse_args()
    frozen, frozen_sha, records = read_locked()

    def test(job):
        group, t, body = job
        try:
            result = measure(body, t, args.compiler)
        except (OSError, ValueError, RecursionError, subprocess.SubprocessError) as exc:
            reason = str(exc)
            if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
                reason = "\n".join(exc.stderr.strip().splitlines()[:4])
            result = {"status": "unmeasurable", "reason": reason}
        return group, t, result

    bodies = {group: record.pop("body") for group, record in records.items()}
    jobs = [
        (group, t, body)
        for group, body in bodies.items()
        for t in frozen["level_noise"]
    ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for group, t, result in pool.map(test, jobs):
            records[group]["levels"][str(t)] = result
    output = {
        "method": "structural-aig-matf-v1",
        "frozen_sha256": frozen_sha,
        "thresholds": frozen["level_noise"],
        "records": records,
    }
    print(json.dumps(output, indent=2))
    return int(
        any(
            r["status"] != "measured"
            for row in records.values()
            for r in row["levels"].values()
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
