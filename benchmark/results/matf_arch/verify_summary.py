"""Read-only verification of archived MATF full-architecture scores and locks."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent
ARMS = ("direct", "system")
GROUPS = tuple(f"{arm}{i}" for i in (1, 2) for arm in ARMS)


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def rank(row):
    return row["cost"]["total"], row["error"]["mae"], row["round"], row["slot"]


def verify():
    freeze = read(ROOT / "frozen.json")
    audit = read(ROOT / "audit.json")
    base = freeze["reference_resource"]["total"]
    assert audit["original_cost"] == base
    seed = read(ROOT / "seed.json")
    assert sha256(seed["decimal_seed"].encode("utf-8")).hexdigest() == seed["sha256"]
    assert seed["sha256"] == audit["seed_commitment"] == freeze["holdout_seed_sha256"]
    assert audit["frame_pairs"] == 2 * len(freeze["scene_order"]) * freeze["sequence_counts_by_split"]["holdout"]
    groups = {}
    for group in GROUPS:
        ledger = read(ROOT / "ledgers" / f"{group}.json")
        attempts, locked = ledger["attempts"], ledger["locked"]
        assert ledger["group"] == group
        assert [(r["round"], r["slot"]) for r in attempts] == [
            (i, j) for i in range(1, freeze["rounds"]+1) for j in range(1, freeze["slots_per_round"]+1)
        ]
        for r in attempts:
            assert r["status"] in ("scored", "invalid")
            assert digest(ROOT / "candidates" / group / r["source"]) == r["sha256"]
            if r["passes"]:
                limits = freeze["quality_limits"]
                for metric, bound in (
                    ("mae", "all_vs_original_mae"),
                    ("p99", "pixel_vs_original_p99"),
                    ("max", "pixel_vs_original_max"),
                ):
                    assert r["error"][metric] <= limits[bound]
                assert not r.get("quality_failures")
        eligible = [r for r in attempts if r["status"] == "scored" and r["passes"] and r["cost"]["total"] < base]
        exact = [r for r in eligible if r["error"]["max"] == 0]
        row = min(eligible, key=rank)
        assert all(row[k] == v for k, v in locked.items())
        assert digest(ROOT / "locked" / f"{group}.json") == locked["sha256"]
        h = audit["groups"][group]
        assert h["locked"] == locked
        assert h["retained_cost"] == (locked["cost"]["total"] if h["audit_result"]["passes"] else base)
        assert h["fallback"] == (h["retained_cost"] == base)
        assert abs(h["fraction_savings"] - (1-h["retained_cost"]/base)) < 1e-12
        if not h["fallback"]:
            result = h["audit_result"]
            assert result["cost"]["total"] == locked["cost"]["total"]
            assert not result.get("quality_failures")
            scores, limits = result["scene_metrics"], freeze["quality_limits"]
            for metric, bound in (("mae", "all_vs_original_mae"), ("p99", "pixel_vs_original_p99"),
                                  ("max", "pixel_vs_original_max")):
                assert result["error"][metric] == scores["overall"][f"vs_original_{metric}"]
                assert result["error"][metric] <= limits[bound]
            for name in freeze["scene_order"]:
                scene = scores[name]
                assert scene["vs_original_mae"] <= limits["scene_vs_original_mae"]
                for metric, bound in (("all_mae", "clean_scene_mae_regression"),
                                      ("static_mae", "static_region_mae_regression"),
                                      ("motion_mae", "motion_region_mae_regression"),
                                      ("motion_ghost", "motion_ghost_regression")):
                    if scene["original"][metric] is not None:
                        assert scene["candidate"][metric] - scene["original"][metric] <= limits[bound] + 1e-9
            noise = scores["read_noise"]
            assert noise["candidate"]["all_rmse"] / noise["input"]["all_rmse"] <= limits["read_noise_rmse_vs_input_ratio"]
            readings = result["fixed_probes"]
            limits = freeze["external_probe_limits"]
            assert all(v["max"] <= limits["output_max_delta"] for v in readings["image_probe_summary"].values())
            for key, value in readings["interventions"].items():
                assert value >= limits[key] if "_min_" in key else value <= limits[key]
        counts = Counter(r["sha256"] for r in attempts)
        best_exact = min(exact, key=rank) if exact else None
        groups[group] = {
            "lock": locked["source"], "passed_holdout": not h["fallback"],
            "effective_cost": h["retained_cost"], "saving_pct": 100*h["fraction_savings"],
            "qualified": len(eligible), "attempts": len(attempts),
            "first_qualified": eligible[0]["source"],
            "invalid": sum(r["status"] == "invalid" for r in attempts),
            "within_arm_duplicate_hashes": sum(n-1 for n in counts.values()),
            "round_best": [min(r["cost"]["total"] for r in eligible if r["round"] == i) if any(
                r["round"] == i for r in eligible) else None for i in range(1, freeze["rounds"]+1)],
            "incumbent": [min(r["cost"]["total"] for r in eligible if r["round"] <= i) for i in range(1, freeze["rounds"]+1)],
            "zero_dev_error": len(exact),
            "best_zero_dev_error": {"source": best_exact["source"], "cost": best_exact["cost"]["total"]} if best_exact else None,
            "holdout_error": h["audit_result"].get("error"),
        }
    arms = {}
    for arm in ARMS:
        rows = [groups[f"{arm}{i}"] for i in (1, 2)]
        zero_cost = mean(min(
            r["cost"]["total"] for r in read(ROOT / "ledgers" / f"{arm}{i}.json")["attempts"]
            if r.get("passes") and r.get("error", {}).get("max") == 0
        ) for i in (1, 2))
        arms[arm] = {
            "average_cost": mean(r["effective_cost"] for r in rows),
            "average_saving_pct": mean(r["saving_pct"] for r in rows),
            "qualified": sum(r["qualified"] for r in rows),
            "attempts": sum(r["attempts"] for r in rows),
            "zero_error_average_dev_cost": zero_cost,
            "zero_error_average_dev_saving_pct": 100*(1-zero_cost/base),
        }
    d, s = (arms[arm] for arm in ARMS)
    return {
        "baseline": base, "groups": groups, "arms": arms,
        "system_minus_direct_pp": s["average_saving_pct"] - d["average_saving_pct"],
        "system_cost_relative_to_direct_pct": 100*(s["average_cost"]/d["average_cost"] - 1),
        "system_savings_relative_to_direct_pct": 100*(s["average_saving_pct"]/d["average_saving_pct"] - 1),
        "pair_deltas_pp": [groups[f"system{i}"]["saving_pct"]-groups[f"direct{i}"]["saving_pct"] for i in (1, 2)],
        "frame_pairs": audit["frame_pairs"],
    }


if __name__ == "__main__":
    print(json.dumps(verify(), indent=2))
