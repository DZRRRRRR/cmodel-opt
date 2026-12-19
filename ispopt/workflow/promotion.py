"""Offline strategy release gate over externally pinned workflow v2 deliveries."""

import argparse
from collections import defaultdict
from itertools import combinations
import json
from math import sqrt
from pathlib import Path
import re
from statistics import mean, variance

from . import research_lineage, strategy_comparison
from .verification import VerificationError, _json, _read_bundle, verify_delivery

_MODULES = {"matf", "denoise", "sharpen", "color", "resize", "motion", "other"}
_SCENES = {
    "flat",
    "texture",
    "edge",
    "low_light",
    "noise",
    "motion",
    "scene_cut",
    "boundary",
    "extreme",
}
_SPLITS = {"scene", "device", "version", "time"}
_PROFILE = {
    "version",
    "moduleId",
    "originalFamilyHash",
    "tier",
    "bitDepth",
    "width",
    "height",
    "resolutionClass",
    "alignment",
    "dataSplit",
    "independentHoldout",
    "scenes",
    "holdoutSplits",
}
_DIGEST = re.compile(r"[0-9a-fA-F]{64}\Z")
_SAMPLE_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
# Two-sided 95% Student t critical values, indexed by degrees of freedom.
_CRITICAL = (
    0,
    12.7063,
    4.3027,
    3.1825,
    2.7765,
    2.5706,
    2.4470,
    2.3647,
    2.3061,
    2.2622,
    2.2282,
    2.2010,
    2.1789,
    2.1604,
    2.1448,
    2.1315,
    2.1199,
    2.1098,
    2.1010,
    2.0931,
    2.0860,
    2.0800,
    2.0739,
    2.0687,
    2.0640,
    2.0596,
    2.0556,
    2.0519,
    2.0485,
    2.0453,
    2.0423,
)


def _digest(value):
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def _enum_set(raw, allowed):
    return (
        isinstance(raw, list)
        and len(raw) <= len(allowed)
        and all(isinstance(item, str) and item in allowed for item in raw)
        and len(set(raw)) == len(raw)
    )


def qualification_profile(objective):
    """Project private objectives onto the owner-declared, releasable v1 workpoint."""
    profile = objective.get("qualification")
    if not isinstance(profile, dict) or profile.keys() != _PROFILE:
        return None
    if (
        type(profile["version"]) is not int
        or profile["version"] != 1
        or not isinstance(profile["moduleId"], str)
        or profile["moduleId"] not in _MODULES
        or not _digest(profile["originalFamilyHash"])
        or profile["tier"] not in ("real-isp", "fixture")
        or profile["bitDepth"] not in (8, 10, 12)
        or any(
            type(profile[key]) is not int
            for key in ("bitDepth", "width", "height", "alignment")
        )
        or not all(1 <= profile[key] <= 65536 for key in ("width", "height"))
        or not 2 <= profile["alignment"] <= 256
        or profile["resolutionClass"] not in ("primary", "unaligned")
        or profile["dataSplit"] not in ("unseen-module", "development-module")
        or type(profile["independentHoldout"]) is not bool
        or not _enum_set(profile["scenes"], _SCENES)
        or not _enum_set(profile["holdoutSplits"], _SPLITS)
    ):
        return None
    if profile["resolutionClass"] == "unaligned" and not (
        profile["width"] % profile["alignment"]
        or profile["height"] % profile["alignment"]
    ):
        return None
    return {
        **profile,
        "originalFamilyHash": profile["originalFamilyHash"].lower(),
        "scenes": sorted(profile["scenes"]),
        "holdoutSplits": sorted(profile["holdoutSplits"]),
    }


def _matrix(path):
    data = _json(path.read_bytes())
    if (
        data.keys() != {"version", "candidate", "fallback"}
        or type(data["version"]) is not int
        or data["version"] not in (1, 2)
    ):
        raise ValueError("invalid promotion matrix version")
    for role in ("candidate", "fallback"):
        block = data[role]
        if (
            not isinstance(block, dict)
            or block.keys() != {"strategyHash", "providerFingerprint", "deliveries"}
            or not all(
                _digest(block[key]) for key in ("strategyHash", "providerFingerprint")
            )
            or not isinstance(block["deliveries"], list)
            or len(block["deliveries"]) > 96
        ):
            raise ValueError("invalid strategy evidence specification")
        for ref in block["deliveries"]:
            if (
                not isinstance(ref, dict)
                or ref.keys() != {"path", "sha256"}
                or not isinstance(ref["path"], str)
                or not ref["path"]
                or not _digest(ref["sha256"])
            ):
                raise ValueError(
                    "each evidence reference needs a path and externally trusted SHA-256"
                )
    if (
        data["candidate"]["strategyHash"].lower()
        == data["fallback"]["strategyHash"].lower()
    ):
        raise ValueError("candidate and fallback strategies must differ")
    return data


def _confidence(values):
    if not values:
        return {"count": 0, "mean_pp": None, "variance_pp2": None, "ci95_pp": None}
    center = mean(values)
    if len(values) < 2:
        return {
            "count": len(values),
            "mean_pp": center,
            "variance_pp2": None,
            "ci95_pp": None,
        }
    var = variance(values)
    critical = _CRITICAL[min(len(values) - 1, len(_CRITICAL) - 1)]
    radius = critical * sqrt(var / len(values))
    return {
        "count": len(values),
        "mean_pp": center,
        "variance_pp2": var,
        "ci95_pp": [center - radius, center + radius],
    }


def _load_evidence(ref, directory, spec):
    trusted = ref["sha256"].lower()
    location = directory / ref["path"]
    checked = verify_delivery(location, expected_sha256=trusted)
    if not checked["passed"]:
        return None, "delivery_verification_failed"
    if (
        checked["version"] != 2
        or checked["trust"] != "external_digest_match"
        or checked["intent"] != "exploration"
        or checked["comparison"] != "complete"
    ):
        return None, "requires_v2_complete_exploration_comparison"
    try:
        # Re-read against the same external digest so this snapshot cannot differ
        # from the bytes validated by verify_delivery.
        files, _ = _read_bundle(location, trusted)
    except VerificationError:
        return None, "delivery_changed"
    card, delivery, summary, nodes = [
        _json(files[name])
        for name in ("task-card.json", "delivery.json", "summary.json", "nodes.json")
    ]
    identity = card.get("identity") or {}
    if (
        identity.get("strategyHash") != spec["strategyHash"].lower()
        or card["provider"]["fingerprint"] != spec["providerFingerprint"].lower()
    ):
        return None, "strategy_or_provider_mismatch"
    if lead := card.get("leadResearch"):
        from .project import lead_strategy_hash

        implementation = identity.get("strategyImplementationHash")
        if (
            not _digest(implementation)
            or not all(
                _digest(role.get("strategyFingerprint"))
                for role in lead["providers"].values()
            )
            or identity["strategyHash"] != lead_strategy_hash(implementation, lead)
        ):
            return None, "strategy_or_provider_mismatch"
    profile = qualification_profile({"qualification": card.get("qualification")})
    if profile is None:
        return None, "qualification_profile_missing"
    return (profile, delivery, card, summary, nodes), None


def _arm(row, slots, calls):
    acceptance = row["acceptance"]
    evaluation = acceptance.get("evaluation") or {}
    accepted = acceptance["outcome"] == "passed" and evaluation.get("passes") is True
    kinds = row["outcomes"]
    variants = {
        slot["structureHash"]
        for slot in slots
        if slot.get("graphHash") and slot.get("structureHash")
    }
    attempted = row["attempted"]
    worker_steps = [step for slot in slots for step in slot["steps"]]
    return {
        "saving_pp": acceptance["saving_pct"],
        "seed_commitment": acceptance["seed_commitment"],
        "accepted": accepted,
        "exact": evaluation.get("exact") if accepted else None,
        "error": evaluation.get("error") or {},
        "attempts": attempted,
        "evaluator_failures": kinds.get("error", 0),
        "worker_infra_failures": sum(
            step["outcome"] == "infra_error" for step in worker_steps
        ),
        "worker_attempts": len(worker_steps),
        "invalid_proposals": kinds.get("invalid", 0),
        "provider_failures": sum(call["disposition"] != "received" for call in calls),
        "provider_calls": len(calls),
        "structures": variants,
        "trace_complete": len(slots) == attempted
        and len(calls) >= row["completed_rounds"],
    }


def _pairs(summary, trace):
    slots, calls = defaultdict(list), defaultdict(list)
    for slot in trace["slots"]:
        slots[slot["group"]].append(slot)
    for call in trace["calls"]:
        calls[call["group"]].append(call)
    groups = {(row["arm"], row["repeat"]): row for row in summary["groups"]}
    for row in summary["comparison"]["pairs"]:
        repeat = row["repeat"]
        arms = {}
        for arm in ("direct", "system"):
            group = groups[arm, repeat]
            identifier = group["id"]
            arms[arm] = _arm(group, slots[identifier], calls[identifier])
        yield arms["direct"], arms["system"], row["delta_pp"]


def _quality_ok(direct, system):
    return (
        direct["accepted"]
        and system["accepted"]
        and type(direct["exact"]) is bool
        and type(system["exact"]) is bool
        and (not direct["exact"] or system["exact"])
        and all(
            key in direct["error"]
            and key in system["error"]
            and system["error"][key] <= direct["error"][key]
            for key in ("mae", "p99", "max")
        )
    )


def _workpoint_matches(card, profile):
    interface = card.get("interface") or {}
    iq = card.get("iq") or {}
    raster = card.get("resourceResolution") or {}
    resolution = (card.get("semantics") or {}).get("resolution") or {}
    if (
        resolution.get("basis") not in ("proxy_configuration", "proxy_measurement")
        or resolution.get("conflict") is not False
        or any(
            type(resolution.get(key)) is not int or resolution[key] != profile[key]
            for key in ("width", "height")
        )
    ):
        return False
    recorded = (
        (interface.get("inputBits"), profile["bitDepth"]),
        (iq.get("input_bits"), profile["bitDepth"]),
        (raster.get("width"), profile["width"]),
        (raster.get("height"), profile["height"]),
    )
    return all(actual is None or actual == declared for actual, declared in recorded)


def _independent_sample_set(groups, trace):
    audit = trace.get("audit")
    if not isinstance(audit, list) or len(audit) != len(groups):
        return None
    expected = {group["id"] for group in groups}
    by_group = {}
    for row in audit:
        if not isinstance(row, dict):
            return None
        group, identity = row.get("group"), row.get("sampleSetHash")
        if (
            not isinstance(group, str)
            or group not in expected
            or group in by_group
            or not isinstance(identity, str)
            or _SAMPLE_DIGEST.fullmatch(identity) is None
        ):
            return None
        by_group[group] = identity
    identities = set(by_group.values())
    return next(iter(identities)) if len(identities) == 1 else None


def _bundle(evidence):
    profile, delivery, card, summary, nodes = evidence
    trace = nodes["trace"]
    pairs = list(_pairs(summary, trace))
    research_calls = defaultdict(int)
    for rounds in trace.get("leadResearch", {}).values():
        for turn in rounds:
            for step in turn["steps"]:
                research_calls[step["role"]] += 1
    sample_set = _independent_sample_set(summary["groups"], trace)
    _, original, baseline = research_lineage.identities(card)
    commitments = {
        arm["seed_commitment"]
        for direct, system, _ in pairs
        for arm in (direct, system)
    }
    gaps = set()
    if (nodes.get("readiness") or {}).get("ready") is not True:
        gaps.add("requires_engineering_readiness")
    if card.get("executionPolicy", {}).get("mode") != "sandbox":
        gaps.add("requires_sandbox_execution")
    if not _workpoint_matches(card, profile):
        gaps.add("workpoint_disagrees_with_frozen_task")
    if profile["tier"] != "real-isp" or profile["dataSplit"] != "unseen-module":
        gaps.add("requires_unseen_real_module")
    if not _digest(original) or not _digest(baseline):
        gaps.add("requires_original_and_baseline_identity")
    if gap := research_lineage.qualification_gap(card):
        gaps.add(gap)
    if (
        not profile["independentHoldout"]
        or len(commitments) != 1
        or not all(map(_digest, commitments))
    ):
        gaps.add("requires_independent_holdout_identity")
    if sample_set is None:
        gaps.add("requires_independent_holdout_sample_set")
    if not pairs or any(
        not all(arm["trace_complete"] for arm in (direct, system))
        for direct, system, _ in pairs
    ):
        gaps.add("trace_incomplete")
    if any(not _quality_ok(direct, system) for direct, system, _ in pairs):
        gaps.add("independent_quality_regression_or_unknown")
    return {
        "workpoint": profile,
        "original": original,
        "baseline": baseline,
        "stratum": strategy_comparison.stratum(card, profile),
        "research_v2": card.get("leadResearch", {}).get("version") == 2,
        "protocol": delivery["protocolHash"],
        "delivery": delivery["id"],
        "commitments": commitments,
        "sample_set": sample_set,
        "pairs": pairs,
        "research_calls": dict(research_calls),
        "gaps": gaps,
        "cluster_delta_pp": mean(delta for _, _, delta in pairs) if pairs else None,
    }


def _policy_gaps(pairs):
    gaps = set()
    direct, system = (list(side) for side in zip(*[(d, s) for d, s, _ in pairs]))
    for numerator, denominator, code in (
        ("evaluator_failures", "attempts", "evaluator_failure_rate_regression"),
        ("invalid_proposals", "attempts", "invalid_proposal_rate_regression"),
        ("provider_failures", "provider_calls", "provider_failure_rate_regression"),
        (
            "worker_infra_failures",
            "worker_attempts",
            "worker_infra_failure_rate_regression",
        ),
    ):
        direct_n, system_n = (
            sum(row[numerator] for row in arm) for arm in (direct, system)
        )
        direct_d, system_d = (
            sum(row[denominator] for row in arm) for arm in (direct, system)
        )
        if not direct_d or not system_d or system_n * direct_d > direct_n * system_d:
            gaps.add(code)
    direct_structures = sum(len(row["structures"]) for row in direct)
    system_structures = sum(len(row["structures"]) for row in system)
    if (
        not direct_structures
        or not system_structures
        or len(set.union(*(row["structures"] for row in system))) < 2
    ):
        gaps.add("structure_diversity_evidence_insufficient")
    if system_structures < direct_structures:
        gaps.add("structure_diversity_regression")
    return gaps


def _workpoints(bundles):
    points = defaultdict(list)
    for bundle in bundles:
        profile = bundle["workpoint"]
        point = tuple(
            profile[field]
            for field in ("bitDepth", "width", "height", "resolutionClass", "alignment")
        )
        points[point].append(bundle)
    return points


def _crossed_workpoints(points, depths):
    sizes = defaultdict(set)
    for bit, width, height, category, _ in points:
        sizes[bit, category].add((width, height))
    for left, right in combinations(sorted(depths), 2):
        primary = sizes[left, "primary"] & sizes[right, "primary"]
        unaligned = sizes[left, "unaligned"] & sizes[right, "unaligned"]
        if len(primary) >= 2 and unaligned - primary:
            return True
    return False


def _module(bundles):
    points = _workpoints(bundles)
    profiles = [row["workpoint"] for row in bundles]
    scenarios = {scene for profile in profiles for scene in profile["scenes"]}
    splits = {split for profile in profiles for split in profile["holdoutSplits"]}
    primary = {
        (width, height)
        for _, width, height, category, _ in points
        if category == "primary"
    }
    unaligned = {
        (width, height)
        for _, width, height, category, _ in points
        if category == "unaligned"
    }
    depths = {point[0] for point in points}
    gaps = {issue for bundle in bundles for issue in bundle["gaps"]}
    if len(depths) < 2:
        gaps.add("requires_two_bit_depths")
    if len(primary) < 2:
        gaps.add("requires_two_primary_resolutions")
    if not unaligned - primary:
        gaps.add("requires_distinct_unaligned_resolution")
    if not _crossed_workpoints(points, depths):
        gaps.add("bit_depth_resolution_cross_incomplete")
    if scenarios != _SCENES:
        gaps.add("scenario_coverage_incomplete")
    if splits != _SPLITS:
        gaps.add("holdout_split_coverage_incomplete")
    for members in points.values():
        by_protocol = defaultdict(list)
        for row in members:
            by_protocol[row["protocol"]].append(row)
        if any(
            len(
                {
                    row["sample_set"]
                    for row in independent
                    if row["sample_set"] is not None
                }
            )
            < 2
            for independent in by_protocol.values()
        ):
            gaps.add("workpoint_independent_repeats_insufficient")
    pairs = [pair for bundle in bundles for pair in bundle["pairs"]]
    if pairs:
        gaps.update(_policy_gaps(pairs))
    statistics = _confidence(
        [
            bundle["cluster_delta_pp"]
            for bundle in bundles
            if bundle["cluster_delta_pp"] is not None
        ]
    )
    if statistics["mean_pp"] is None or statistics["mean_pp"] <= 0:
        gaps.add("module_mean_advantage_missing")
    return {
        "moduleId": profiles[0]["moduleId"],
        "originalFamilyHash": profiles[0]["originalFamilyHash"],
        "workpoints": [
            {
                "bitDepth": bit,
                "width": width,
                "height": height,
                "resolutionClass": label,
                "alignment": alignment,
                "delivery_count": len(points[bit, width, height, label, alignment]),
            }
            for bit, width, height, label, alignment in sorted(points)
        ],
        "missing_scenes": sorted(_SCENES - scenarios),
        "missing_holdout_splits": sorted(_SPLITS - splits),
        "statistics": statistics,
        "gaps": sorted(gaps),
    }


def _strategy(spec, directory, *, verified=None):
    bundles = []
    delivery_ids, holdouts, sample_sets, digests = set(), set(), set(), set()
    invalid = []
    for ref in spec["deliveries"]:
        digest = ref["sha256"].lower()
        error = "repeated_delivery_digest" if digest in digests else None
        digests.add(digest)
        if not error:
            evidence, error = _load_evidence(ref, directory, spec)
        if not error:
            bundle = _bundle(evidence)
            sample_set = bundle["sample_set"]
            if bundle["delivery"] in delivery_ids or bundle["commitments"] & holdouts:
                error = "reused_delivery_or_holdout"
            elif sample_set is not None and sample_set in sample_sets:
                error = "reused_holdout_sample_set"
            else:
                delivery_ids.add(bundle["delivery"])
                holdouts.update(bundle["commitments"])
                if sample_set is not None:
                    sample_sets.add(sample_set)
                bundles.append(bundle)
        if error:
            invalid.append({"sha256": digest, "reason": error})
    if verified is not None:
        verified.extend(bundles)
    by_module = defaultdict(list)
    for bundle in bundles:
        by_module[bundle["workpoint"]["originalFamilyHash"]].append(bundle)
    modules = [_module(by_module[key]) for key in sorted(by_module)]
    research_calls = defaultdict(int)
    for bundle in bundles:
        for role, count in bundle["research_calls"].items():
            research_calls[role] += count
    global_gaps = set()
    if invalid:
        global_gaps.add("invalid_or_repeated_evidence")
    if len({module["moduleId"] for module in modules}) < 2:
        global_gaps.add("requires_two_unseen_real_modules")
    if any(
        len({row["workpoint"]["moduleId"] for row in members}) != 1
        for members in by_module.values()
    ):
        global_gaps.add("module_identity_conflict")
    for identity in ("original", "baseline"):
        families_by_identity = defaultdict(set)
        for row in bundles:
            value = row[identity]
            if _digest(value):
                profile = row["workpoint"]
                families_by_identity[value.lower()].add(
                    (profile["moduleId"], profile["originalFamilyHash"])
                )
        if any(len(families) > 1 for families in families_by_identity.values()):
            global_gaps.add("cross_family_original_or_baseline_reuse")
    statistics = _confidence(
        [
            bundle["cluster_delta_pp"]
            for bundle in bundles
            if bundle["cluster_delta_pp"] is not None
        ]
    )
    if statistics["ci95_pp"] is None or statistics["ci95_pp"][0] <= 0:
        global_gaps.add("pooled_lower_confidence_bound_not_positive")
    worst = min(
        (module for module in modules if module["statistics"]["mean_pp"] is not None),
        key=lambda module: module["statistics"]["mean_pp"],
        default=None,
    )
    return {
        "strategyHash": spec["strategyHash"].lower(),
        "providerFingerprint": spec["providerFingerprint"].lower(),
        "qualified": not global_gaps and all(not module["gaps"] for module in modules),
        "verified_deliveries": len(bundles),
        **({"research_calls": dict(research_calls)} if research_calls else {}),
        "invalid_evidence": invalid,
        "modules": modules,
        "statistics": statistics,
        "worst_module": (
            {
                "moduleId": worst["moduleId"],
                "originalFamilyHash": worst["originalFamilyHash"],
                "mean_pp": worst["statistics"]["mean_pp"],
            }
            if worst is not None
            else None
        ),
        "gaps": sorted(global_gaps),
    }


def promote(matrix_path):
    """Evaluate the release gate and return a read-only promotion decision."""
    path = Path(matrix_path).resolve()
    matrix = _matrix(path)
    new_rows, old_rows = [], []
    candidate = _strategy(matrix["candidate"], path.parent, verified=new_rows)
    fallback = _strategy(matrix["fallback"], path.parent, verified=old_rows)
    comparison = None
    if candidate["qualified"] and fallback["qualified"]:
        comparison = strategy_comparison.compare(new_rows, old_rows, _CRITICAL)
    decision = "blocked"
    selected = None
    if fallback["qualified"]:
        improved = comparison is not None and comparison["passed"]
        decision = "promote" if improved else "rollback"
        strategy = candidate if improved else fallback
        selected = {
            key: strategy[key] for key in ("strategyHash", "providerFingerprint")
        }
    return {
        "version": matrix["version"],
        "requires_incumbent_improvement": True,
        "incumbent_comparison": comparison,
        "decision": decision,
        "selected": selected,
        "candidate": candidate,
        "fallback": fallback,
        "scope": "offline_policy_decision",
        "statistical_unit": "independent_delivery_mean_of_paired_retained_proxy_saving_deltas",
        "limits": [
            "Workpoint metadata are project-owner declarations frozen in the verified delivery.",
            "Student t intervals assume independent delivery-level means and approximate normality.",
            "Cost advantages describe the configured proxy units.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ispopt.workflow promote")
    parser.add_argument(
        "matrix",
        type=Path,
        help="v1 or v2 matrix with externally trusted delivery digests",
    )
    args = parser.parse_args(argv)
    try:
        report = promote(args.matrix)
    except (
        ValueError,
        VerificationError,
        OSError,
        TypeError,
        KeyError,
        RecursionError,
    ) as error:
        parser.error(str(error))
    print(json.dumps(report, allow_nan=False, sort_keys=True, indent=2))
    return 0 if report["decision"] == "promote" else 1


if __name__ == "__main__":
    raise SystemExit(main())
