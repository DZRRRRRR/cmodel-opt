"""Connect a CModel cost predictor and Bayer quality measurements to Workflow 4.1."""

from copy import deepcopy
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re

import numpy as np

from .predictor import Predictor
from .quality import PATTERNS, _validate_policy, assess
from .tradeoff import assess_profile, uses_reserve, validate_tradeoff

_TASK_FIELDS = {
    "version",
    "operator",
    "metric",
    "target_reduction_pct",
    "reference",
    "required_patterns",
    "required_scenes",
    "min_development_frames",
    "min_audit_frames",
}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject(_):
    raise ValueError("non-finite JSON number")


def read_json(path):
    return json.loads(
        Path(path).read_bytes(), object_pairs_hook=_unique, parse_constant=_reject
    )


def digest(value):
    return sha256(
        json.dumps(
            value, allow_nan=False, sort_keys=True, separators=(",", ":")
        ).encode("ascii")
    ).hexdigest()


def validate_task(task, policy):
    _validate_policy(policy)
    if (
        not isinstance(task, dict)
        or task.keys() - {"raw_bit_depth", "tradeoff"} != _TASK_FIELDS
    ):
        raise ValueError("missing or unknown Bayer task fields")
    raw_bits = task.get("raw_bit_depth", policy["bit_depth"])
    if type(raw_bits) is not int or not 8 <= raw_bits <= 16:
        raise ValueError("raw_bit_depth must be an integer in [8, 16]")
    if (
        type(task["version"]) is not int
        or task["version"] != 1
        or task["metric"] != "cmodel_area_prediction"
        or task["reference"] != "original_output"
    ):
        raise ValueError("unsupported task version, cost metric or reference")
    expected = "bayer_green" if policy["mode"] == "green" else "bayer_demosaic"
    if task["operator"] != expected:
        raise ValueError("operator and output mode disagree")
    target = task["target_reduction_pct"]
    if type(target) not in (float, int) or not 0 < target < 100:
        raise ValueError("target_reduction_pct must be between zero and 100")
    validate_tradeoff(task)
    for name in ("required_patterns", "required_scenes"):
        items = task[name]
        if (
            not isinstance(items, list)
            or not all(
                isinstance(v, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", v)
                for v in items
            )
            or len(items) != len(set(items))
        ):
            raise ValueError(f"invalid {name}")
    if not task["required_patterns"] or not set(task["required_patterns"]) <= set(
        PATTERNS
    ):
        raise ValueError("declare supported Bayer patterns")
    for name in ("min_development_frames", "min_audit_frames"):
        if type(task[name]) is not int or task[name] <= 0:
            raise ValueError(f"invalid {name}")


def _pixels(array, bits, pattern):
    # Hash the same integer pixels identically across 8/16-bit containers and byte orders.
    description = json.dumps(
        [array.shape, bits, pattern], separators=(",", ":")
    ).encode()
    key = sha256(b"bayer/pixels/v1\0" + description + b"\0")
    key.update(np.ascontiguousarray(array, dtype="<u2").data)
    return key.hexdigest()


def _frames(frames, policy, task, inputs, reference):
    bits = policy["bit_depth"]
    raw_bits = task.get("raw_bit_depth", bits)
    for frame in frames:
        if not isinstance(frame, dict):
            raise ValueError("invalid frame record")
        raw = frame.get("raw")
        golden = frame.get("reference")
        pattern = frame.get("pattern")
        if (
            not isinstance(raw, np.ndarray)
            or raw.ndim != 2
            or not raw.size
            or raw.dtype.kind not in "iu"
            or int(raw.min()) < 0
            or int(raw.max()) >= 1 << raw_bits
            or pattern not in PATTERNS
            or not isinstance(golden, np.ndarray)
            or raw.shape != golden.shape[:2]
        ):
            raise ValueError(
                "raw must be aligned unpacked unsigned Bayer samples within bit depth"
            )
        # A different name, integer container or CFA label cannot turn the same
        # raster into an independent frame. The golden hash binds the phase.
        key = _pixels(raw, raw_bits, None)
        if key in inputs:
            raise ValueError("duplicate RAW frame")
        inputs.add(key)
        yield frame
        # assess() checks the original output's type, range and shape before resuming.
        reference.append((key, _pixels(golden, bits, pattern), frame.get("scene")))


def _require_coverage(task, quality, stage):
    reports = quality["frames"]
    role = "audit" if stage == "audit" else "development"
    if len(reports) < task[f"min_{role}_frames"]:
        raise ValueError(f"insufficient {role} frame count")
    missing = set(task["required_patterns"]) - {row["pattern"] for row in reports}
    if missing:
        raise ValueError(f"missing required Bayer patterns: {sorted(missing)}")
    missing = set(task["required_scenes"]) - {row["scene"] for row in reports}
    if missing:
        raise ValueError(f"missing required {role} scene classes: {sorted(missing)}")


def _limits(policy):
    limits = {"bayer_psnr_violations": 0, "bayer_uncovered_checks": 0}
    for group in ("false_color", "zipper", "texture", "cfa_site", "border"):
        if policy["mode"] == "green" and group == "false_color":
            continue
        for label in ("p99", "max"):
            limits[f"bayer_{group}_{label}"] = policy[group][f"{label}_limit_10bit"]
    return limits


def _feedback(quality, policy, decision):
    # Only aggregate numeric readings get sent to research. The full record stays private.
    failures = quality["failures"]
    observed = {
        "bayer_psnr_violations": decision["psnr_violations"],
        "bayer_tier_area_violations": int(not decision["minimum_saving_met"]),
        "bayer_uncovered_checks": len(failures.get("coverage", {})),
    }
    finite = [
        metric["db"]
        for name, metric in quality["metrics"].items()
        if name.startswith("psnr") and metric["required"] and metric["db"] is not None
    ]
    if finite:
        observed["bayer_psnr_gap_db"] = decision["active_profile"]["psnr_gt_db"] - min(
            finite
        )
    for key, metric in quality["metrics"].items():
        if key.startswith("psnr") or metric.get("status") == "not_applicable":
            continue
        group = key.split(".")[0]
        for label in ("p99", "max"):
            name = f"bayer_{group}_{label}"
            value = metric[f"{label}_10bit"]
            if value is not None:
                observed[name] = max(observed.get(name, 0), value)
    limits = {
        **_limits(policy),
        "bayer_psnr_gap_db": 0,
        "bayer_tier_area_violations": 0,
    }
    return [
        {
            "measure": name,
            "direction": "max",
            "scope": "overall",
            "observed": value,
            "limit": limits[name],
            "margin": limits[name] - value,
        }
        for name, value in sorted(observed.items())
    ]


class BayerGate:
    """Use the same gate after executing normalized CModels on development and audit data."""

    def __init__(self, quality_path, predictor_path, task_path):
        self.policy = read_json(quality_path)
        self.task = read_json(task_path)
        validate_task(self.task, self.policy)
        self.predictor = Predictor(Path(predictor_path))
        self._digests = {
            "policy_sha256": digest(self.policy),
            "task_sha256": digest(self.task),
            "predictor": self.predictor.identity(),
        }

    def identity(self):
        return deepcopy(self._digests)

    def objective(self):
        """Merge these declarations into the existing trusted adapter's objective."""
        channels = (
            " and each RGB channel"
            if (self.policy["mode"] == "rgb" and self.policy["require_channel_psnr"])
            else ""
        )
        return {
            "cost_model": {
                "unit": "adapter-cost-proxy",
                "metric": "prediction_plus_quality_reserve"
                if uses_reserve(self.task)
                else self.task["metric"],
                "target_reduction_pct": self.task["target_reduction_pct"],
                "fixture": self.predictor.identity()["fixture"],
            },
            "quality_limits": {
                **_limits(self.policy),
                "bayer_psnr_gap_db": 0,
                "bayer_tier_area_violations": 0,
            },
            "quality_rules": {
                "bayer_reference": "Original CModel output on the same RAW and IQ.",
                "bayer_psnr": f"Every {self.policy['mode']} frame{channels} strictly above 50 dB.",
                "bayer_specialists": "Worst supported frame, normalized to 10-bit codes. "
                "All metrics required. Insufficient coverage fails.",
                "bayer_patterns": self.task["required_patterns"].copy(),
                "bayer_profiles": deepcopy(
                    self.task.get("tradeoff", {}).get("profiles", [])
                ),
                "bayer_profile_rule": "Declare profile in the candidate graph before measurement. "
                "Disabled tiers are evaluated strictly. Approved tiers add reserve_pp percent of "
                "baseline to ranking cost only. Specialist and IP vetoes always apply.",
            },
        }

    def measure(
        self,
        cmodel_path,
        frames,
        *,
        stage="development",
        existing=None,
        profile="strict",
    ):
        """An unavailable measurement is an execution failure, never a zero cost.

        'existing' can carry checks already enforced by the IP. They can only veto.
        The returned cost and native-code errors describe the new frozen objective.
        """
        if stage not in ("baseline", "development", "audit"):
            raise ValueError("invalid measurement stage")
        if (
            digest(self.task) != self._digests["task_sha256"]
            or digest(self.policy) != self._digests["policy_sha256"]
        ):
            raise ValueError("task or quality policy changed after construction")
        inputs, reference = set(), []
        quality = assess(
            _frames(frames, self.policy, self.task, inputs, reference), self.policy
        )
        _require_coverage(self.task, quality, stage)
        if stage == "baseline" and not (quality["passes"] and quality["exact"]):
            raise ValueError("baseline must reproduce the development golden exactly")
        if existing is None:
            existing = {"passes": True, "exact": True}
        if not isinstance(existing, dict) or any(
            type(existing.get(k)) is not bool for k in ("passes", "exact")
        ):
            raise ValueError("existing IP checks require boolean passes and exact")
        diagnostics = deepcopy(existing.get("diagnostics", {}))
        if not isinstance(diagnostics, dict) or "bayer_evidence" in diagnostics:
            raise ValueError("invalid existing IP diagnostics")
        area = self.predictor.measure(Path(cmodel_path))
        if not isfinite(area["value"]) or not 0 < area["value"] <= 2**53 - 1:
            raise ValueError("area estimate is outside Workflow cost range")
        # Legacy proxy breakdown and uncertainty refer to the old scorer. They
        # cannot describe the new predictor unless deliberately supplied again.
        for name in (
            "resource_components",
            "resource",
            "resource_stages",
            "resource_caches",
            "cost_uncertainty",
        ):
            diagnostics.pop(name, None)
        decision = assess_profile(
            self.task,
            quality,
            area,
            profile=profile,
            existing_passes=existing["passes"],
            stage=stage,
        )
        margins = _feedback(quality, self.policy, decision)
        diagnostics.setdefault("quality_margins", []).extend(margins)
        diagnostics.setdefault("quality_failures", []).extend(
            row for row in margins if row["margin"] < 0
        )
        evidence = {
            "version": 1,
            "stage": stage,
            "task": deepcopy(self.task),
            "policy": deepcopy(self.policy),
            **self.identity(),
            "inputs": sorted(inputs),
            "golden_sha256": digest(sorted(reference)),
            "area": area,
            "quality": quality,
            "profile": profile,
            "profile_decision": decision,
            "existing_passes": existing["passes"],
            "existing_exact": existing["exact"],
        }
        diagnostics["bayer_evidence"] = {**evidence, "sha256": digest(evidence)}
        if stage == "audit":
            diagnostics["sample_set_hash"] = digest(sorted(inputs))
        else:
            diagnostics["development_sample_count"] = quality["count"]
        return {
            "passes": decision["passes"],
            "exact": existing["exact"] and quality["exact"],
            "cost": decision["cost"],
            "error": quality["error"].copy(),
            "diagnostics": diagnostics,
        }
