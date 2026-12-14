"""Read-only verification of a completed exploration A/B archive."""

import argparse
from dataclasses import fields
import json

import numpy as np

from benchmark.matf.scenes import Frame
from benchmark.matf_arch.quality import compare
from ispopt.explore.engine import commit_seed, fingerprint, frontiers, rank, read_json

from .runner import GROUPS, ROOT, value_hash


def verify(archive):
    archive = archive.resolve()
    for line in (archive / "SHA256SUMS").read_text().splitlines():
        expected, name = line.split("  ", 1)
        path = (archive / name).resolve()
        if not path.is_relative_to(archive) or value_hash(path) != expected:
            raise ValueError(f"archive hash mismatch: {name}")
    manifest = read_json(archive / "manifest.json")
    formal = read_json(archive / "audit.json")
    seed = read_json(archive / "seed.json")
    if (
        commit_seed(seed["decimal_seed"]) != seed["sha256"]
        or seed["sha256"] != manifest["holdout_seed_sha256"]
    ):
        raise ValueError("holdout commitment mismatch")
    if (archive / "audit_started.sha256").read_text().strip() != seed["sha256"]:
        raise ValueError("one-time audit marker differs from its seed commitment")
    if seed["sha256"] != formal["seed_commitment"]:
        raise ValueError("official seed commitment mismatch")
    if value_hash(archive / "manifest.json") != formal["manifest_sha256"]:
        raise ValueError("official manifest mismatch")
    if formal["original_cost"] != manifest["original"]["cost"]:
        raise ValueError("original score mismatches the manifest")
    cases = {}
    for group in GROUPS:
        ledger = read_json(archive / "ledgers" / f"{group}.json")
        audit = formal["groups"][group]
        base = ledger["baseline"]
        if fingerprint(read_json(archive / "original.json")) != base["hash"]:
            raise ValueError("archive original graph changed")
        rows = ledger["attempts"]
        if [(a["round"], a["slot"]) for a in rows] != [
            (r, s) for r in range(1, 4) for s in range(1, 3)
        ]:
            raise ValueError(f"wrong slot ledger for {group}")
        for row in rows:
            archived = read_json(archive / "groups" / group / f"{row['id']}.json")
            if archived["status"] != row["status"] or archived["proposal"] != row.get(
                "proposal"
            ):
                raise ValueError(f"archived proposal differs for {group}/{row['id']}")
            if archived["graph"] != row.get("graph") or (
                "graph" in row and fingerprint(archived["graph"]) != row["hash"]
            ):
                raise ValueError(f"archived graph differs for {group}/{row['id']}")
        low = [
            a
            for frontier in frontiers(ledger).values()
            for a in frontier
            if a["evaluation"]["cost"] < formal["original_cost"]
        ]
        expected = min(low, key=rank) if low else base
        if (
            ledger["locked"] != audit["locked"]
            or expected["id"] != audit["locked"]["id"]
        ):
            raise ValueError(f"locked candidate differs for {group}")
        if (
            fingerprint(read_json(archive / "groups" / group / "locked.json"))
            != audit["locked"]["hash"]
        ):
            raise ValueError(f"locked fingerprint differs for {group}")
        cases[group] = {
            "development_passes": sum(
                a.get("evaluation", {}).get("passes", False) for a in rows
            ),
            "locked": expected["id"],
            "retained_cost": audit["retained_cost"],
            "fraction_savings": audit["fraction_savings"],
        }
    with np.load(archive / "audit_frames.npz") as bundle:
        frames, original = [], []
        for i in range(formal["frame_pairs"]):
            prefix = f"{i:03d}_"
            values = {
                field.name: bundle[prefix + field.name] for field in fields(Frame)
            }
            values["scene"] = str(values["scene"])
            values["sequence"] = int(values["sequence"])
            frames.append(Frame(**values))
            original.append((bundle[prefix + "original"], None, None))
        for group in GROUPS:
            audit = formal["groups"][group]
            verdict = audit["assessment"]
            if verdict["status"] != "scored":
                continue
            predictions = [bundle[f"{i:03d}_{group}"] for i in range(len(frames))]
            stats, _ = compare(frames, predictions, original)
            if stats != verdict["diagnostics"]["scene_metrics"]:
                raise ValueError(f"archived output IQ does not reproduce for {group}")
            cases[group]["error"] = verdict["error"]
            cases[group]["different_pixels"] = sum(
                int(np.count_nonzero(a != b[0]))
                for a, b in zip(predictions, original, strict=True)
            )
    return {
        "stage": manifest["stage"],
        "frame_pairs": len(frames),
        "pixels": sum(f.current.size for f in frames),
        "groups": cases,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("A", "B"))
    args = parser.parse_args()
    print(
        json.dumps(
            verify(ROOT / "benchmark" / "results" / "explore_ab" / args.stage), indent=2
        )
    )
