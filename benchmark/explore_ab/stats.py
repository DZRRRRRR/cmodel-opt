"""Read stored exploration outcomes without running candidates or opening holdout data."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean

GROUPS = ("direct1", "system1", "direct2", "system2")


def read(path):
    return json.loads(path.read_text())


def fingerprint(graph):
    return sha256(json.dumps(graph, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def rank(row):
    e = row["evaluation"]
    return e["cost"], e["error"]["mae"], row["id"]


def candidate(row):
    if row is None:
        return None
    return {"id": row["id"], "cost": row["evaluation"]["cost"]}


def development(state):
    assert state["limits"] == {"rounds": 3, "batch": 2}
    assert state["objective"]["selection"] == "cheapest"
    assert not state["pending"] and len(state["rounds"]) == 3
    base = state["baseline"]
    attempts = state["attempts"]
    cost = base["evaluation"]["cost"]
    expected = [(r, s) for r in range(1, 4) for s in range(1, 3)]
    assert [(a["round"], a["slot"]) for a in attempts] == expected
    assert [r["attempts"] for r in state["rounds"]] == [[a["id"] for a in attempts if a["round"] == r] for r in range(1, 4)]
    for a in (base, *attempts):
        assert a["status"] != "reserved"
        if "graph" in a:
            assert fingerprint(a["graph"]) == a["hash"]
    passed_quality = [r for r in attempts if r["status"] == "scored" and r["evaluation"]["passes"]]
    qualified = [r for r in passed_quality if r["evaluation"]["cost"] < cost]
    winner = min(qualified, key=rank, default=base)
    minimum = lambda rows: candidate(min(rows, key=rank, default=None))
    lock = state["locked"]
    assert not lock["early"] and not lock["require_exact"] and lock["policy"] == "cheapest"
    assert (lock["id"], lock["hash"], lock["cost"]) == (winner["id"], winner["hash"], winner["evaluation"]["cost"])
    failures = {}
    for a in attempts:
        e = a.get("evaluation", {})
        if a["category"] in ("quality_failed", "invalid", "error", "duplicate"):
            failures[a["id"]] = {
                "category": a["category"], "reason": a.get("reason"),
                "measurements": e.get("diagnostics", {}).get("quality_failures", []),
                "guidance_code": a.get("failure_guidance", {}).get("code"),
                "duplicate_of": a.get("duplicate_of"),
            }
    exact = [r for r in qualified if r["evaluation"]["error"]["max"] == 0]
    return {
        "attempts": len(attempts), "qualified": len(qualified),
        "passed_quality": len(passed_quality), "passed_quality_no_saving": len(passed_quality)-len(qualified),
        "first_qualified": qualified[0]["id"] if qualified else None,
        "round_best": [minimum(r for r in qualified if r["round"] == i) for i in range(1, 4)],
        "incumbent": [minimum(r for r in qualified if r["round"] <= i) for i in range(1, 4)],
        "zero_error_candidates": len(exact), "zero_error_best": minimum(exact),
        "category_counts": dict(Counter(a["category"] for a in attempts)),
        "failures": failures,
        "locked": lock["id"], "locked_cost": lock["cost"], "locked_hash": lock["hash"],
    }


def audit_result(row, baseline):
    retained_cost = row["retained_cost"]
    audit = row.get("assessment", row.get("audit_result", row.get("evaluation", {})))
    evaluation = audit.get("evaluation", audit)
    s = row.get("fraction_savings", (baseline-retained_cost) / baseline)
    assert abs(s - (baseline-retained_cost) / baseline) <= 1e-12
    return {"retained_cost": retained_cost, "saving_pct": 100*s,
            "accepted_improvement": retained_cost < baseline, "error": evaluation.get("error"),
            "resource": compact_resource(evaluation.get("diagnostics", {}).get("resource", {})),
            "resource_components": evaluation.get("resource_components") or evaluation.get("diagnostics", {}).get("resource_components")}


def compact_resource(resource):
    return {k: resource[k] for k in ("components", "memory_sensitivity", "lanes",
              "cycles_per_frame_proxy", "cycle_budget", "peak_replicated_cache_bits")
            if k in resource}


def phase(directory, development_only):
    def state(group):
        choices = [directory / "development" / f"{group}.json", directory / "ledgers" / f"{group}.json", directory / "ledgers" / group / "state.json",
                   directory / "_engine" / group / "state.json"]
        return read(next(p for p in choices if p.exists()))

    states = {g: state(g) for g in GROUPS}
    if development_only:
        assert all(not s.get("audit") for s in states.values()), "use the phase's holdout-free development export"
    baseline = states[GROUPS[0]]["baseline"]["evaluation"]["cost"]
    assert all(s["baseline"]["evaluation"]["cost"] == baseline for s in states.values())
    groups = {g: development(s) for g, s in states.items()}
    result = {"baseline": baseline, "groups": groups}
    if development_only:
        return result
    raw = read(directory / "audit.json")
    if (directory / "manifest.json").exists():
        manifest = read(directory / "manifest.json")
        assert raw["seed_commitment"] == manifest["holdout_seed_sha256"]
        assert raw["frame_pairs"] == manifest["holdout_pairs"] == 80
    assert raw["original_cost"] == baseline
    result["seed_commitment"] = raw["seed_commitment"]
    result["frame_pairs"] = raw["frame_pairs"]
    for group, row in groups.items():
        official = raw["groups"][group]
        assert official["locked"] == states[group]["locked"]
        graph_file = directory / "groups" / group / "locked.json"
        if graph_file.exists():
            assert fingerprint(read(graph_file)) == row["locked_hash"]
        h = audit_result(official, baseline)
        assert h["retained_cost"] in (row["locked_cost"], baseline)
        assert official["fallback"] == (h["retained_cost"] == baseline)
        if h["accepted_improvement"]:
            assessment = official.get("assessment", official.get("audit_result", {}))
            assert assessment["passes"] and assessment["cost"] == h["retained_cost"]
            assert not assessment.get("diagnostics", {}).get("quality_failures")
        row.update(h)
    arm = {}
    for name in ("direct", "system"):
        stage = [groups[g] for g in GROUPS if g.startswith(name)]
        arm[name] = {"mean_saving_pct": mean(r["saving_pct"] for r in stage),
                     "mean_cost": mean(r["retained_cost"] for r in stage),
                     "qualified": sum(r["qualified"] for r in stage), "attempts": sum(r["attempts"] for r in stage),
                     "passed_quality": sum(r["passed_quality"] for r in stage),
                     "passed_quality_no_saving": sum(r["passed_quality_no_saving"] for r in stage),
                     "holdout_accepted": sum(r["accepted_improvement"] for r in stage)}
    sensitivity = {}
    original = states[GROUPS[0]]["baseline"]["evaluation"]["diagnostics"]["resource"]["memory_sensitivity"]
    for scale, base in original.items():
        values = {}
        for label in GROUPS:
            row = groups[label]
            cost = row["resource"].get("memory_sensitivity", {}).get(scale) if row["accepted_improvement"] else base
            if cost is not None:
                values[label] = 100*(1-cost/base)
        if len(values) == len(GROUPS):
            sensitivity[scale] = {
                "average_saving_pct": {name: mean(v for g, v in values.items() if g.startswith(name))
                                       for name in ("direct", "system")},
                "per_group_saving_pct": values,
            }
    differences = [groups[f"system{i}"]["saving_pct"]-groups[f"direct{i}"]["saving_pct"] for i in (1, 2)]
    d, s = arm["direct"], arm["system"]
    ratio = lambda value, original: (value / original - 1) * 100 if original else None
    result.update(arms=arm, storage_sensitivity=sensitivity, system_minus_direct_pp=s["mean_saving_pct"]-d["mean_saving_pct"],
                  system_saving_relative_to_direct_pct=ratio(s["mean_saving_pct"], d["mean_saving_pct"]),
                  system_cost_relative_to_direct_pct=ratio(s["mean_cost"], d["mean_cost"]),
                  paired_system_minus_direct_pp=differences,
                  paired_winner=["system" if x > 0 else "direct" if x < 0 else "tie" for x in differences])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", type=Path, nargs="+")
    parser.add_argument("--development-only", action="store_true")
    args = parser.parse_args()
    output = {p.name: phase(p, args.development_only) for p in args.phase}
    if len(output) == 2 and not args.development_only:
        a, b = output.values()
        assert a["seed_commitment"] != b["seed_commitment"]
        output["phase_difference_in_system_advantage_pp"] = b["system_minus_direct_pp"] - a["system_minus_direct_pp"]
    print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
