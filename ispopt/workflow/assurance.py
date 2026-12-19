"""Optional frozen sample, regression and cost-risk gates for adapter projects.

Every reading is supplied by the same evaluation as the candidate. No extra
probe calls, data access or additional model budget are implied by this module.
"""

from math import isfinite
import re

from ispopt.explore.engine import fingerprint

_MAX = 2**53 - 1
_SHA = re.compile("[0-9a-f]{64}")
_METHODS = ("sensitivity", "calibration", "upper_bound")
_UNITS = ("samples", "frame_pairs")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _number(value):
    return type(value) in (int, float) and 0 <= value <= _MAX and isfinite(value)


def _signed(value):
    return type(value) in (int, float) and abs(value) <= _MAX and isfinite(value)


def probe_id(name):
    """Private probe names are not identifiers in the portable delivery."""
    return fingerprint(["fixed_probe", name])


_NONNEGATIVE_PROBE_DIRECTIONS = {
    probe_id(name): "max"
    for name in (
        "output_max_delta",
        "mae",
        "p99",
        "max",
        "all_vs_original_mae",
        "pixel_vs_original_p99",
        "pixel_vs_original_max",
        "scene_vs_original_mae",
        "moving_patch_max_retention",
    )
}
_NONNEGATIVE_PROBE_DIRECTIONS[probe_id("coarse_intervention_min_changed_pixels")] = (
    "min"
)


def public_probes(limits, observed):
    """Project only declared probe results. Ignore unrequested diagnostics."""
    return {probe_id(name): observed[name] for name in sorted(limits)}


def freeze_probes(limits, observed):
    rules = {
        probe_id(name): {
            "limit": value,
            "direction": "min" if "_min_" in name else "max",
            "baseline": observed[name],
        }
        for name, value in sorted(limits.items())
    }
    check_probes(rules)
    return rules


def check_probes(rules):
    _require(isinstance(rules, dict) and 1 <= len(rules) <= 256, "invalid fixed probes")
    for key, spec in rules.items():
        _require(
            isinstance(key, str)
            and _SHA.fullmatch(key)
            and _keys(spec, ("direction", "limit", "baseline")),
            "invalid frozen probe definition",
        )
        check_probe_limit(key, spec["limit"], spec["direction"])
    baseline = {key: spec["baseline"] for key, spec in rules.items()}
    _require(probe_passes(rules, baseline), "baseline failed required probes")


def check_probe_limit(key, limit, direction):
    """Validate a probe threshold by its portable identifier."""
    _require(
        direction in ("min", "max") and _signed(limit),
        "invalid frozen probe definition",
    )
    if expected := _NONNEGATIVE_PROBE_DIRECTIONS.get(key):
        _require(
            direction == expected and limit >= 0,
            f"probe requires a nonnegative {'upper' if expected == 'max' else 'lower'} limit",
        )


def check_probe_readings(readings):
    """Validate numeric readings from either the development worker or its receipt."""
    _require(
        isinstance(readings, dict) and all(_signed(v) for v in readings.values()),
        "invalid fixed probe readings",
    )
    image = readings.get(probe_id("output_max_delta"))
    _require(image is None or image >= 0, "negative image error")
    _require(
        all(
            readings[key] >= 0
            for key in _NONNEGATIVE_PROBE_DIRECTIONS.keys() & readings.keys()
        ),
        "negative magnitude or count probe",
    )


def probe_passes(rules, readings):
    _require(
        isinstance(readings, dict) and readings.keys() == rules.keys(),
        "incomplete fixed probe readings",
    )
    check_probe_readings(readings)
    return all(
        readings[k] >= spec["limit"]
        if spec["direction"] == "min"
        else readings[k] <= spec["limit"]
        for k, spec in rules.items()
    )


def _count(value):
    return type(value) is int and 0 < value <= _MAX


def _keys(value, fields):
    return isinstance(value, dict) and value.keys() == set(fields)


def valid_digest(value):
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def contract(objective):
    """Validate a project-owner declaration. Missing optional controls remain absent."""
    if "assurance" not in objective:
        return None
    control = objective["assurance"]
    _require(
        _keys(
            control,
            (
                "version",
                "developmentSamples",
                "holdoutSamples",
                "sampleUnit",
                "requireDesign",
                "regressions",
                "maxRelativeCostUncertainty",
            ),
        ),
        "invalid assurance fields",
    )
    _require(
        type(control["version"]) is int and control["version"] == 1,
        "unsupported assurance version",
    )
    _require(
        _count(control["developmentSamples"]) and _count(control["holdoutSamples"]),
        "invalid required sample count",
    )
    unit = control["sampleUnit"]
    _require(
        unit in _UNITS and unit == objective.get("audit_sample_unit", unit),
        "inconsistent sample unit",
    )
    _require(type(control["requireDesign"]) is bool, "invalid design requirement")
    tolerance = control["maxRelativeCostUncertainty"]
    _require(
        tolerance is None or _number(tolerance) and tolerance <= 1,
        "invalid uncertainty limit",
    )
    cases = control["regressions"]
    _require(
        isinstance(cases, list) and len(cases) <= 128, "invalid regression inventory"
    )
    seen = set()
    for case in cases:
        _require(
            _keys(case, ("caseHash", "metric", "limit")), "invalid regression case"
        )
        key = case["caseHash"]
        _require(
            isinstance(key, str) and _SHA.fullmatch(key) and key not in seen,
            "invalid or repeated regression identity",
        )
        seen.add(key)
        _require(
            case["metric"] in ("mae", "p99", "max") and _number(case["limit"]),
            "invalid regression gate",
        )
    return control


def _uncertainty(value, cap):
    if value is None:
        _require(cap is None, "cost uncertainty unavailable")
        return None
    _require(
        _keys(value, ("method", "relative"))
        and value["method"] in _METHODS
        and _number(value["relative"]),
        "invalid cost uncertainty",
    )
    return value


def development_checks(reading, controls):
    """Recompute the prescribed corpus gates, including earlier problem cases."""
    if controls is None:
        return None
    diagnostics = reading.get("diagnostics", {})
    count = diagnostics.get("development_sample_count")
    _require(
        _count(count) and count == controls["developmentSamples"],
        "wrong development coverage",
    )
    observed = diagnostics.get("regressions", {})
    cases = controls["regressions"]
    _require(
        isinstance(observed, dict)
        and observed.keys() == {case["caseHash"] for case in cases}
        and all(_number(value) for value in observed.values()),
        "incomplete regression observations",
    )
    cap = controls["maxRelativeCostUncertainty"]
    risk = _uncertainty(diagnostics.get("cost_uncertainty"), cap)
    failed = [
        case["caseHash"] for case in cases if observed[case["caseHash"]] > case["limit"]
    ]
    return {
        "sampleCount": count,
        "sampleUnit": controls["sampleUnit"],
        "observed": observed,
        "failed": failed,
        "costUncertainty": risk,
        "withinCostRisk": risk["relative"] <= cap if cap is not None else None,
    }


def check_public(value, controls, *, scored, passes):
    """The reader derives pass/deny again from numeric evidence in the delivery."""
    if value is None:
        _require(not scored or controls is None, "missing required development checks")
        return
    _require(
        controls is not None and isinstance(value, dict),
        "unexpected development checks",
    )
    expected = development_checks(
        {
            "diagnostics": {
                "development_sample_count": value["sampleCount"],
                "regressions": value["observed"],
                "cost_uncertainty": value["costUncertainty"],
            }
        },
        controls,
    )
    _require(
        fingerprint(expected) == fingerprint(value), "contradictory regression evidence"
    )
    _require(not passes or not value["failed"], "a required regression failed")
    _require(
        not scored or value["withinCostRisk"] is not False,
        "candidate outside cost risk limit",
    )


def check_holdout(count, controls):
    _require(_count(count), "audit requires a positive sample count")
    if controls is not None:
        _require(
            count == controls["holdoutSamples"], "wrong independent sample coverage"
        )


def gate_outcomes(row, image_limit=None):
    """Unlink public pass bits from task-specific scene and probe labels."""
    diagnostics = row.get("evaluation", {}).get("diagnostics", {})
    observed = {}
    for item in diagnostics.get("quality_margins", ()):
        key = fingerprint([item.get("scope"), item["measure"], item.get("limit")])
        observed[key] = observed.get(key, True) and item["margin"] >= 0
    if _number(image_limit):
        for name, image in (
            diagnostics.get("fixed_probes", {}).get("image_probe_summary", {}).items()
        ):
            observed[fingerprint(["image", name, image_limit])] = (
                image["max"] <= image_limit
            )
    return observed


def coverage(witnesses, actual):
    """Report earlier failed gate coverage without implying pixel coverage."""
    return {
        "previouslyFailed": len(witnesses),
        "passed": sum(actual.get(k) is True for k in witnesses),
        "failed": sum(actual.get(k) is False for k in witnesses),
        "unmeasured": len(witnesses - actual.keys()),
    }


def historical_checks(prior, current, image_limit=None):
    witnesses = {
        key
        for row in prior
        if row.get("category") == "quality_failed"
        for key, ok in gate_outcomes(row, image_limit).items()
        if not ok
    }
    return coverage(witnesses, gate_outcomes(current, image_limit))


def unrestricted_provider_roles(card):
    """Identify the roles that bypass the restricted model gateway."""
    providers = {
        "engineering": card["provider"],
        **card.get("leadResearch", {}).get("providers", {}),
    }
    return [
        role
        for role, provider in providers.items()
        if provider["kind"] != "openai-compatible"
    ]


def readiness(card):
    """Software pilot admission for a frozen task. Does not grant a hardware release."""
    controls = card.get("assurance") or {}
    profile = card.get("qualification") or {}
    semantics = card.get("semantics") or {}
    roles = card.get("identity", {}).get("sources", {})
    sources = {roles.get(name) for name in ("train", "development", "holdout")}
    checks = {
        "real_project": card["intent"] == "exploration"
        and profile.get("tier") == "real-isp",
        "isolated_evaluator": card.get("executionPolicy", {}).get("mode") == "sandbox",
        # A model gateway only receives a JSON request. A local command acts with
        # the caller's file permissions and is therefore a separate trust boundary.
        "restricted_provider": not unrestricted_provider_roles(card),
        "distinct_splits": len(sources) == 3 and None not in sources,
        "independent_holdout": profile.get("independentHoldout") is True
        and bool(profile.get("holdoutSplits")),
        "sample_contract": bool(controls) and card.get("baselineChecks") is not None,
        "numeric_quality_limits": set(card["quality"]["thresholds"])
        == {"mae", "p99", "max"},
        "operator_semantics": (
            semantics.get("representation") in ("declared_dag", "point_kernel")
            and semantics.get("reads", {}).get("unresolvedSourcePorts") == 0
            and not semantics.get("resolution", {}).get("conflict", True)
            and len(semantics.get("contracts", {})) == 4
            and all(value == "declared" for value in semantics["contracts"].values())
        ),
        "structured_design": controls.get("requireDesign") is True,
        "required_regressions": bool(controls.get("regressions")),
        "proxy_breakdown": bool(semantics.get("hotspots", {}).get("componentProxy")),
        "cost_risk_bound": controls.get("maxRelativeCostUncertainty") is not None,
    }
    return {
        "version": 1,
        "ready": all(checks.values()),
        "checks": [{"id": key, "passed": passed} for key, passed in checks.items()],
    }
