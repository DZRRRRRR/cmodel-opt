"""Blinded four-arm MATF candidate ledger and frozen evaluator."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys

import numpy as np

from benchmark.matf.evaluate import (
    LIMITS, PROBE_CASES, PROBE_LIMITS, diagnostics, failures, fixed_probes,
    metrics, predict, probe_differences,
)
from benchmark.matf.pipeline import BODY, LEVEL_NOISE, make_kernel, resource
from benchmark.matf.scenes import COUNTS, SCENES, SEEDS, samples
from benchmark.resource import WEIGHTS, compiler
from ispopt.intcode import compile_body


GROUPS = ("direct1", "system1", "direct2", "system2")
ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / ".runs" / "matf"
PROTOCOL = BODY.with_name("frozen.json")
SEED_COMMITMENT = "505ba192d2f0c5d138b4961570ed4d3d22f4749e3cd76a579e0081844c55865b"
ROUNDS = 3
PER_ROUND = 2
PROTECTED = (
    "benchmark/matf/original.c", "benchmark/matf/pipeline.py", "benchmark/matf/scenes.py",
    "benchmark/matf/evaluate.py", "benchmark/matf/cli.py", "benchmark/matf/__main__.py",
    "benchmark/resource.py", "ispopt/intcode.py", "ispopt/kernel.py", "ispopt/source_task.py",
    "benchmark/matf/README.md", "benchmark/matf/verify.py",
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def json_text(data):
    return json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n"


def save(path, data):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json_text(data))
    temp.replace(path)


def freeze():
    kernel, header = make_kernel(BODY.read_text())
    with kernel:
        dev = samples("dev")
        reference = predict(kernel, dev)
        stats = metrics(dev, reference, reference)
        if failures(stats):
            raise ValueError(f"baseline dev failures: {failures(stats)}")
    return {
        "compiler": compiler(), "numpy": np.__version__, "python": sys.version,
        "source_sha256": {path: digest((ROOT / path).read_bytes()) for path in PROTECTED},
        "train_dev_seeds": SEEDS, "split_sequence_counts_per_scene": COUNTS,
        "holdout_seed_sha256": SEED_COMMITMENT, "scene_order": SCENES,
        "rounds": ROUNDS, "slots_per_round": PER_ROUND,
        "level_noise": LEVEL_NOISE, "quality_limits": LIMITS, "probe_limits": PROBE_LIMITS, "groups": GROUPS,
        "resource_weights": WEIGHTS, "reference_resource": resource(header),
        "reference_dev_metrics": stats,
    }


def registered():
    data = json.loads(PROTOCOL.read_text())
    if data["compiler"] != compiler() or data["numpy"] != np.__version__ or data["python"] != sys.version:
        raise ValueError("compiler or NumPy does not match the frozen environment")
    for path, expected in data["source_sha256"].items():
        if digest((ROOT / path).read_bytes()) != expected:
            raise ValueError(f"frozen evaluator dependency changed: {path}")
    return data


@contextmanager
def ledger(group):
    directory = RUNS/group
    directory.mkdir(parents=True, exist_ok=True)
    with (directory/".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = directory/"state.json"
        state = json.loads(path.read_text()) if path.exists() else {"group": group, "attempts": [], "locked": None}
        yield directory, path, state


def public_metrics(stats):
    return {
        "whole_image_mae": round(stats["overall"]["vs_original_mae"], 5),
        "pixel_p99": stats["overall"]["vs_original_p99"],
        "pixel_max": stats["overall"]["vs_original_max"],
    }


def brief(group, frozen):
    path = ROOT/"benchmark/matf/README.md"
    result = {
        "group": group,
        "feedback": "structured system" if group.startswith("system") else "aggregate direct",
        "read_first": str(path.relative_to(ROOT)),
        "original_function_body": BODY.read_text(),
        "kernel": {
            "type": "int candidate(const int *p, int t)",
            "request": "submit only the pure integer C function body",
            "input": "p[0..8] current and p[9..17] reference row-major 3x3, p[18] cut flag, p[19..24] zero",
            "output": "filtered_current + (filtered_reference << 10) + (reference_weight_q8 << 20)",
            "weight_range": [0, 128],
            "per_level_t": LEVEL_NOISE,
        },
        "commands": {name: f"python3 -m benchmark.matf {name} {group}{tail}"
                     for name, tail in (("sample", " train"), ("step", " FILE_A FILE_B"), ("status", ""), ("lock", ""))},
        "rounds": ROUNDS, "slots_per_round": PER_ROUND,
        "quality_limits": LIMITS, "probe_limits": PROBE_LIMITS,
        "cost_total_original": frozen["reference_resource"]["total"],
        "level_costs_original": {t: data["total"] for t, data in frozen["reference_resource"]["levels"].items()},
        "cost_scope": "sum of three fixed-t shared-kernel specializations; fixed chain outside cost",
        "split": "each split uses disjoint randomly initialized 3-frame sequences, two adjacent pairs per sequence",
        "work_dir": str((RUNS/group).relative_to(ROOT)),
    }

    if group.startswith("system"):
        reference_kernel, _ = make_kernel(BODY.read_text())
        with reference_kernel:
            values = fixed_probes(reference_kernel)
        _, analysis = compile_body(BODY.read_text(), 5, 5)
        result["source_context"] = {
            "reference_operations": analysis["ops"],
            "per_level_resource": frozen["reference_resource"]["levels"],
            "fixed_probe_cases": PROBE_CASES,
            "fixed_probe_original_c_r_conf": {t: rows.tolist() for t, rows in values.items()},
            "dataflow": ["quadratic range weight and spatial weight", "weighted sums and normalization",
                         "center magnitude, mean SAD, signed mean and local hit count", "Q8 confidence ramp"],
            "next_round_feedback": "per-scene clean/current fidelity, three-level error, fixed probe violations and local counterexamples",
        }
    return result


def evaluate_attempt(directory, attempt, system):
    try:
        body = (directory/attempt["source"]).read_bytes()
        if digest(body) != attempt["sha256"]:
            raise ValueError("candidate source changed after submission")
        candidate_kernel, header = make_kernel(body.decode())
        cost = resource(header)
        attempt["cost"] = cost if system else {"total": cost["total"], "unit": cost["unit"]}
        reference_kernel, _ = make_kernel(BODY.read_text())
        dev = samples("dev")
        with candidate_kernel, reference_kernel:
            expected = predict(reference_kernel, dev)
            actual = predict(candidate_kernel, dev)
            probe_errors = probe_differences(fixed_probes(candidate_kernel), fixed_probes(reference_kernel))
        stats = metrics(dev, actual, expected)
        rejected = failures(stats) + probe_errors
        attempt.update({"passes": not rejected, "status": "scored", "error": public_metrics(stats)})
        if system:
            attempt["probes"] = diagnostics(dev, actual, expected)
            attempt["quality_failures"] = rejected
            attempt["scene_metrics"] = stats
    except Exception as error:
        attempt.update({"status": "invalid", "reason": f"{type(error).__name__}: {str(error)[:300]}"})
    return attempt


def submit(group, files):
    own = (RUNS/group).resolve()
    for file in files:
        if not file.resolve().is_relative_to(own):
            raise ValueError("candidate source files must be located in the submitting group's workspace")
    bodies = [file.read_bytes() for file in files]
    with ledger(group) as (directory, state_path, state):
        if state["locked"] is not None:
            raise ValueError("group is locked")
        number = len(state["attempts"])
        if number >= ROUNDS*PER_ROUND:
            raise ValueError("group used all six candidate slots")
        round_id, slot = divmod(number, PER_ROUND)
        if len(files) > PER_ROUND-slot:
            raise ValueError("submission exceeds the current round; submit one file to finish it")
        for index, body in enumerate(bodies, start=slot+1):
            name = f"r{round_id+1}_{index}.c"
            (directory/name).write_bytes(body)
            state["attempts"].append({
                "round": round_id+1, "slot": index, "source": name, "sha256": digest(body),
                "passes": False, "status": "reserved",
            })
        save(state_path, state)
        if len(state["attempts"]) % PER_ROUND:
            return {"round": round_id+1, "status": "staged", "slots_remaining": 1}
        pair = state["attempts"][-PER_ROUND:]
        for attempt in pair:
            evaluate_attempt(directory, attempt, group.startswith("system"))
        save(state_path, state)
        return {"round": round_id+1, "attempts": pair}


def lock(group, frozen):
    with ledger(group) as (_, path, state):
        if state["locked"] is not None:
            return state["locked"]
        if len(state["attempts"]) != ROUNDS*PER_ROUND or any(a["status"] == "reserved" for a in state["attempts"]):
            raise ValueError("submit all six slots before locking")
        base = frozen["reference_resource"]["total"]
        eligible = [a for a in state["attempts"] if a["passes"] and a["cost"]["total"] < base]
        if eligible:
            winner = min(eligible, key=lambda a: (a["cost"]["total"], a["error"]["whole_image_mae"], a["round"], a["slot"]))
            state["locked"] = {key: winner[key] for key in ("source", "sha256", "cost", "round", "slot")}
        else:
            state["locked"] = {"source": "original", "cost": {"total": base}}
        save(path, state)
        return state["locked"]


def sample(group, split):
    frames = samples(split)
    with ledger(group) as (directory, _, _):
        output = directory/f"{split}.npz"
        # Variable odd/even dimensions are retained in each entry.
        fields = {}
        for index, f in enumerate(frames):
            fields.update({f"{index:03d}_{field}": getattr(f, field)
                           for field in ("scene", "sequence", "current", "reference", "clean", "moving", "previous_clean")})
        np.savez_compressed(output, **fields)
        return {"path": str(output.relative_to(ROOT)), "frame_pairs": len(frames)}


def audit(frozen):
    secret = os.environ.get("MATF_HOLDOUT_SEED", "")
    if digest(secret.encode()) != frozen["holdout_seed_sha256"]:
        raise ValueError("auditor's committed holdout seed is required")
    winners = {}
    for group in GROUPS:
        with ledger(group) as (directory, _, state):
            winner = state["locked"]
            if winner is None:
                raise ValueError("all groups must be locked before the independent audit")
            body = None
            if winner["source"] != "original":
                body = (directory/winner["source"]).read_bytes()
                if digest(body) != winner["sha256"]:
                    raise ValueError(f"{group} winner source changed after scoring")
            winners[group] = winner, body
    destination = RUNS/"audit.json"
    reservation = RUNS/"audit-started"
    with reservation.open("x") as stamp:
        stamp.write(frozen["holdout_seed_sha256"]+"\n")
    frames = samples("holdout", int(secret))
    reference_kernel, _ = make_kernel(BODY.read_text())
    with reference_kernel:
        expected = predict(reference_kernel, frames)
        expected_probes = fixed_probes(reference_kernel)
    baseline = metrics(frames, expected, expected)
    if failures(baseline):
        raise ValueError("original failed the precommitted holdout quality gate")
    base = frozen["reference_resource"]["total"]
    results = {}
    for group, (winner, body) in winners.items():
        stats = baseline
        probe_errors = []
        try:
            if body is not None:
                candidate_kernel, header = make_kernel(body.decode())
                actual_cost = resource(header)["total"]
                if actual_cost != winner["cost"]["total"]:
                    raise ValueError(f"{group} winner cost changed after scoring")
                with candidate_kernel:
                    actual = predict(candidate_kernel, frames)
                    probe_errors = probe_differences(fixed_probes(candidate_kernel), expected_probes)
                stats = metrics(frames, actual, expected)
            transition = failures(stats) + probe_errors
        except Exception as error:
            transition = [{"measure": "candidate_execution", "reason": str(error)[:360]}]
        retained = winner["cost"]["total"] if not transition else base
        results[group] = {
            "locked_winner": winner, "retained_cost": retained, "fraction_savings": (base-retained)/base,
            "fallback": bool(transition) or body is None, "quality_failures": transition,
            "holdout_metrics": stats,
        }
    data = {"original_cost": base, "holdout_original": baseline, "groups": results,
            "holdout_seed_sha256": frozen["holdout_seed_sha256"], "frame_pairs": len(frames)}
    save(destination, data)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("audit")
    for command in ("brief", "step", "status", "lock", "sample"):
        mode = commands.add_parser(command)
        mode.add_argument("group", choices=GROUPS)
        if command == "step":
            mode.add_argument("files", type=Path, nargs="+")
        if command == "sample":
            mode.add_argument("split", choices=("train", "dev"))
    args = parser.parse_args()
    try:
        frozen = registered()
        if args.command == "audit":
            result = audit(frozen)
        elif args.command == "brief":
            result = brief(args.group, frozen)
        elif args.command == "step":
            result = submit(args.group, args.files)
        elif args.command == "lock":
            result = lock(args.group, frozen)
        elif args.command == "sample":
            result = sample(args.group, args.split)
        else:
            with ledger(args.group) as (_, _, state):
                result = state
        print(json_text(result), end="")
        return 0
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2
