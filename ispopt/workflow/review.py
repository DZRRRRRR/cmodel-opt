"""Portable review of an exploration process. No evaluation is performed."""

from collections import Counter
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
from statistics import mean

from .acceptance import classify_acceptance, positive_samples


ARMS = ("single", "direct", "system")
STRATEGIES = ("direct", "released", "research", "planner-b", "planner-c")
CATEGORIES = (
    "exact",
    "bounded",
    "quality_failed",
    "invalid",
    "error",
    "duplicate",
    "reserved",
    "other",
)
RESOURCE = ("logic", "routing", "memory", "traffic")
ERROR = ("mae", "p99", "max")
AUDIT_REASON_TEXT = {
    "cost_mismatch": "Independent cost differs from the frozen cost",
    "quality_failed": "Independent quality requirements were not met",
    "exact_required": "Frozen sample-exact requirement was not met",
    "audit_execution_failed": "Independent evaluator failed to execute",
    "audit_interrupted": "Independent result was not recorded before interruption",
    "retained_original": "The recorded disposition restored the original",
    "inconsistent_exact": "Reported sample-exact result contains nonzero error",
    "incomplete_evidence": "Independent evidence is incomplete or inconsistent",
}
AUDIT_OUTCOME_TEXT = {
    "passed": "passed",
    "failed": "failed",
    "execution_error": "execution failed",
    "interrupted": "interrupted",
    "unverified": "evidence insufficient",
}
PAIR_REASON_TEXT = {
    "acceptance_unavailable": "One or both groups have no verified effective result",
    "commitment_missing": "One or both holdout commitments are missing or invalid",
    "commitment_mismatch": "Holdout commitments differ",
    "baseline_missing": "One or both groups lack a positive baseline",
    "baseline_mismatch": "Baseline costs differ",
    "sample_unit_mismatch": "Holdout sample units differ",
    "sample_count_mismatch": "Holdout sample counts differ",
    "sample_count_missing": "One or both groups lack a valid holdout sample count",
    "sample_set_mismatch": "Independent sample set identities differ or are present in only one group",
}
GUIDANCE = (
    "line_consumer_count",
    "unsupported_llvm_intrinsic",
    "declared_range",
    "topology",
)
ADVICE = (
    "wait_for_acceptance",
    "compare_quality_and_resource",
    "address_quality_failures",
    "preflight_integer_and_topology",
    "vary_candidate_mechanisms",
    "review_no_cost_improvement",
    "review_independent_failure",
    "validate_deployment",
)


def choice(value, allowed):
    if value not in allowed:
        raise ValueError("invalid review metadata")
    return value


def count(value):
    if type(value) is not int or value < 0:
        raise ValueError("invalid review count")
    return value


def number(value):
    return (
        value
        if type(value) in (int, float) and isfinite(value) and value >= 0
        else None
    )


def token(value, pattern):
    return value if isinstance(value, str) and re.fullmatch(pattern, value) else None


def ident(value):
    return token(value, r"(?:original|c[0-9]{3,6})")


def measures(data, keys):
    if not isinstance(data, dict):
        return {}
    return {key: data[key] for key in keys if number(data.get(key)) is not None}


def reading(data):
    data = data if isinstance(data, dict) else {}
    diagnostics = data.get("diagnostics")
    return {
        "passes": data.get("passes") is True,
        "exact": data.get("exact") is True,
        "cost": number(data.get("cost")),
        "error": measures(data.get("error"), ERROR),
        "resources": measures(
            diagnostics.get("resource_components")
            if isinstance(diagnostics, dict)
            else None,
            RESOURCE,
        ),
    }


def best(rows):
    candidate = min(
        rows,
        key=lambda r: (
            r["evaluation"]["cost"],
            r["evaluation"]["error"].get("mae", float("inf")),
            r["id"],
        ),
        default=None,
    )
    return (
        {"id": candidate["id"], "cost": candidate["evaluation"]["cost"]}
        if candidate
        else None
    )


def group_summary(group, budget):
    arm = choice(group["arm"], ARMS)
    repeat = count(group["repeat"])
    if not repeat or repeat > budget["repeats"] or group["id"] != f"{arm}-{repeat:02d}":
        raise ValueError("invalid review group identity")
    report = group["report"]
    baseline = number(report.get("baseline_cost"))
    rows = []
    for attempt in report.get("attempts", []):
        lane = attempt.get("category")
        evaluation = reading(attempt.get("evaluation", {}))
        code = attempt.get("failure_guidance", {}).get("code")
        eligible = (
            evaluation["passes"]
            and baseline is not None
            and evaluation["cost"] is not None
            and evaluation["cost"] < baseline
        )
        rows.append(
            {
                "id": ident(attempt.get("id")),
                "round": count(attempt["round"]),
                "slot": count(attempt["slot"]),
                "category": lane if lane in CATEGORIES else "other",
                "evaluation": evaluation,
                "eligible": eligible,
                "failure_kind": code if code in GUIDANCE else None,
            }
        )
    eligible = [row for row in rows if row["eligible"] and row["id"]]
    exact = [row for row in eligible if row["evaluation"]["exact"]]
    rounds = [
        {
            "round": i,
            "best": best(r for r in eligible if r["round"] == i),
            "incumbent": best(r for r in eligible if r["round"] <= i),
        }
        for i in range(1, budget["rounds"] + 1)
    ]
    lock = report.get("locked")
    audit = report.get("audit")
    outcome = None
    if isinstance(audit, dict) and audit.get("status") in (
        "complete",
        "failed",
        "interrupted",
    ):
        final = ident(audit.get("retained"))
        result, reason, fallback, cost = classify_acceptance(
            audit, lock or {}, baseline
        )
        sample_unit = report.get("objective", {}).get("audit_sample_unit")
        if sample_unit not in ("samples", "frame_pairs"):
            sample_unit = (
                "frame_pairs" if report.get("task") == "matf-arch" else "samples"
            )
        sample_count = positive_samples(audit)
        outcome = {
            "status": audit["status"],
            "outcome": result,
            "reason_code": reason,
            "retained": final,
            "cost": cost,
            "saving_pct": 100 * (baseline - cost) / baseline
            if baseline and cost is not None
            else None,
            "sample_count": sample_count,
            "sample_unit": sample_unit,
            "seed_commitment": token(audit.get("seed_commitment"), r"[0-9a-f]{64}"),
            "evaluation": reading(audit["evaluation"])
            if isinstance(audit.get("evaluation"), dict)
            else None,
            "fallback": fallback,
        }
        if sample_unit == "frame_pairs":
            outcome["frame_pairs"] = sample_count
        audit_reading = audit.get("evaluation")
        diagnostics = (
            audit_reading.get("diagnostics")
            if isinstance(audit_reading, dict)
            else None
        )
        sample_set = token(
            diagnostics.get("sample_set_hash")
            if isinstance(diagnostics, dict)
            else None,
            r"[0-9a-f]{64}",
        )
        if audit["status"] == "complete" and sample_set:
            outcome["sample_set_hash"] = sample_set
    categories = Counter(row["category"] for row in rows)
    advice = []
    if categories["quality_failed"]:
        advice.append("address_quality_failures")
    if categories["invalid"] or categories["error"]:
        advice.append("preflight_integer_and_topology")
    if categories["duplicate"]:
        advice.append("vary_candidate_mechanisms")
    if rows and not eligible:
        advice.append("review_no_cost_improvement")
    if outcome and outcome["outcome"] != "passed":
        advice.append("review_independent_failure")
    if outcome:
        if outcome["outcome"] == "passed" and outcome["retained"] not in (
            None,
            "original",
        ):
            advice.append("validate_deployment")
    else:
        advice.append("wait_for_acceptance")
    return {
        "id": group["id"],
        "arm": arm,
        "repeat": repeat,
        "strategy": choice(group["strategy"], STRATEGIES),
        "baseline_cost": baseline,
        "baseline_resources": reading(report.get("baseline_evaluation", {}))[
            "resources"
        ],
        "completed_rounds": count(report.get("completed_rounds", 0)),
        "attempted": len(rows),
        "passed_quality": sum(row["evaluation"]["passes"] for row in rows),
        "eligible": len(eligible),
        "first_eligible": eligible[0]["id"] if eligible else None,
        "zero_error_best": best(exact),
        "zero_error_count": len(exact),
        "outcomes": {key: categories[key] for key in CATEGORIES if categories[key]},
        "rounds": rounds,
        "attempts": rows,
        "recommendations": advice,
        "lock": {
            "id": ident(lock.get("id")),
            "hash": token(lock.get("hash"), r"[0-9a-f]{64}"),
            "cost": number(lock.get("cost")),
            "require_exact": lock.get("require_exact") is True,
        }
        if lock
        else None,
        "acceptance": outcome,
    }


def _pair_evidence(direct, system):
    arms = (direct["acceptance"], system["acceptance"])
    if any(arm is None for arm in arms):
        return "acceptance_unavailable", {}
    commitments = [token(arm["seed_commitment"], r"[0-9a-f]{64}") for arm in arms]
    if None in commitments:
        return "commitment_missing", {}
    if commitments[0] != commitments[1]:
        return "commitment_mismatch", {}
    if arms[0].get("sample_set_hash") != arms[1].get("sample_set_hash"):
        return "sample_set_mismatch", {}
    baselines = [number(row["baseline_cost"]) for row in (direct, system)]
    if not all(baselines):
        return "baseline_missing", {}
    if baselines[0] != baselines[1]:
        return "baseline_mismatch", {}
    if arms[0]["sample_unit"] != arms[1]["sample_unit"]:
        return "sample_unit_mismatch", {}
    counts = [arm["sample_count"] for arm in arms]
    if None not in counts and counts[0] != counts[1]:
        return "sample_count_mismatch", {}
    fallback_sources = {}
    for name, arm in zip(("direct", "system"), arms):
        if arm["sample_count"] is not None:
            continue
        if not arm["fallback"] or arm["outcome"] not in (
            "execution_error",
            "interrupted",
        ):
            return "sample_count_missing", {}
        fallback_sources[name] = arm["reason_code"]
    if any(arm["saving_pct"] is None for arm in arms):
        return "acceptance_unavailable", {}
    return None, fallback_sources


def comparison(groups, budget):
    direct = {row["repeat"]: row for row in groups if row["arm"] == "direct"}
    system = {row["repeat"]: row for row in groups if row["arm"] == "system"}
    pairs = []
    unpaired = []
    for repeat in range(1, budget["repeats"] + 1):
        d, s = direct[repeat], system[repeat]
        reason, fallback_sources = _pair_evidence(d, s)
        if reason:
            unpaired.append({"repeat": repeat, "reason_code": reason})
            continue
        d_saving, s_saving = (row["acceptance"]["saving_pct"] for row in (d, s))
        delta = s_saving - d_saving
        pairs.append(
            {
                "repeat": repeat,
                "direct_saving_pct": d_saving,
                "system_saving_pct": s_saving,
                "delta_pp": delta,
                "winner": "system" if delta > 0 else "direct" if delta < 0 else "tie",
                "fallback_sources": fallback_sources,
            }
        )
    result = {"pairs": pairs, "unpaired": unpaired, "complete": not unpaired}
    if result["complete"] and pairs:
        d = mean(pair["direct_saving_pct"] for pair in pairs)
        s = mean(pair["system_saving_pct"] for pair in pairs)
        result.update(
            direct_saving_pct=d,
            system_saving_pct=s,
            delta_pp=s - d,
            relative_saving_pct=100 * (s / d - 1) if d else None,
        )
    return result


def summarize(experiment, groups):
    budget = {
        key: count(experiment["budget"][key]) for key in ("rounds", "batch", "repeats")
    }
    if not all(budget.values()):
        raise ValueError("review budget values must be positive")
    mode = choice(experiment["mode"], ("single", "comparison"))
    rows = [group_summary(group, budget) for group in groups]
    arms = ("single",) if mode == "single" else ("direct", "system")
    expected = {
        f"{arm}-{i:02d}" for arm in arms for i in range(1, budget["repeats"] + 1)
    }
    if {row["id"] for row in rows} != expected or len(rows) != len(expected):
        raise ValueError("review group set does not match the experiment budget")
    return {
        "format": 1,
        "mode": mode,
        "intent": choice(experiment["intent"], ("smoke", "exploration")),
        "adapter": choice(experiment["adapter"], ("local", "matf-arch")),
        "selection": choice(experiment["selection"], ("cheapest", "exact-preferred")),
        "phase": choice(experiment["phase"], ("search", "locked", "audited")),
        "protocol_hash": token(experiment.get("protocol_hash"), r"[0-9a-f]{64}"),
        "budget": budget,
        "groups": rows,
        "comparison": comparison(rows, budget) if mode == "comparison" else None,
    }


def display(value):
    return (
        "—"
        if value is None
        else f"{value:.6g}"
        if isinstance(value, (int, float))
        else value
    )


def resource_text(resources):
    return ", ".join(
        f"{key} {display(resources[key])}" for key in RESOURCE if key in resources
    )


ADVICE_TEXT = {
    "wait_for_acceptance": "Use the independent acceptance result for the handoff decision.",
    "compare_quality_and_resource": "Compare quality and resource trade-offs.",
    "address_quality_failures": "Review failed quality gates before reusing the affected mechanism.",
    "preflight_integer_and_topology": "Check integer bounds and graph validity on the next search.",
    "vary_candidate_mechanisms": "Compare the proposed graph with prior attempts before submitting.",
    "review_no_cost_improvement": "Revisit the resource bottleneck and preserve the original baseline.",
    "review_independent_failure": "Keep the original and review acceptance failure in a fresh run.",
    "validate_deployment": "Verify deployment quality and resource estimates at the intended operating point.",
}


def markdown(summary):
    lines = [
        "# Optimization process review",
        "",
        f"Intent **{summary['intent']}** · Phase **{summary['phase']}** · Selection **{summary['selection']}**",
        "",
        "Candidate slots are the common budget. Token count and elapsed time may differ. "
        "Sample equality describes observed outputs. Resource figures follow the configured scorer.",
        "",
    ]
    budget = summary["budget"]
    lines.extend(
        [
            f"Budget {budget['rounds']} rounds × {budget['batch']} slots × {budget['repeats']} repeats.",
            "",
        ]
    )
    if summary["intent"] == "smoke":
        lines.extend(
            ["This smoke run exercises the mechanics with prewritten proposals.", ""]
        )
    for row in summary["groups"]:
        lines.extend(
            [
                f"## {row['id']} · {row['strategy']}",
                "",
                f"Used {row['attempted']} slots. Quality passed {row['passed_quality']}. "
                f"Lower-cost eligible {row['eligible']}. First eligible {display(row['first_eligible'])}.",
                "",
                "| Round | Best eligible cost | Cumulative best |",
                "| --- | ---: | ---: |",
            ]
        )
        for rnd in row["rounds"]:
            a, b = ((rnd[key] or {}).get("cost") for key in ("best", "incumbent"))
            lines.append(f"| {rnd['round']} | {display(a)} | {display(b)} |")
        lines.append("")
        if row["outcomes"]:
            lines.append(
                "Attempt outcomes "
                + ", ".join(f"{k} {v}" for k, v in row["outcomes"].items())
                + "."
            )
        if exact := row["zero_error_best"]:
            lines.append(
                f"Lowest-cost development sample-exact attempt {exact['id']} at {display(exact['cost'])}."
            )
        if lock := row["lock"]:
            lines.append(
                f"Locked {display(lock['id'])} at {display(lock['cost'])} against original {display(row['baseline_cost'])}."
            )
        if parts := resource_text(row["baseline_resources"]):
            lines.append(f"Original resource components {parts}.")
        if acceptance := row["acceptance"]:
            result = acceptance.get("outcome")
            label = AUDIT_OUTCOME_TEXT.get(result, acceptance["status"])
            if acceptance["fallback"]:
                label += " · fallback to original"
            lines.append(
                f"Acceptance {label}. Recorded retained version {display(acceptance['retained'])}."
            )
            if reason := AUDIT_REASON_TEXT.get(acceptance.get("reason_code")):
                lines.append(f"{reason}.")
            savings = acceptance["saving_pct"]
            lines.append(
                f"Effective savings {display(savings)}%."
                if savings is not None
                else "Effective savings unavailable."
            )
            if (sample_count := acceptance.get("sample_count")) is not None:
                unit = (
                    "frame pairs"
                    if acceptance["sample_unit"] == "frame_pairs"
                    else "samples"
                )
                lines.append(f"Acceptance sample size {display(sample_count)} {unit}.")
            if parts := resource_text(
                (acceptance.get("evaluation") or {}).get("resources", {})
            ):
                lines.append(f"Locked resource components on acceptance {parts}.")
            if metrics := (acceptance.get("evaluation") or {}).get("error"):
                lines.append(
                    "Acceptance MAE / P99 / max "
                    + " / ".join(display(metrics.get(k)) for k in ERROR)
                    + "."
                )
        lines.extend(
            ["", *[f"- {ADVICE_TEXT[key]}" for key in row["recommendations"]], ""]
        )
    paired = summary["comparison"]
    if paired:
        lines.extend(["## Paired comparison", ""])
        if paired["complete"]:
            lines.extend(
                [
                    f"Direct {display(paired['direct_saving_pct'])}% · System {display(paired['system_saving_pct'])}% · "
                    f"System minus direct {display(paired['delta_pp'])} percentage points.",
                    "",
                ]
            )
        for pair in paired["pairs"]:
            lines.append(
                f"- Repeat {pair['repeat']} · {pair['winner']} · {display(pair['delta_pp'])} percentage points."
            )
            for arm, reason in pair.get("fallback_sources", {}).items():
                lines.append(
                    f"  - {arm.capitalize()} contributes the recorded original fallback at 0%. "
                    f"{AUDIT_REASON_TEXT[reason]}. Sample count unavailable."
                )
        for item in paired.get("unpaired", ()):
            lines.append(
                f"- Repeat {item['repeat']} unpaired. {PAIR_REASON_TEXT[item['reason_code']]}."
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# The summary API builds fresh nested objects. This guard also prevents an
# accidental raw ledger or caller-added field from reaching package files.
PUBLIC_KEYS = frozenset(
    """
format mode intent adapter selection phase protocol_hash budget rounds batch repeats groups comparison
id arm repeat strategy baseline_cost baseline_resources completed_rounds attempted passed_quality eligible
first_eligible zero_error_best zero_error_count outcomes attempts recommendations lock acceptance
round best incumbent slot category evaluation failure_kind passes exact cost error resources status outcome reason_code retained
saving_pct sample_count sample_unit frame_pairs seed_commitment sample_set_hash fallback hash require_exact pairs complete direct_saving_pct
system_saving_pct delta_pp relative_saving_pct winner unpaired fallback_sources direct system
""".split()
) | frozenset((*CATEGORIES, *RESOURCE, *ERROR))
PUBLIC_WORDS = frozenset(
    (
        *ARMS,
        *STRATEGIES,
        *CATEGORIES,
        *GUIDANCE,
        *ADVICE,
        "local",
        "matf-arch",
        "comparison",
        "exploration",
        "smoke",
        "cheapest",
        "exact-preferred",
        "search",
        "locked",
        "audited",
        "complete",
        "failed",
        "interrupted",
        "tie",
        "samples",
        "frame_pairs",
        *AUDIT_REASON_TEXT,
        *AUDIT_OUTCOME_TEXT,
        *PAIR_REASON_TEXT,
    )
)


def check_export(value):
    if isinstance(value, dict):
        if not value.keys() <= PUBLIC_KEYS:
            raise ValueError("unexpected fields in portable review")
        for child in value.values():
            check_export(child)
    elif isinstance(value, list):
        for child in value:
            check_export(child)
    elif isinstance(value, str):
        if (
            value not in PUBLIC_WORDS
            and not ident(value)
            and not token(value, r"(?:single|direct|system)-[0-9]{2,6}|[0-9a-f]{64}")
        ):
            raise ValueError("unexpected text in portable review")
    elif value is not None and type(value) not in (bool, int, float):
        raise ValueError("unexpected value in portable review")


def export(summary, output: Path):
    """Create a new directory with the report, JSON and file checksums."""
    check_export(summary)
    payloads = {
        "summary.json": (
            json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        ).encode(),
        "report.md": markdown(summary).encode(),
    }
    output = Path(output)
    output.mkdir()
    for name, payload in payloads.items():
        with (output / name).open("xb") as file:
            file.write(payload)
    checksums = "".join(
        f"{sha256(payload).hexdigest()}  {name}\n" for name, payload in payloads.items()
    )
    with (output / "SHA256SUMS").open("x", encoding="utf-8") as file:
        file.write(checksums)
