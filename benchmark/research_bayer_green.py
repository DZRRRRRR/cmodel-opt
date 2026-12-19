"""Offline, manually authored Bayer Green deep-research example.

Run from the repository root with `python3 -m benchmark.research_bayer_green`.
Add `--check` to require the expected decision and measured results.

Requires Python and a C++17 compiler on PATH. No model endpoint or dataset is used.
The original C++ header is compiled after both experiments have been registered.
The handoff covers only the declared arithmetic slice. It does not measure
engineering cost or qualify a complete Bayer Green replacement.
"""

import argparse
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from ispopt.workflow import lead


ROOT = Path.cwd()
SOURCE = ROOT / "benchmark/refs/bayer-green.h"
OUTPUT = ROOT / ".runs/bayer-deep-check"
LOW, HIGH = 960, 1023
LIMIT = 1023
GRAPH = {
    "version": 1,
    "output": "flat_colour_tie",
    "nodes": [
        {
            "id": "flat_colour_tie",
            "kind": "map",
            "inputs": ["horizontal_green", "vertical_green"],
            "bits": 10,
            "signed": False,
            "body": "return (p[0] + p[1] + 1) / 2;",
        }
    ],
}
CONFIG = {
    "version": 2,
    "depth": "deep",
    "brief": "Preserve the public Bayer Green flat-colour directional-tie arithmetic.",
    "lead": "local",
    "maxActionsPerRound": 5,
}
TARGET = {
    "kind": "node",
    "node": "flat_colour_tie",
    "bindings": {"x": "p[0]", "y": "p[1]"},
    "variables": {"x": [LOW, HIGH], "y": [LOW, HIGH]},
}
MECHANISMS = (
    (
        "Carry-separated rounded mean",
        "Decompose x+y as 2*(x&y)+(x^y), then round the residual term once.",
        "The XOR low bit is the parity of the sum and carries its only rounding increment.",
        "result = (x & y) + ((x ^ y) >> 1) + ((x ^ y) & 1)",
    ),
    (
        "Independently rounded directional weights",
        "Round each half weight before adding, with the original saturated 10-bit output.",
        "Independent half-weight rounding can be moved before addition without changing the result.",
        "result = min(1023, ((x + 1) >> 1) + ((y + 1) >> 1))",
    ),
)
UNGUARDED_PATCHES = (
    (
        "unequal direction costs",
        {11: 960, 13: 962, 7: 1022, 17: 1022},
        "dv=0 < dh=2 selects the vertical branch",
    ),
    (
        "equal costs but nonzero color corrections",
        {11: 960, 13: 960, 7: 960, 17: 960, 12: 1},
        "dh=dv=2 but ch=cv=2 must remain in the tie numerator",
    ),
)


def _compile_original():
    compiler = shutil.which("clang++") or shutil.which("g++")
    if compiler is None:
        raise RuntimeError("a C++17 compiler is required")
    probes = []
    for _, patch, _ in UNGUARDED_PATCHES:
        assignment = " ".join(f"p[{port}]={value};" for port, value in patch.items())
        probes.append(
            "{ int p[25]={}; "
            + assignment
            + " std::cout << reference(p, 0) << '\\n'; }"
        )
    harness = f"""
#include <iostream>
#include "benchmark/refs/bayer-green.h"
int main() {{
    for (int x={LOW}; x<={HIGH}; x++) {{
        for (int y={LOW}; y<={HIGH}; y++) {{
            int p[25] = {{}};
            p[11] = p[13] = x;
            p[7] = p[17] = y;
            std::cout << reference(p, 0) << '\\n';
        }}
    }}
    {"".join(probes)}
}}
"""
    with TemporaryDirectory() as directory:
        binary = Path(directory) / "bayer_check"
        subprocess.run(
            [
                compiler,
                "-std=c++17",
                "-O2",
                "-I",
                str(ROOT),
                "-x",
                "c++",
                "-",
                "-o",
                str(binary),
            ],
            input=harness,
            text=True,
            check=True,
        )
        execution = subprocess.run(
            [str(binary)], text=True, capture_output=True, check=True
        )
    outputs = [int(value) for value in execution.stdout.splitlines()]
    if len(outputs) != (HIGH - LOW + 1) ** 2 + len(probes):
        raise ValueError("original C++ harness returned an unexpected result count")
    return outputs[: -len(probes)], outputs[-len(probes) :]


def _registrations():
    plans, ideas = [], []
    for mechanism, model, assumption, code in MECHANISMS:
        plan = {"action": "program", "target": TARGET, "code": code, "tolerance": 0}
        plans.append(plan)
        ideas.append(
            {
                "action": "hypothesis",
                "parents": [],
                "nodes": ["flat_colour_tie"],
                "focus": "flat_colour_tie",
                "observation": "Both directional green differences and both color corrections vanish on the declared patch slice.",
                "mechanism": mechanism,
                "principle": "Only the original directional-tie average remains on the declared slice.",
                "model": model,
                "assumption": assumption,
                "prediction": "The simplified expression equals the original on every declared pair.",
                "falsifier": "One different 10-bit output at zero tolerance.",
                "experiment": plan,
            }
        )
    return ideas, plans


def _write(name, value):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / name).write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _check(summary):
    if summary["choice"] != [_EXPECTED_CHOICE] or summary["statuses"][-1:] != [
        "handed_off"
    ]:
        raise ValueError(
            "expected the supported carry-separated model to be handed off"
        )
    if summary["cpp_checked"] != 4096 or summary["lead_checked"] != [4096, 4096]:
        raise ValueError("expected complete 4096-point reference and lead measurements")
    if (summary["rival_failures"], summary["rival_max_error"]) != (1023, 1):
        raise ValueError("expected 1023 rival failures with maximum absolute error 1")
    observed = [
        (entry["case"], entry["original_cpp"], entry["unguarded_prediction"])
        for entry in summary["outside_slice_counterexamples"]
    ]
    if observed != [
        ("unequal direction costs", 1022, 991),
        ("equal costs but nonzero color corrections", 961, 960),
    ]:
        raise ValueError("expected both original/unguarded out-of-slice result pairs")


_EXPECTED_CHOICE = {
    "winner": "r1a1",
    "rival": "r1a2",
    "support": "r1a3",
    "challenge": "r1a4",
}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="require the expected measured results"
    )
    args = parser.parse_args(argv)
    records = []
    request = {
        "context": {
            "round": 1,
            "baseline": {"graph": GRAPH, "evaluation": {}},
            "objective": {},
            "history": [],
            "parents": [],
        },
        "plan": {
            "model_instructions": "Compare two local Bayer Green arithmetic models."
        },
    }

    def packet():
        return lead.research_request(request, CONFIG, records, 1, len(records) + 1, {})

    def accept(proposal):
        result = lead.accept(packet(), proposal, records, {})
        records.append(result)
        return result

    ideas, plans = _registrations()
    for idea in ideas:
        accept(idea)
    registration_hash = sha256(json.dumps(ideas, sort_keys=True).encode()).hexdigest()
    _write(
        "registration.json",
        {
            "proposal_author": "GPT-6.2-Sol manual",
            "header_sha256": sha256(SOURCE.read_bytes()).hexdigest(),
            "registration_sha256": registration_hash,
            "hypotheses": records,
        },
    )
    # All reference execution and numerical results happen after registration.
    oracle, outside = _compile_original()
    coordinates = list(product(range(LOW, HIGH + 1), repeat=2))
    expected = [(x + y + 1) // 2 for x, y in coordinates]
    if oracle != expected:
        raise ValueError("the arithmetic slice disagrees with the original C++ header")
    external_counterexamples = []
    for (case, patch, mechanism), original in zip(
        UNGUARDED_PATCHES, outside, strict=True
    ):
        x, y = patch[11], patch[7]
        unguarded = (x & y) + ((x ^ y) >> 1) + ((x ^ y) & 1)
        if unguarded == original:
            raise ValueError("expected an out-of-slice counterexample")
        external_counterexamples.append(
            {
                "case": case,
                "nonzero_ports": patch,
                "why": mechanism,
                "original_cpp": original,
                "unguarded_prediction": unguarded,
            }
        )
    for index, plan in enumerate(plans, 1):
        accept(
            plan
            | {
                "parents": [f"r1a{index}"],
                "purpose": "Check the preregistered model on the common slice.",
            }
        )

    alternatives = [
        [(x & y) + ((x ^ y) >> 1) + ((x ^ y) & 1) for x, y in coordinates],
        [min(LIMIT, ((x + 1) >> 1) + ((y + 1) >> 1)) for x, y in coordinates],
    ]
    for record, predicted in zip(records[2:], alternatives, strict=True):
        evidence = record["evidence"]
        errors = [abs(a - b) for a, b in zip(oracle, predicted, strict=True)]
        if (max(errors), sum(error != 0 for error in errors)) != (
            evidence["max_error"],
            evidence["violating_rows"],
        ):
            raise ValueError(
                "lead measurements disagree with independent C++ cross-check"
            )

    choices = packet()["context"]["lab"]["depth"]["eligibleSelections"]
    if choices:
        if choices != [_EXPECTED_CHOICE] or [
            entry["evidence"]["status"] for entry in records[2:]
        ] != ["supported", "counterexample"]:
            raise ValueError(
                "the observed selection does not support the planned handoff"
            )
        choice = choices[0]
        accept(
            {
                "action": "handoff",
                "parents": [choice["winner"], choice["support"]],
                "principle": "Preserve the rounded average using the winning local arithmetic.",
                "prediction": "The guarded flat-colour tie result remains exact on checked inputs.",
                "risk": "Equal costs alone do not imply these patch constraints. Other ties and negative correction terms still use the original path, and the guard can cost more than the original arithmetic.",
                "next_test": "Only consider replacement with a proven existing guard or a broader signed and saturated equivalence proof. Recheck non-tie decisions and compare measured cost before adopting.",
                "selection": choice
                | {
                    "reason": "One proposal matches every original output. Partial per-direction rounding has a concrete unit-error witness."
                },
                "contract": {
                    "family": "arithmetic",
                    "expect": [{"node": "flat_colour_tie", "change": "body"}],
                    "prototype": choice["support"],
                },
            }
        )
    else:
        accept(
            {
                "action": "abstain",
                "parents": [],
                "reason": "No discriminating comparison qualifies.",
            }
        )
    _write(
        "result.json",
        {
            "registration_sha256": registration_hash,
            "cpp_checked": len(oracle),
            "outside_slice_counterexamples": external_counterexamples,
            "scope": "public Bayer Green arithmetic on a synthetic patch slice",
            "engineering_measured": False,
            "records": records,
        },
    )
    summary = {
        "registration_sha256": registration_hash,
        "engineering_measured": False,
        "cpp_checked": len(oracle),
        "lead_checked": [r["evidence"]["checked"] for r in records[2:4]],
        "statuses": [r["evidence"]["status"] for r in records],
        "choice": choices,
        "rival_failures": records[3]["evidence"]["violating_rows"],
        "rival_max_error": records[3]["evidence"]["max_error"],
        "witness": records[3]["evidence"]["witness"],
        "outside_slice_counterexamples": external_counterexamples,
    }
    print(json.dumps(summary, ensure_ascii=False))
    if args.check:
        try:
            _check(summary)
        except ValueError as error:
            parser.exit(1, f"bayer_green: {error}\n")


if __name__ == "__main__":
    main()
