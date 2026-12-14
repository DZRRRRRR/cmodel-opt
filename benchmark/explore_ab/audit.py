"""Independent, once-only holdout evaluation and archival for a locked stage."""

import argparse
from dataclasses import fields
import json
import shutil

import numpy as np

from benchmark.matf.scenes import Frame, samples
from benchmark.matf_arch import cli as arch
from benchmark.matf_arch.graph import Executable
from benchmark.matf_arch.quality import compare, fixed_probes, old_results
from ispopt.explore.engine import atomic_write, fingerprint, frontiers, rank, read_json
from ispopt.explore.matf import Matf, summary

from . import runner


def group_ledgers(stage, manifest):
    ledgers = {}
    for group in runner.GROUPS:
        engine = runner.group_engine(stage, group)
        with engine.open() as ledger:
            if ledger["holdout_commitment"] != manifest["holdout_seed_sha256"]:
                raise ValueError(f"{group} holdout does not match the manifest")
            if ledger["audit"] is not None:
                raise ValueError(f"{group} has used an independent holdout")
            if ledger["limits"] != {"rounds": runner.ROUNDS, "batch": runner.BATCH}:
                raise ValueError(f"{group} budget differs from the manifest")
            if ledger["pending"] is not None or len(ledger["rounds"]) != runner.ROUNDS:
                raise ValueError(f"{group} did not finish all three rounds")
            round_slots = [
                (r, s)
                for r in range(1, runner.ROUNDS + 1)
                for s in range(1, runner.BATCH + 1)
            ]
            if [
                (row["round"], row["slot"]) for row in ledger["attempts"]
            ] != round_slots:
                raise ValueError(f"{group} slot ordering is invalid")
            if [row["id"] for row in ledger["attempts"]] != [
                f"c{i:03}" for i in range(1, 7)
            ]:
                raise ValueError(f"{group} candidate ordering is invalid")
            baseline = ledger["baseline"]
            for row in (baseline, *ledger["attempts"]):
                if "graph" in row and fingerprint(row["graph"]) != row["hash"]:
                    raise ValueError(f"{group}/{row['id']} body changed")
            base_cost = baseline["evaluation"]["cost"]
            if base_cost != manifest["original"]["cost"]:
                raise ValueError(f"{group} original score changed")
            candidates = frontiers(ledger)
            eligible = [
                row
                for rows in candidates.values()
                for row in rows
                if row["evaluation"]["cost"] < base_cost
            ]
            expected = min(eligible, key=rank) if eligible else baseline
            lock = {
                "id": expected["id"],
                "hash": expected["hash"],
                "cost": expected["evaluation"]["cost"],
                "policy": runner.SELECTION,
                "require_exact": False,
                "early": False,
            }
            if ledger["locked"] != lock:
                raise ValueError(f"{group} lock does not match the frozen selection")
            ledgers[group] = ledger
    return ledgers


def best_exact(ledger):
    base = ledger["baseline"]
    contenders = frontiers(ledger)["exact"]
    best = min(
        [base, *contenders],
        key=lambda row: (row["evaluation"]["cost"], row is not base, row["id"]),
    )
    return {key: best[key] for key in ("id", "hash", "evaluation") if key in best}


def development_snapshot(stage, manifest, ledgers):
    return {
        "stage": stage,
        "release": manifest["release"],
        "original_cost": manifest["original"]["cost"],
        "groups": {
            group: {
                "attempts": [
                    {k: v for k, v in row.items() if k not in ("graph", "proposal")}
                    for row in ledger["attempts"]
                ],
                "locked": ledger["locked"],
                "best_development_exact": best_exact(ledger),
                "development_passes": sum(
                    row.get("evaluation", {}).get("passes", False)
                    for row in ledger["attempts"]
                ),
            }
            for group, ledger in ledgers.items()
        },
    }


def archive_development(stage, manifest, ledgers, archive):
    archive.mkdir(parents=True, exist_ok=True)
    source = runner.RUNS / stage
    for name in ("manifest.json", "manifest.sha256"):
        shutil.copy2(source / name, archive / name)
    atomic_write(
        archive / "development.json", development_snapshot(stage, manifest, ledgers)
    )
    atomic_write(
        archive / "original.json", next(iter(ledgers.values()))["baseline"]["graph"]
    )
    (archive / "ledgers").mkdir(exist_ok=True)
    for group, ledger in ledgers.items():
        atomic_write(archive / "ledgers" / f"{group}.json", ledger)
        group_dir = archive / "groups" / group
        group_dir.mkdir(parents=True, exist_ok=True)
        requests = []
        for item in sorted((source / group).glob("ask[1-3].json")):
            request = read_json(item)
            plan = request.get("plan", {})
            raw_context = request["context"]
            requests.append(
                {
                    "round": raw_context["round"],
                    "sha256": runner.value_hash(item),
                    "baseline_hash": raw_context["baseline"].get("hash"),
                    "history": [row["id"] for row in raw_context.get("history", [])],
                    "parents": [row["id"] for row in raw_context.get("parents", [])],
                    "strategy": plan.get("slots", []),
                    "structured_evidence": "plan" in request,
                    "file": item.name,
                }
            )
        atomic_write(group_dir / "request_summaries.json", requests)
        for item in sorted((source / group).glob("proposal[1-3].json")):
            shutil.copy2(item, group_dir / item.name)
        for row in ledger["attempts"]:
            atomic_write(
                group_dir / f"{row['id']}.json",
                {
                    "turn": {"round": row["round"], "slot": row["slot"]},
                    "status": row["status"],
                    "sha256": row.get("hash"),
                    "graph": row.get("graph"),
                    "proposal": row.get("proposal"),
                },
            )
        locked = ledger["locked"]
        selected = next(
            (a for a in ledger["attempts"] if a["id"] == locked["id"]),
            ledger["baseline"],
        )
        atomic_write(group_dir / "locked.json", selected["graph"])


def audit(stage, manifest, ledgers):
    directory = runner.RUNS / stage
    official = directory / "audit.json"
    arrays_file = directory / "audit_frames.npz"
    if official.exists():
        return read_json(official)
    stamp = directory / "audit-started"
    raw = runner.private_seed_path(stage).read_text()
    if runner.commit_seed(raw) != manifest["holdout_seed_sha256"]:
        raise ValueError("holdout seed differs from its public commitment")
    with stamp.open("x") as file:
        file.write(manifest["holdout_seed_sha256"] + "\n")
    frames = samples("holdout", int(raw))
    reference, probes = old_results(frames)
    original_cost = manifest["original"]["cost"]
    original = Matf().normalize(arch.load())
    with Executable(original) as executable:
        baseline = arch.predict(executable, frames)
        probe_errors, probe_details = fixed_probes(executable, probes)
    quality, rejected = compare(frames, baseline, reference)
    if rejected or probe_errors or quality["overall"]["vs_original_max"]:
        raise ValueError(
            f"locked original fails its reference check: {rejected + probe_errors}"
        )
    result = {
        "stage": stage,
        "original_cost": original_cost,
        "frame_pairs": len(frames),
        "seed_commitment": manifest["holdout_seed_sha256"],
        "manifest_sha256": (directory / "manifest.sha256").read_text().strip(),
        "original": {"scene_metrics": quality, "fixed_probes": probe_details},
        "groups": {},
    }
    arrays = {}
    for index, (frame, image) in enumerate(zip(frames, baseline, strict=True)):
        for field in fields(Frame):
            arrays[f"{index:03d}_{field.name}"] = getattr(frame, field.name)
        arrays[f"{index:03d}_original"] = image
    for group, ledger in ledgers.items():
        lock = ledger["locked"]
        retained = original_cost
        fallback = lock["id"] == "original"
        assessment = {
            "status": "original",
            "passes": True,
            "exact": True,
            "cost": original_cost,
            "error": {"mae": 0, "p99": 0, "max": 0},
        }
        if not fallback:
            chosen = next(row for row in ledger["attempts"] if row["id"] == lock["id"])
            try:
                measured = arch.assess(
                    json.dumps(chosen["graph"]),
                    frames,
                    reference,
                    probes,
                    True,
                    capture=True,
                )
                images = measured.pop("images")
                for index, image in enumerate(images):
                    arrays[f"{index:03d}_{group}"] = image
                assessment = {"status": "scored", **summary(measured)}
                if assessment["cost"] != lock["cost"]:
                    assessment["reason"] = (
                        "locked cost differs from the independent measure"
                    )
                elif assessment["passes"]:
                    retained = lock["cost"]
                else:
                    assessment["reason"] = "frozen holdout quality gate failed"
            except Exception as error:
                assessment = {
                    "status": "error",
                    "passes": False,
                    "reason": f"{type(error).__name__}: {str(error)[:450]}",
                }
            fallback = retained == original_cost
        result["groups"][group] = {
            "locked": lock,
            "development_passes": sum(
                row.get("evaluation", {}).get("passes", False)
                for row in ledger["attempts"]
            ),
            "best_development_exact": best_exact(ledger),
            "retained_cost": retained,
            "fraction_savings": (original_cost - retained) / original_cost,
            "fallback": fallback,
            "assessment": assessment,
        }
    with arrays_file.open("xb") as file:
        np.savez_compressed(file, **arrays)
    atomic_write(official, result)
    return result


def archive_results(stage, manifest, archive):
    directory = runner.RUNS / stage
    raw = runner.private_seed_path(stage).read_text()
    if runner.commit_seed(raw) != manifest["holdout_seed_sha256"]:
        raise ValueError("holdout seed differs from its public commitment")
    for name in ("audit.json", "audit_frames.npz"):
        shutil.copy2(directory / name, archive / name)
    shutil.copy2(directory / "audit-started", archive / "audit_started.sha256")
    atomic_write(
        archive / "seed.json",
        {
            "decimal_seed": raw,
            "sha256": manifest["holdout_seed_sha256"],
            "type": "UTF-8 decimal, no trailing newline",
        },
    )
    write_checksums(archive)


def write_checksums(archive):
    names = (
        "manifest.json",
        "manifest.sha256",
        "development.json",
        "original.json",
        "audit.json",
        "audit_frames.npz",
        "audit_started.sha256",
        "seed.json",
        "replay.md",
    )
    files = [archive / name for name in names if (archive / name).is_file()]
    files.extend(sorted((archive / "groups").rglob("*.json")))
    files.extend(sorted((archive / "ledgers").rglob("*.json")))
    (archive / "SHA256SUMS").write_text(
        "".join(
            f"{runner.value_hash(path)}  {path.relative_to(archive)}\n"
            for path in files
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("A", "B"))
    parser.add_argument("--development-only", action="store_true")
    args = parser.parse_args()
    manifest = runner.frozen(args.stage)
    ledgers = group_ledgers(args.stage, manifest)
    archive = runner.ROOT / "benchmark" / "results" / "explore_ab" / args.stage
    archive_development(args.stage, manifest, ledgers, archive)
    if not args.development_only:
        result = audit(args.stage, manifest, ledgers)
        archive_results(args.stage, manifest, archive)
        for group, row in result["groups"].items():
            print(
                group,
                row["retained_cost"],
                row["fraction_savings"],
                row["assessment"].get("error"),
                row["assessment"].get("reason"),
                flush=True,
            )


if __name__ == "__main__":
    main()
