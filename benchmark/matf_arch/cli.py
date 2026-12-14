"""Four-arm blinded whole-architecture MATF optimization harness."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys

import numpy as np

from benchmark.matf.cli import json_text, save
from benchmark.matf.evaluate import LIMITS, fixed_probes as old_internal_probes
from benchmark.matf.pipeline import make_kernel, BODY
from benchmark.matf.scenes import COUNTS, SCENES, SEEDS, samples
from benchmark.matf_arch.graph import (
    Executable,
    LIMITS as GRAPH_LIMITS,
    ancestors,
    validate,
)
from benchmark.matf_arch.original import PATH as ORIGINAL, load
from benchmark.matf_arch.quality import (
    PROBE_LIMITS,
    compare,
    feedback,
    fixed_probes,
    old_results,
    pairs,
)
from benchmark.matf_arch.resource import score
from benchmark.resource import compiler


GROUPS = ("direct1", "system1", "direct2", "system2")
ROUNDS = 3
PER_ROUND = 2
ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / ".runs" / "matf_arch"
FROZEN = ORIGINAL.with_name("frozen.json")
SEED_COMMITMENT = "4bd3c82da093de19ed4ad6db6da316078a2faf40a5c52dc99e0fb07b81614891"
RESOURCE_SIZE = {"width": 1920, "height": 1080}
PROTECTED = (
    "benchmark/matf_arch/__main__.py",
    "benchmark/matf_arch/cli.py",
    "benchmark/matf_arch/graph.py",
    "benchmark/matf_arch/original.py",
    "benchmark/matf_arch/original.json",
    "benchmark/matf_arch/quality.py",
    "benchmark/matf_arch/README.md",
    "benchmark/matf/pipeline.py",
    "benchmark/matf/scenes.py",
    "benchmark/matf/evaluate.py",
    "benchmark/matf/cli.py",
    "benchmark/matf/original.c",
    "benchmark/resource.py",
    "ispopt/intcode.py",
    "ispopt/kernel.py",
    "ispopt/source_task.py",
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def resource(graph, layout="declared"):
    return score(graph, **RESOURCE_SIZE, layout=layout)


def total(measured):
    return measured["total"]


def predict(executable, frames):
    return [executable(f.current, f.reference)[0] for f in frames]


def freeze():
    source_files = list(PROTECTED)
    source_files.extend(
        str(p.relative_to(ROOT)) for p in sorted(ORIGINAL.parent.glob("resource*.py"))
    )
    graph = load()
    frames = samples("dev")
    expected, expected_probes = old_results(frames)
    with Executable(graph) as exe:
        actual = predict(exe, frames)
        if any(
            not np.array_equal(a, b[0]) for a, b in zip(actual, expected, strict=True)
        ):
            raise ValueError(
                "whole-graph reference differs from historical MATF at a development pixel"
            )
        quality, rejected = compare(frames, actual, expected)
        probe_rejected, probes = fixed_probes(exe, expected_probes)
        if rejected or probe_rejected:
            raise ValueError(
                f"reference quality or functional probe failed: {rejected + probe_rejected}"
            )
        fixtures, _ = pairs()
        same, ref = fixtures["texture_mild_reference"]
        variants = {}
        for layout in ("line", "inline"):
            variant = validate(graph)
            for n in variant["nodes"]:
                if n["id"] == "history_2":
                    n["storage"] = layout
            with Executable(variant) as alt:
                a, _ = exe(same, ref)
                b, _ = alt(same, ref)
                if not np.array_equal(a, b):
                    raise ValueError(f"{layout} execution changed numerical output")
                variants[layout] = True
    old_manifest = json.loads(BODY.with_name("frozen.json").read_text())
    kernel, _ = make_kernel(BODY.read_text())
    with kernel:
        historical_probes = {
            t: result.tolist() for t, result in old_internal_probes(kernel).items()
        }
    old_verification = RUNS.parent / "matf" / "verification.json"
    if old_verification.exists():
        if (
            json.loads(old_verification.read_text())["fixed_probe_outputs"]
            != historical_probes
        ):
            raise ValueError("historical internal probes changed")
    return {
        "source_sha256": {
            path: digest((ROOT / path).read_bytes()) for path in source_files
        },
        "compiler": compiler(),
        "python": sys.version,
        "numpy": np.__version__,
        "quality_limits": LIMITS,
        "external_probe_limits": PROBE_LIMITS,
        "graph_limits": GRAPH_LIMITS,
        "prior_kernel_internal_probe_limits": old_manifest["probe_limits"],
        "prior_kernel_probe_outputs": historical_probes,
        "groups": GROUPS,
        "rounds": ROUNDS,
        "slots_per_round": PER_ROUND,
        "train_dev_seeds": SEEDS,
        "sequence_counts_by_split": COUNTS,
        "scene_order": SCENES,
        "holdout_seed_sha256": SEED_COMMITMENT,
        "resource_size": RESOURCE_SIZE,
        "reference_resource": resource(graph),
        "reference_dev_quality": quality,
        "reference_external_probes": probes,
        "reference_equal_to_old_pixels": sum(f.current.size for f in frames),
        "interpreter_storage_equality_check": variants,
    }


def registered():
    data = json.loads(FROZEN.read_text())
    if (data["compiler"], data["python"], data["numpy"]) != (
        compiler(),
        sys.version,
        np.__version__,
    ):
        raise ValueError(
            "the Python, NumPy or compiler version differs from the frozen harness"
        )
    for path, expected in data["source_sha256"].items():
        if digest((ROOT / path).read_bytes()) != expected:
            raise ValueError(f"frozen dependency changed: {path}")
    return data


@contextmanager
def ledger(group):
    directory = RUNS / group
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = directory / "state.json"
        state = (
            json.loads(path.read_text())
            if path.exists()
            else {"group": group, "attempts": [], "locked": None}
        )
        yield directory, path, state


def brief(group, frozen):
    system = group.startswith("system")
    fmt = "python3 -m benchmark.matf_arch"
    value = {
        "group": group,
        "mode": "system" if system else "direct",
        "rules": "benchmark/matf_arch/README.md",
        "original_graph": "benchmark/matf_arch/original.json",
        "group_directory": f".runs/matf_arch/{group}/",
        "quality_limits": LIMITS,
        "external_probe_limits": PROBE_LIMITS,
        "legacy_internal_probes": "historical reference regression only; candidates use topology-neutral output interventions",
        "baseline_cost": total(frozen["reference_resource"]),
        "resource_dimensions": RESOURCE_SIZE,
        "rounds": ROUNDS,
        "candidate_slots_per_round": PER_ROUND,
        "commands": {
            "make": f"{fmt} make {group} a.json [--parent r1_1.json]",
            "sample_train": f"{fmt} sample {group} train",
            "sample_dev": f"{fmt} sample {group} dev",
            "submit": f"{fmt} step {group} a.json b.json",
            "status": f"{fmt} status {group}",
            "lock": f"{fmt} lock {group}",
        },
    }
    if system:
        value.update(
            {
                "architecture_context": {
                    "reference_roles": [
                        "separable Gaussian-equivalent 5x5 pyramid",
                        "coarsest global cut reduction",
                        "two bilateral outputs and local motion per scale",
                        "gated temporal residual reconstruct to fine",
                        "final saturation",
                    ],
                    "output_interventions": frozen["reference_external_probes"][
                        "interventions"
                    ],
                    "resources": summary_cost(frozen["reference_resource"]),
                    "round_feedback": "resource stages, per-scene clean/reference errors, behavior probes, targeted worst frames and actual maps",
                }
            }
        )
    return value


def group_file(directory, name):
    if Path(name).name != name or not name.endswith(".json") or name == "state.json":
        raise ValueError(
            "candidate filename must be a simple .json name in the group directory"
        )
    file = directory / name
    if file.resolve().parent != directory.resolve():
        raise ValueError("candidate source must be in the submitting group directory")
    return file


def make(group, name, parent):
    with ledger(group) as (directory, _, state):
        if state["locked"] is not None:
            raise ValueError("group already locked")
        file = group_file(directory, name)
        data = ORIGINAL.read_bytes()
        if parent is not None:
            row = next(
                (
                    a
                    for a in state["attempts"]
                    if a["source"] == parent and a["status"] != "reserved"
                ),
                None,
            )
            if row is None:
                raise ValueError("parent must be a completed attempt in this group")
            data = group_file(directory, parent).read_bytes()
            if digest(data) != row["sha256"]:
                raise ValueError("parent source changed")
        with file.open("xb") as handle:
            handle.write(data)
        return {"file": str(file.relative_to(ROOT)), "parent": parent or "original"}


def export(group, split):
    with ledger(group) as (directory, _, _):
        fields = {}
        for i, f in enumerate(samples(split)):
            for field in (
                "scene",
                "sequence",
                "current",
                "reference",
                "clean",
                "moving",
                "previous_clean",
            ):
                fields[f"{i:03d}_{field}"] = getattr(f, field)
        out = directory / f"{split}.npz"
        np.savez_compressed(out, **fields)
        return {
            "file": str(out.relative_to(ROOT)),
            "pairs": 2 * len(SCENES) * COUNTS[split],
        }


def summary_cost(value):
    columns = (
        "total",
        "unit",
        "components",
        "memory_sensitivity",
        "lanes",
        "cycles_per_frame_proxy",
        "cycle_budget",
        "peak_logical_cache_bits",
        "peak_replicated_cache_bits",
        "read_bits_per_frame_proxy",
        "write_bits_per_frame_proxy",
        "caches",
        "active_layout",
    )
    result = {key: value[key] for key in columns if key in value}
    stage_fields = (
        "points",
        "weighted_logic_per_lane",
        "pipeline_fill_proxy",
        "max_expanded_calls_per_point",
    )
    result["stages"] = {
        name: {key: row[key] for key in stage_fields}
        for name, row in value["stages"].items()
    }
    return result


def show_cost(value, system):
    if system:
        return summary_cost(value)
    return {key: value[key] for key in ("total", "unit") if key in value}


def public_errors(stats):
    s = stats["overall"]
    return {
        "mae": s["vs_original_mae"],
        "p99": s["vs_original_p99"],
        "max": s["vs_original_max"],
    }


def map_diagnostics(executable, frames, errors):
    if not errors:
        return []
    f = frames[errors[0]["pair_index"]]
    ids = ancestors(executable.graph)
    observe = [n for n in executable.nodes if n in ids]
    _, values = executable(f.current, f.reference, observe=observe)
    return [
        {
            "node": name,
            "level": executable.nodes[name]["level"],
            "shape": list(a.shape),
            "min": int(np.min(a)),
            "max": int(np.max(a)),
            "std": float(np.std(a)),
        }
        for name, a in values.items()
    ]


def assess(data, frames, expected, gold_probes, system, capture=False):
    graph = validate(json.loads(data))
    cost = resource(graph)
    with Executable(graph) as exe:
        images = predict(exe, frames)
        stats, rejected = compare(frames, images, expected)
        probe_rejected, probes = fixed_probes(exe, gold_probes)
        row = {
            "passes": not (rejected or probe_rejected),
            "cost": show_cost(cost, system),
            "error": public_errors(stats),
            "status": "scored",
        }
        if system:
            failures = rejected + probe_rejected
            row.update(
                {
                    "quality_failures": failures,
                    "scene_metrics": stats,
                    "fixed_probes": probes,
                }
            )
            try:
                worst = feedback(frames, images, expected)
                row["counterexamples"] = worst
                row["node_signals"] = map_diagnostics(exe, frames, worst)
            except Exception as error:
                row["diagnostic_error"] = f"{type(error).__name__}: {str(error)[:200]}"
        if capture:
            row["images"] = images
    return row


def submit(group, names):
    if len(names) != PER_ROUND:
        raise ValueError("submit both candidate files in the round")
    with ledger(group) as (directory, path, state):
        if state["locked"] is not None:
            raise ValueError("group already locked")
        if len(state["attempts"]) >= ROUNDS * PER_ROUND:
            raise ValueError("all six slots have been consumed")
        if len(state["attempts"]) % PER_ROUND:
            raise ValueError("damaged round ledger")
        raw = [group_file(directory, name).read_bytes() for name in names]
        round_number = 1 + len(state["attempts"]) // PER_ROUND
        pair = []
        for slot, data in enumerate(raw, 1):
            source = f"r{round_number}_{slot}.json"
            (directory / source).write_bytes(data)
            pair.append(
                {
                    "round": round_number,
                    "slot": slot,
                    "source": source,
                    "sha256": digest(data),
                    "passes": False,
                    "status": "reserved",
                }
            )
        state["attempts"].extend(pair)
        save(path, state)
        frames = samples("dev")
        expected, probes = old_results(frames)
        for attempt, data in zip(pair, raw, strict=True):
            try:
                attempt.update(
                    assess(data, frames, expected, probes, group.startswith("system"))
                )
            except Exception as error:
                attempt.update(
                    {
                        "status": "invalid",
                        "reason": f"{type(error).__name__}: {str(error)[:320]}",
                    }
                )
            save(path, state)
        return {"round": round_number, "attempts": pair}


def winner(state, base):
    candidates = [
        a
        for a in state["attempts"]
        if a["status"] == "scored" and a["passes"] and total(a["cost"]) < base
    ]
    if not candidates:
        return {
            "source": "original",
            "cost": {"total": base},
            "sha256": digest(ORIGINAL.read_bytes()),
        }
    best = min(
        candidates,
        key=lambda a: (total(a["cost"]), a["error"]["mae"], a["round"], a["slot"]),
    )
    return {
        field: best[field]
        for field in ("source", "sha256", "cost", "round", "slot", "error")
    }


def check_slots(state):
    observed = [
        (a["round"], a["slot"]) for a in state["attempts"] if a["status"] != "reserved"
    ]
    expected = [(r, s) for r in range(1, ROUNDS + 1) for s in range(1, PER_ROUND + 1)]
    if observed != expected:
        raise ValueError(
            "complete all attempts with the frozen three-by-two slot ordering"
        )


def lock(group, frozen):
    with ledger(group) as (_, path, state):
        if state["locked"] is not None:
            return state["locked"]
        check_slots(state)
        state["locked"] = winner(state, total(frozen["reference_resource"]))
        save(path, state)
        return state["locked"]


def audit(frozen):
    secret = os.environ.get("MATF_ARCH_HOLDOUT_SEED", "")
    if digest(secret.encode()) != frozen["holdout_seed_sha256"]:
        raise ValueError("auditor's committed holdout seed is required")
    base = total(frozen["reference_resource"])
    locked = {}
    for group in GROUPS:
        with ledger(group) as (directory, _, state):
            check_slots(state)
            row = state["locked"]
            if row is None or row != winner(state, base):
                raise ValueError(
                    "all groups must lock according to the frozen selection rule"
                )
            for attempt in state["attempts"]:
                if (
                    digest((directory / attempt["source"]).read_bytes())
                    != attempt["sha256"]
                ):
                    raise ValueError(f"{group}: a submitted file changed")
            data = None
            if row["source"] != "original":
                data = (directory / row["source"]).read_bytes()
                if digest(data) != row["sha256"]:
                    raise ValueError(f"{group}: locked candidate changed")
            locked[group] = (row, data)
    with (RUNS / "audit-started").open("x") as stamp:
        stamp.write(frozen["holdout_seed_sha256"] + "\n")
    frames = samples("holdout", int(secret))
    expected, probes = old_results(frames)
    baseline, rejected = compare(frames, [row[0] for row in expected], expected)
    if rejected:
        raise ValueError(
            f"historical original holds outside frozen quality: {rejected}"
        )
    output = {
        "original_cost": base,
        "frame_pairs": len(frames),
        "reference_metrics": baseline,
        "seed_commitment": frozen["holdout_seed_sha256"],
        "groups": {},
    }
    arrays = {}
    for index, (f, (gold, _, _)) in enumerate(zip(frames, expected, strict=True)):
        for field in (
            "scene",
            "sequence",
            "current",
            "reference",
            "clean",
            "moving",
            "previous_clean",
        ):
            arrays[f"{index:03d}_{field}"] = getattr(f, field)
        arrays[f"{index:03d}_original"] = gold
    for group, (row, data) in locked.items():
        retained = base
        result = {"status": "original", "passes": False, "cost": {"total": base}}
        if data is not None:
            try:
                result = assess(data, frames, expected, probes, True, capture=True)
                for index, image in enumerate(result.pop("images")):
                    arrays[f"{index:03d}_{group}"] = image
                if total(result["cost"]) != total(row["cost"]):
                    raise ValueError(
                        "locked cost differs from the independent estimate"
                    )
                if result["passes"]:
                    retained = total(result["cost"])
            except Exception as error:
                result = {
                    "passes": False,
                    "status": "invalid",
                    "reason": str(error)[:350],
                }
        output["groups"][group] = {
            "locked": row,
            "retained_cost": retained,
            "fallback": retained == base,
            "fraction_savings": (base - retained) / base,
            "audit_result": result,
        }
    save(RUNS / "audit.json", output)
    np.savez_compressed(RUNS / "audit_frames.npz", **arrays)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    subs.add_parser("audit")
    for command in ("brief", "step", "status", "lock", "make", "sample"):
        mode = subs.add_parser(command)
        mode.add_argument("group", choices=GROUPS)
        if command == "step":
            mode.add_argument("files", nargs=2)
        if command == "make":
            mode.add_argument("name")
            mode.add_argument("--parent")
        if command == "sample":
            mode.add_argument("split", choices=("train", "dev"))
    args = parser.parse_args()
    try:
        frozen = registered()
        if args.command == "audit":
            value = audit(frozen)
        elif args.command == "brief":
            value = brief(args.group, frozen)
        elif args.command == "step":
            value = submit(args.group, args.files)
        elif args.command == "lock":
            value = lock(args.group, frozen)
        elif args.command == "make":
            value = make(args.group, args.name, args.parent)
        elif args.command == "sample":
            value = export(args.group, args.split)
        else:
            with ledger(args.group) as (_, _, state):
                value = state
        print(json_text(value), end="")
        return 0
    except (ValueError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2
