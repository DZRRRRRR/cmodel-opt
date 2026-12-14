"""Check archived MATF architecture data. Optional source replay is read-only."""

import argparse
from collections import Counter
from dataclasses import fields
import json
from pathlib import Path

import numpy as np

from benchmark.matf_arch import cli
from benchmark.matf_arch.graph import Executable
from benchmark.matf_arch.quality import compare
from benchmark.matf.scenes import Frame, samples


HERE = Path(__file__).resolve().parent


def load(path):
    return json.loads((HERE / path).read_text())


def verify():
    frozen = load("frozen.json")
    assert cli.registered() == frozen
    audit = load("audit.json")
    seed = load("seed.json")
    assert (
        cli.digest(seed["decimal_seed"].encode())
        == seed["sha256"]
        == audit["seed_commitment"]
    )
    assert frozen["holdout_seed_sha256"] == audit["seed_commitment"]
    results = {}
    for group in cli.GROUPS:
        ledger = load(f"ledgers/{group}.json")
        cli.check_slots(ledger)
        assert ledger["locked"] == audit["groups"][group]["locked"]
        assert cli.winner(ledger, audit["original_cost"]) == ledger["locked"]
        for attempt in ledger["attempts"]:
            body = HERE / "candidates" / group / attempt["source"]
            assert cli.digest(body.read_bytes()) == attempt["sha256"]
        locked = HERE / "locked" / f"{group}.json"
        assert cli.digest(locked.read_bytes()) == ledger["locked"]["sha256"]
        results[group] = {
            "development_passes": sum(a["passes"] for a in ledger["attempts"])
        }
    assert cli.digest((HERE / "original.json").read_bytes()) == cli.digest(
        cli.ORIGINAL.read_bytes()
    )
    with np.load(HERE / "audit_frames.npz") as pairs:
        frames = []
        gold = []
        for index in range(audit["frame_pairs"]):
            prefix = f"{index:03d}_"
            record = {field.name: pairs[prefix + field.name] for field in fields(Frame)}
            record["scene"] = str(record["scene"])
            record["sequence"] = int(record["sequence"])
            frames.append(Frame(**record))
            gold.append((pairs[prefix + "original"], None, None))
        for group in cli.GROUPS:
            group_audit = audit["groups"][group]
            status = group_audit["audit_result"]["status"]
            if status != "scored":
                assert group_audit["fallback"]
                results[group].update({"status": status, "fallback": True})
                continue
            images = [pairs[f"{i:03d}_{group}"] for i in range(len(frames))]
            stats, rejected = compare(frames, images, gold)
            assert stats == group_audit["audit_result"]["scene_metrics"]
            assert rejected == [
                row
                for row in group_audit["audit_result"]["quality_failures"]
                if not row["measure"].startswith("probe.")
            ]
            changed = sum(
                int(np.count_nonzero(a != b[0]))
                for a, b in zip(images, gold, strict=True)
            )
            results[group].update(
                {
                    "status": status,
                    "fallback": group_audit["fallback"],
                    "changed_pixels_from_original": changed,
                    "whole_image_errors": cli.public_errors(stats),
                }
            )
    height_width = Counter(f"{f.current.shape[0]}x{f.current.shape[1]}" for f in frames)
    return {
        "frame_pairs": len(frames),
        "scene_counts": dict(Counter(f.scene for f in frames)),
        "size_counts_hxw": dict(height_width),
        "pixels": sum(f.current.size for f in frames),
        "moving_pixels": sum(int(f.moving.sum()) for f in frames),
        "groups": results,
    }


def rerun_archived_sources():
    seed = int(load("seed.json")["decimal_seed"])
    frames = samples("holdout", seed)
    with np.load(HERE / "audit_frames.npz") as pairs:
        with Executable(load("original.json")) as executable:
            for index, f in enumerate(frames):
                prefix = f"{index:03d}_"
                assert np.array_equal(f.current, pairs[prefix + "current"])
                assert np.array_equal(f.reference, pairs[prefix + "reference"])
                value, _ = executable(f.current, f.reference)
                assert np.array_equal(value, pairs[prefix + "original"])
        for group in cli.GROUPS:
            if f"000_{group}" not in pairs:
                continue
            with Executable(load(f"locked/{group}.json")) as executable:
                for index, f in enumerate(frames):
                    value, _ = executable(f.current, f.reference)
                    assert np.array_equal(value, pairs[f"{index:03d}_{group}"])
    return "frozen sources matched the stored outputs"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rerun-locked",
        action="store_true",
        help="rebuild only archival sources in memory",
    )
    args = parser.parse_args()
    print(json.dumps(verify(), indent=2, ensure_ascii=False))
    if args.rerun_locked:
        print(rerun_archived_sources())
