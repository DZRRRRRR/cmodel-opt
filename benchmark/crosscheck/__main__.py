"""Run the structural AIG measurement and require native differential checks."""

import argparse
import hashlib
import json
from pathlib import Path
import random
import subprocess
import tempfile

from ispopt.intcode import compile_body

from .aig import Unsupported
from .translate import make_circuit


SIZES = {"gauss5": 5, "bayer-green": 5, "median3": 3}
PRECISION = 10
SEED = 48061
RANDOM_CHECKS = 4096


def validation_vectors(size):
    count = size * size
    peak = (1 << PRECISION) - 1
    rng = random.Random(SEED)
    levels = [0, 1, 2, 255, 256, 511, 512, 513, 1021, 1022, 1023]
    edges = [[x] * count for x in levels]
    edges.extend(
        [[0, peak][(i + j + phase) % 2] for i in range(size) for j in range(size)]
        for phase in (0, 1)
    )
    for axis in (0, 1):
        for cutoff in range(1, size):
            for reverse in (0, 1):
                edges.append(
                    [
                        peak * ((i if axis == 0 else j) >= cutoff) ^ (peak * reverse)
                        for i in range(size)
                        for j in range(size)
                    ]
                )
    for baseline, impulse in ((0, peak), (peak, 0), (511, 512), (512, 511)):
        for i in range(count):
            pattern = [baseline] * count
            pattern[i] = impulse
            edges.append(pattern)
    random_vectors = [
        [rng.randrange(peak + 1) for _ in range(count)]
        for _ in range(RANDOM_CHECKS // 2)
    ]
    for i in range(RANDOM_CHECKS // 2):
        choices = (0, peak) if i % 2 else levels
        random_vectors.append([rng.choice(choices) for _ in range(count)])
    return edges + random_vectors, len(edges)


def native_values(source, name, size, vectors, compiler):
    driver = f"""
#include <climits>
#include <iostream>
static_assert(sizeof(int) * CHAR_BIT == 32);
static_assert((-2 >> 1) == -1);
{source}
int main() {{
    int p[{size * size}];
    while (std::cin >> p[0]) {{
        for (int i = 1; i < {size * size}; ++i) {{
            if (!(std::cin >> p[i])) return 2;
        }}
        std::cout << {name}(p, 0) << '\\n';
    }}
}}
"""
    with tempfile.TemporaryDirectory(prefix="isp-aig-") as work:
        cpp = Path(work) / "native.cpp"
        exe = Path(work) / "native"
        cpp.write_text(driver)
        subprocess.run(
            [
                compiler,
                "-std=c++17",
                "-O2",
                "-fsanitize=undefined",
                "-fno-sanitize-recover=all",
                str(cpp),
                "-o",
                str(exe),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        result = subprocess.run(
            [str(exe)],
            input="\n".join(" ".join(map(str, p)) for p in vectors) + "\n",
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
    return [int(line) for line in result.stdout.splitlines()]


def measure(module, source_bytes, *, body=False, compiler="clang++"):
    size = SIZES[module]
    source = source_bytes.decode("utf-8")
    if body:
        native, _ = compile_body(source, size, size)
        source = f"int candidate(const int *p, int t) {{\n{source}\n}}"
    else:
        source = source.removeprefix("#pragma once\n")
        native = source
    name, circuit, outputs = make_circuit(source, size, size, PRECISION)
    vectors, edge_count = validation_vectors(size)
    simulated = circuit.simulate(outputs, vectors)
    actual = native_values(native, name, size, vectors, compiler)
    if len(actual) != len(simulated):
        raise Unsupported(
            f"native runner returned {len(actual)} of {len(simulated)} results"
        )
    for i, (expected, observed) in enumerate(zip(actual, simulated)):
        if observed != expected:
            raise Unsupported(
                f"validation vector {i} disagreed (native={expected}, AIG={observed})"
            )
    return {
        "status": "measured",
        "source_sha256": hashlib.sha256(source_bytes).hexdigest(),
        "validation": {
            "seed": SEED,
            "directed": edge_count,
            "random": RANDOM_CHECKS,
            "native_ubsan": True,
        },
        **circuit.measurements(outputs, size),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("module", choices=SIZES)
    parser.add_argument(
        "source", nargs="?", type=Path, help="defaults to the module baseline"
    )
    parser.add_argument(
        "--body", action="store_true", help="treat source as a raw candidate body"
    )
    parser.add_argument("--compiler", default="clang++")
    args = parser.parse_args()
    if args.body and args.source is None:
        parser.error("--body requires a source file")
    source = (
        args.source
        or Path(__file__).resolve().parent.parent / "refs" / f"{args.module}.h"
    )
    result = {
        "module": args.module,
        "input_bits": PRECISION,
        "t": 0,
        "method": "structural-aig-v1",
    }
    try:
        result.update(
            measure(
                args.module, source.read_bytes(), body=args.body, compiler=args.compiler
            )
        )
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError) as exc:
        if isinstance(exc, subprocess.CalledProcessError):
            reason = "\n".join(exc.stderr.strip().splitlines()[:4]) or str(exc)
        else:
            reason = str(exc)
        result.update(status="unmeasurable", reason=reason)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result["status"] != "measured")


if __name__ == "__main__":
    raise SystemExit(main())
