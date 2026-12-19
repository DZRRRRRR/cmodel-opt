"""Verify the integrity and internal evidence of an offline workflow delivery."""

import argparse
from collections import Counter
from hashlib import sha256
from hmac import compare_digest
from html.parser import HTMLParser
import json
from math import isfinite
import os
from pathlib import Path
import re
import stat

from ispopt.studio.data import _autonomy_card

from .acceptance import classify_acceptance
from .assurance import unrestricted_provider_roles
from .review import (
    ERROR,
    GUIDANCE,
    RESOURCE,
    STRATEGIES,
    best,
    check_export,
    comparison,
    markdown,
)


_FILES = frozenset(
    {
        "delivery.json",
        "summary.json",
        "report.md",
        "task-card.json",
        "task-card.md",
        "studio.json",
        "studio.html",
    }
)
_CHECKSUMS = "SHA256SUMS"
_DIGEST = re.compile(r"[0-9a-f]{64}")
_MAX_BYTES = 256 * 1024 * 1024
_FILE_LIMITS = {
    _CHECKSUMS: 1024,
    "delivery.json": 4096,
    "task-card.json": 1024 * 1024,
    "task-card.md": 1024 * 1024,
}
_MAX_SAFE_INT = 2**53 - 1
_SCORED = ("exact", "bounded", "quality_failed")
_UNSCORED = ("invalid", "error", "duplicate")
_PROFILE = ("allowedLevels", "development", "kernelParameters", "resourceResolution")
_CARD_FIELDS = frozenset(
    {
        "version",
        "protocolHash",
        "mode",
        "intent",
        "selection",
        "provider",
        "budget",
        "groups",
        "quality",
        "costUnit",
        "iq",
        "candidateScope",
        "interface",
        "assets",
        "boundaries",
        "rules",
    }
)
_SUMMARY_FIELDS = frozenset(
    {
        "format",
        "mode",
        "intent",
        "adapter",
        "selection",
        "phase",
        "protocol_hash",
        "budget",
        "groups",
        "comparison",
    }
)
_GROUP_FIELDS = frozenset(
    {
        "id",
        "arm",
        "repeat",
        "strategy",
        "baseline_cost",
        "baseline_resources",
        "completed_rounds",
        "attempted",
        "passed_quality",
        "eligible",
        "first_eligible",
        "zero_error_best",
        "zero_error_count",
        "outcomes",
        "rounds",
        "attempts",
        "recommendations",
        "lock",
        "acceptance",
    }
)
_STUDIO_CASE_FIELDS = frozenset(
    {
        "id",
        "title",
        "description",
        "stage",
        "source",
        "phase",
        "intent",
        "selection",
        "model",
        "budget",
        "baseline",
        "quality",
        "review",
        "groups",
        "autonomy",
    }
)
_PILOT_CHECKS = (
    "real_project",
    "isolated_evaluator",
    "restricted_provider",
    "distinct_splits",
    "independent_holdout",
    "sample_contract",
    "numeric_quality_limits",
    "operator_semantics",
    "structured_design",
    "required_regressions",
    "proxy_breakdown",
    "cost_risk_bound",
)
_UNITS = (
    "adapter-cost-proxy",
    "weighted_llvm_ir_proxy",
    "matf_arch_llvm_schedule_proxy_v1",
)
_MESSAGES = {
    "invalid_path": "Delivery path must identify a readable regular directory.",
    "invalid_file_set": "File names do not match the formal delivery version.",
    "unsafe_file": "Delivery entries must be independent regular files within the size limit.",
    "invalid_checksums": "Checksum records do not cover the formal file set.",
    "trusted_digest_mismatch": "SHA256SUMS does not match the supplied trusted digest.",
    "invalid_trusted_digest": "The supplied SHA-256 digest must contain 64 hexadecimal digits.",
    "file_digest_mismatch": "A delivery file does not match its checksum.",
    "invalid_json": "A JSON document is malformed, ambiguous, or outside encoding limits.",
    "unsupported_version": "The delivery schema version is unsupported.",
    "identity_mismatch": "Delivery, task card, and review identity are inconsistent.",
    "budget_mismatch": "The frozen group and slot budget is missing or contradictory.",
    "invalid_task_card": "Frozen task-card fields are missing or contradictory.",
    "invalid_search_evidence": "Candidate search and selection evidence is contradictory.",
    "invalid_lock": "The recorded lock does not follow the frozen selection policy.",
    "invalid_acceptance": "Independent disposition lacks consistent acceptance or rollback evidence.",
    "invalid_comparison": "The pair coverage or retained-result comparison is inconsistent.",
    "invalid_studio": "Studio evidence does not agree with the frozen card or review.",
    "studio_embedding_mismatch": "The Studio HTML must embed exactly the exported Studio dataset.",
    "invalid_studio_markup": "The Studio HTML contains unexpected active elements or scripts.",
    "invalid_report": "The review Markdown disagrees with the structured review.",
    "invalid_card_report": "The task Markdown lacks or contradicts the frozen task card.",
    "invalid_node_evidence": "Node evidence is missing or contradictory.",
    "no_improvement": "No independently accepted lower-cost candidate is recorded for exploration.",
    "pilot_requirements_unmet": "The independently verified delivery does not meet the engineering pilot gate.",
}


class VerificationError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _check(condition, code):
    if not condition:
        raise VerificationError(code)


def _same(left, right):
    """Equality that does not equate booleans and numbers."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _same(value, right[key]) for key, value in left.items()
        )
    if isinstance(left, list):
        return len(left) == len(right) and all(map(_same, left, right))
    return left == right


def _number(value, *, positive=False):
    return (
        type(value) in (int, float)
        and isfinite(value)
        and (value > 0 if positive else value >= 0)
    )


def _count(value, low, high):
    return type(value) is int and low <= value <= high


def _digest(value):
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def _keys(value, expected, code):
    _check(isinstance(value, dict) and value.keys() == expected, code)


def _projection(value, fields, code):
    _check(isinstance(value, dict) and all(key in value for key in fields), code)
    return {key: value[key] for key in fields}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _parse_float(value):
    number = float(value)
    if not isfinite(number):
        raise ValueError("nonfinite JSON number")
    return number


def _parse_int(value):
    if len(value) > 17:
        raise ValueError("integer outside interoperable range")
    number = int(value)
    if abs(number) > _MAX_SAFE_INT:
        raise ValueError("integer outside interoperable range")
    return number


def _reject_constant(value):
    raise ValueError("nonstandard JSON number")


def _json(raw):
    try:
        value = json.loads(
            raw.decode("utf-8") if isinstance(raw, bytes) else raw,
            object_pairs_hook=_unique_object,
            parse_float=_parse_float,
            parse_int=_parse_int,
            parse_constant=_reject_constant,
        )
        # Round-tripping through UTF-8 rejects escaped lone UTF-16 surrogates.
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        _check(isinstance(value, dict), "invalid_json")
        return value
    except (ValueError, RecursionError):
        raise VerificationError("invalid_json") from None


def _read_file(directory, name):
    descriptor = None
    limit = _FILE_LIMITS.get(name, _MAX_BYTES)
    try:
        descriptor = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
        before = os.fstat(descriptor)
        _check(
            stat.S_ISREG(before.st_mode)
            and before.st_nlink == 1
            and before.st_size <= limit,
            "unsafe_file",
        )
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = None
            raw = stream.read(before.st_size + 1)
            after = os.fstat(stream.fileno())
        _check(
            len(raw) == before.st_size == after.st_size
            and before.st_mtime_ns == after.st_mtime_ns
            and before.st_ctime_ns == after.st_ctime_ns,
            "unsafe_file",
        )
        return raw
    except OSError:
        raise VerificationError("unsafe_file") from None
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _read_bundle(path, trusted):
    try:
        path = Path(path)
        _check(".." not in path.parts, "invalid_path")
        directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except (OSError, TypeError, ValueError):
        raise VerificationError("invalid_path") from None
    try:
        names = set(os.listdir(directory))
        variants = [_FILES, _FILES | {"nodes.json"}]
        _check(
            any(names == files | {_CHECKSUMS} for files in variants), "invalid_file_set"
        )
        sums = _read_file(directory, _CHECKSUMS)
        manifest_digest = sha256(sums).hexdigest()
        if trusted is not None:
            _check(compare_digest(manifest_digest, trusted), "trusted_digest_mismatch")
        try:
            records = sums.decode("ascii").splitlines(keepends=True)
        except UnicodeError:
            raise VerificationError("invalid_checksums") from None
        expected_names = sorted(names - {_CHECKSUMS})
        _check(len(records) == len(expected_names), "invalid_checksums")
        files = {}
        for name, record in zip(expected_names, records):
            value = record[:64]
            _check(
                _digest(value) and record == f"{value}  {name}\n", "invalid_checksums"
            )
            raw = _read_file(directory, name)
            _check(
                compare_digest(sha256(raw).hexdigest(), value), "file_digest_mismatch"
            )
            files[name] = raw
        _check(set(os.listdir(directory)) == names, "invalid_file_set")
        return files, manifest_digest
    except OSError:
        raise VerificationError("unsafe_file") from None
    finally:
        os.close(directory)


class _StudioEmbedding(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.count = 0
        self.capturing = False
        self.closed = False
        self.payload = []
        self.scripts = 0

    def handle_starttag(self, tag, attributes):
        fields = dict(attributes)
        _check(
            tag not in {"base", "embed", "form", "frame", "iframe", "link", "object"}
            and not (tag == "meta" and "http-equiv" in fields)
            and not any(
                key.startswith("on") or key in {"src", "srcset"} for key in fields
            )
            and not any(
                isinstance(value, str) and not value.startswith("#")
                for key, value in attributes
                if key == "href" or key.endswith(":href")
            ),
            "invalid_studio_markup",
        )
        if tag == "script":
            self.scripts += 1
        if any(key == "id" and value == "studio-data" for key, value in attributes):
            self.count += 1
            _check(
                tag == "script"
                and fields == {"type": "application/json", "id": "studio-data"}
                and len(attributes) == len(fields),
                "studio_embedding_mismatch",
            )
            self.capturing = True
        elif tag == "script":
            _check(not fields, "invalid_studio_markup")

    def handle_data(self, data):
        if self.capturing:
            self.payload.append(data)

    def handle_endtag(self, tag):
        if self.capturing and tag == "script":
            self.closed = True
            self.capturing = False


def _html_evidence(raw, studio):
    parser = _StudioEmbedding()
    try:
        parser.feed(raw.decode("utf-8"))
        parser.close()
    except (ValueError, AssertionError, RecursionError):
        raise VerificationError("studio_embedding_mismatch") from None
    _check(parser.count == 1 and parser.closed, "studio_embedding_mismatch")
    _check(parser.scripts == 2, "invalid_studio_markup")
    _check(_same(_json("".join(parser.payload)), studio), "studio_embedding_mismatch")


def _validate_identity(delivery, card, summary, files):
    code = "identity_mismatch"
    version = delivery.get("version")
    _check(type(version) is int and version in (1, 2), "unsupported_version")
    version_fields = {"version", "id", "protocolHash"}
    expected_files = _FILES
    if version == 2:
        version_fields.add("runtimeHash")
        expected_files = expected_files | {"nodes.json"}
        _check(_digest(delivery.get("runtimeHash")), code)
    _check(files.keys() == expected_files, "invalid_file_set")
    _keys(delivery, version_fields, code)
    _keys(summary, _SUMMARY_FIELDS, code)
    _check(
        isinstance(delivery["id"], str)
        and re.fullmatch(r"[0-9a-f]{48}", delivery["id"]) is not None
        and _digest(delivery["protocolHash"])
        and delivery["protocolHash"]
        == card.get("protocolHash")
        == summary.get("protocol_hash")
        and type(card.get("version")) is int
        and card["version"] == 1
        and type(summary.get("format")) is int
        and summary["format"] == 1,
        code,
    )
    for field, values in (
        ("mode", ("single", "comparison")),
        ("intent", ("smoke", "exploration")),
        ("selection", ("cheapest", "exact-preferred")),
    ):
        _check(summary.get(field) in values and summary[field] == card.get(field), code)
    _check(
        summary.get("phase") == "audited"
        and summary.get("adapter") in ("local", "matf-arch")
        and card.get("candidateScope")
        == (
            "matf-native-graph"
            if summary["adapter"] == "matf-arch"
            else "adapter-native-graph"
        ),
        code,
    )


def _validate_card(card, summary, version):
    from .assurance import probe_id
    from .autonomous import GATE_KEYS

    code = "invalid_task_card"
    present = card.keys() & set(_PROFILE)
    _check(
        (not present or present == set(_PROFILE))
        and (not present or summary["adapter"] == "matf-arch")
        and (version == 1 or summary["adapter"] != "matf-arch" or bool(present)),
        code,
    )
    extra = (
        {
            "executionPolicy",
            "identity",
            "qualification",
            "semantics",
            "assurance",
            "baselineChecks",
        }
        if version == 2
        else set()
    )
    if version == 2 and "fixedProbes" in card:
        extra.add("fixedProbes")
    if version == 2 and "prestudy" in card:
        extra.add("prestudy")
        study = card["prestudy"]
        _keys(study, {"version", "maxCalls", "briefHash"}, code)
        _check(
            _count(study["version"], 1, 1)
            and _count(study["maxCalls"], 2, 2)
            and _digest(study["briefHash"])
            and card["mode"] == "single"
            and all(row.get("strategy") == "research" for row in card["groups"]),
            code,
        )
    if version == 2 and "deepResearch" in card:
        extra.add("deepResearch")
        deep = card["deepResearch"]
        _keys(deep, {"version", "maxStepsPerRound", "briefHash"}, code)
        _check(
            "prestudy" not in card
            and _count(deep["version"], 1, 1)
            and _count(deep["maxStepsPerRound"], 3, 12)
            and _digest(deep["briefHash"])
            and card["mode"] == "single"
            and all(row.get("strategy") == "research" for row in card["groups"]),
            code,
        )
    if version == 2 and "leadResearch" in card:
        from .lead_evidence import research_group_ids, validate_policy

        extra.add("leadResearch")
        _check(
            not {"prestudy", "deepResearch"} & card.keys(),
            code,
        )
        try:
            validate_policy(card["leadResearch"])
            required = research_group_ids(card["groups"])
            prefix = "single-" if card["mode"] == "single" else "system-"
            _check(all(key.startswith(prefix) for key in required), code)
        except (TypeError, ValueError, KeyError):
            _check(False, code)
    _keys(card, _CARD_FIELDS | present | extra, code)
    _check(card.get("costUnit") in _UNITS, code)
    _check(
        card.get("interface")
        == (
            {"inputBits": 10, "outputBits": 10, "inputs": 2}
            if summary["adapter"] == "matf-arch"
            else None
        )
        and "interface" in card,
        code,
    )
    provider = card.get("provider")
    _keys(provider, {"kind", "fingerprint"}, code)
    _check(
        provider["kind"] in ("local", "openai-compatible")
        and _digest(provider["fingerprint"]),
        code,
    )
    assets = card.get("assets")
    _keys(assets, {"iq", "quality"}, code)
    _check(all(map(_digest, assets.values())), code)
    _check(
        _same(
            card.get("boundaries"),
            {
                "modelMayReceiveCandidateSource": True,
                "development": "development-evidence",
                "holdout": "never-sent",
            },
        ),
        code,
    )
    _check(
        _same(
            card.get("rules"),
            {
                "providerAttemptsPerRound": 3,
                "retention": "verify-or-original",
                "restart": "resume-frozen",
            },
        ),
        code,
    )
    iq = card.get("iq")
    _check(
        isinstance(iq, dict)
        and iq.keys()
        <= {"black_level", "input_bits", "gain_numerator", "gain_denominator"}
        and all(type(value) is int for value in iq.values()),
        code,
    )
    quality = card.get("quality")
    _keys(quality, {"thresholds", "numericRules"}, code)
    thresholds = quality["thresholds"]
    _check(
        isinstance(thresholds, dict)
        and thresholds.keys() <= set(ERROR)
        and (summary["adapter"] != "matf-arch" or thresholds.keys() == set(ERROR))
        and all(_number(value) for value in thresholds.values())
        and isinstance(quality["numericRules"], list),
        code,
    )
    rules = {}
    fixed = card.get("fixedProbes")
    signed_response_keys = {
        "static_reference_min_response",
        "moving_patch_min_low_response",
        "flash_max_response",
    }
    for rule in quality["numericRules"]:
        _keys(rule, {"key", "direction", "value"}, code)
        key = rule["key"]
        value = rule["value"]
        _check(
            isinstance(key, str)
            and key in GATE_KEYS
            and key not in rules
            and rule["direction"] == ("min" if "_min_" in key else "max"),
            code,
        )
        probe = (
            fixed.get(probe_id(key))
            if version == 2 and isinstance(fixed, dict) and key in signed_response_keys
            else None
        )
        if probe is None:
            _check(_number(value), code)
        else:
            _check(
                isinstance(probe, dict)
                and type(value) in (int, float)
                and -_MAX_SAFE_INT <= value <= _MAX_SAFE_INT
                and _same(value, probe.get("limit"))
                and rule["direction"] == probe.get("direction"),
                code,
            )
        rules[key] = value
    aliases = {
        "mae": "all_vs_original_mae",
        "p99": "pixel_vs_original_p99",
        "max": "pixel_vs_original_max",
    }
    derived = {
        metric: rules.get(metric, rules.get(alias))
        for metric, alias in aliases.items()
        if metric in rules or alias in rules
    }
    _check(_same(thresholds, derived), code)
    projected = _autonomy_card(card)
    _check(
        projected is not None
        and _same(projected["quality"], quality)
        and _same(projected["iq"], iq)
        and _same(projected["interface"], card["interface"]),
        code,
    )
    for field in _PROFILE:
        if field in card:
            _check(_same(card[field], projected[field]), code)
    return projected


def _validate_budget(card, summary):
    code = "budget_mismatch"
    limits = {"rounds": 20, "batch": 8, "repeats": 10}
    budget = summary.get("budget")
    _keys(budget, limits.keys(), code)
    _check(all(_count(budget[key], 1, limit) for key, limit in limits.items()), code)
    arms = ("single",) if summary["mode"] == "single" else ("direct", "system")
    expected = {
        f"{arm}-{repeat:02}": (arm, repeat)
        for repeat in range(1, budget["repeats"] + 1)
        for arm in arms
    }
    _check(
        _same(
            card.get("budget"),
            {
                **budget,
                "totalSlots": len(expected) * budget["rounds"] * budget["batch"],
            },
        ),
        code,
    )
    card_groups = _groups(card.get("groups"), expected, code)
    groups = _groups(summary.get("groups"), expected, code)
    for identity, group in groups.items():
        frozen = card_groups[identity]
        _keys(frozen, {"id", "arm", "repeat", "strategy", "baselineCost"}, code)
        _check(
            group.get("strategy") in STRATEGIES
            and (
                group["strategy"] == "direct"
                if group["arm"] == "direct"
                else group["strategy"] != "direct" or group["arm"] == "single"
            )
            and group["strategy"] == frozen["strategy"]
            and _number(group.get("baseline_cost"), positive=True)
            and _same(group["baseline_cost"], frozen["baselineCost"]),
            code,
        )
    return budget, groups


def _groups(rows, expected, code):
    _check(isinstance(rows, list), code)
    groups = {}
    for row in rows:
        identity = _projection(row, ("id", "arm", "repeat"), code)
        name = identity["id"]
        _check(
            isinstance(name, str)
            and name in expected
            and name not in groups
            and _same([identity["arm"], identity["repeat"]], list(expected[name])),
            code,
        )
        groups[name] = row
    _check(groups.keys() == expected.keys(), code)
    return groups


def _resources(value, code):
    _check(
        isinstance(value, dict)
        and value.keys() <= set(RESOURCE)
        and all(_number(item) for item in value.values()),
        code,
    )


def _evaluation(value, *, scored, code):
    _keys(value, {"cost", "passes", "exact", "error", "resources"}, code)
    _check(type(value["passes"]) is bool and type(value["exact"]) is bool, code)
    _resources(value["resources"], code)
    if scored:
        _keys(value["error"], set(ERROR), code)
        _check(
            _number(value["cost"], positive=True)
            and all(_number(item) for item in value["error"].values()),
            code,
        )
    else:
        _check(
            _same(
                value,
                {
                    "cost": None,
                    "passes": False,
                    "exact": False,
                    "error": {},
                    "resources": {},
                },
            ),
            code,
        )


def _consistent_pass(evaluation, thresholds):
    errors = evaluation["error"]
    return (
        not evaluation["exact"] or all(value == 0 for value in errors.values())
    ) and all(errors[key] <= limit for key, limit in thresholds.items())


def _validate_search(group, budget, selection, thresholds):
    code = "invalid_search_evidence"
    _keys(group, _GROUP_FIELDS, code)
    attempts = group.get("attempts")
    baseline = group["baseline_cost"]
    rounds, batch = budget["rounds"], budget["batch"]
    _check(
        isinstance(attempts, list)
        and len(attempts) == rounds * batch
        and _same(group.get("attempted"), len(attempts))
        and _same(group.get("completed_rounds"), rounds),
        "budget_mismatch",
    )
    _resources(group.get("baseline_resources"), code)
    for index, attempt in enumerate(attempts):
        _keys(
            attempt,
            {
                "id",
                "round",
                "slot",
                "category",
                "evaluation",
                "eligible",
                "failure_kind",
            },
            code,
        )
        position = [f"c{index + 1:03}", index // batch + 1, index % batch + 1]
        _check(
            _same([attempt["id"], attempt["round"], attempt["slot"]], position),
            "budget_mismatch",
        )
        category = attempt["category"]
        _check(
            category in _SCORED + _UNSCORED
            and attempt["failure_kind"] in (*GUIDANCE, None),
            code,
        )
        evaluation = attempt["evaluation"]
        _evaluation(evaluation, scored=category in _SCORED, code=code)
        if category in _SCORED:
            _check(
                category
                == (
                    ("exact" if evaluation["exact"] else "bounded")
                    if evaluation["passes"]
                    else "quality_failed"
                )
                and (
                    not evaluation["passes"] or _consistent_pass(evaluation, thresholds)
                ),
                code,
            )
        expected_eligible = evaluation["passes"] and evaluation["cost"] < baseline
        _check(attempt["eligible"] is expected_eligible, code)
    eligible = [row for row in attempts if row["eligible"]]
    exact = [row for row in eligible if row["evaluation"]["exact"]]
    expected_fields = {
        "passed_quality": sum(row["evaluation"]["passes"] for row in attempts),
        "eligible": len(eligible),
        "first_eligible": eligible[0]["id"] if eligible else None,
        "zero_error_best": best(exact),
        "zero_error_count": len(exact),
        "outcomes": dict(Counter(row["category"] for row in attempts)),
        "rounds": [
            {
                "round": number,
                "best": best(row for row in eligible if row["round"] == number),
                "incumbent": best(row for row in eligible if row["round"] <= number),
            }
            for number in range(1, rounds + 1)
        ],
    }
    _check(_same(_projection(group, expected_fields, code), expected_fields), code)
    code = "invalid_lock"
    lock = group.get("lock")
    _keys(lock, {"id", "hash", "cost", "require_exact"}, code)
    require_exact = bool(exact) and selection == "exact-preferred"
    chosen = best(exact if require_exact else eligible) or {
        "id": "original",
        "cost": baseline,
    }
    _check(
        _digest(lock["hash"])
        and lock["require_exact"] is require_exact
        and _same({"id": lock["id"], "cost": lock["cost"]}, chosen),
        code,
    )


def _validate_acceptance(group, thresholds, adapter, *, version):
    code = "invalid_acceptance"
    acceptance = group.get("acceptance")
    _check(isinstance(acceptance, dict), code)
    unit = acceptance.get("sample_unit")
    _check(
        unit in ("frame_pairs", "samples")
        and (adapter != "matf-arch" or unit == "frame_pairs"),
        code,
    )
    fields = {
        "status",
        "outcome",
        "reason_code",
        "retained",
        "cost",
        "saving_pct",
        "sample_count",
        "sample_unit",
        "seed_commitment",
        "evaluation",
        "fallback",
    }
    if unit == "frame_pairs":
        fields.add("frame_pairs")
    if "sample_set_hash" in acceptance:
        _check(
            version == 2
            and acceptance.get("status") == "complete"
            and _digest(acceptance["sample_set_hash"]),
            code,
        )
        fields.add("sample_set_hash")
    _keys(acceptance, fields, code)

    lock, baseline = group["lock"], group["baseline_cost"]
    evaluation = acceptance["evaluation"]
    samples = acceptance["sample_count"]
    status = acceptance["status"]
    retained = acceptance["retained"]
    _check(
        _digest(acceptance["seed_commitment"])
        and status in ("complete", "failed", "interrupted")
        and retained in (lock["id"], "original")
        and (samples is None or _count(samples, 1, _MAX_SAFE_INT))
        and (unit != "frame_pairs" or _same(samples, acceptance["frame_pairs"])),
        code,
    )
    if status == "complete":
        _check(samples is not None and evaluation is not None, code)
        _evaluation(evaluation, scored=True, code=code)
        if evaluation["passes"] and not _consistent_pass(evaluation, thresholds):
            # Published nonzero exact errors may only support a recorded failure.
            _check(
                evaluation["exact"]
                and any(value != 0 for value in evaluation["error"].values())
                and retained == "original"
                and acceptance["outcome"] != "passed",
                code,
            )
    else:
        _check(samples is None and evaluation is None and retained == "original", code)

    actual_cost = baseline if retained == "original" else lock["cost"]
    source = {
        "status": status,
        "retained": retained,
        "retained_cost": actual_cost,
        "frame_pairs": samples,
        "evaluation": evaluation,
    }
    outcome, reason, fallback, effective = classify_acceptance(source, lock, baseline)
    _check(
        outcome != "unverified"
        and (outcome == "passed" or retained == "original")
        and acceptance["outcome"] == outcome
        and acceptance["reason_code"] == reason
        and acceptance["fallback"] is fallback
        and _same(acceptance["cost"], effective)
        and _same(
            acceptance["saving_pct"],
            (
                100 * (baseline - effective) / baseline
                if effective is not None
                else None
            ),
        ),
        code,
    )
    if fallback:
        return "rollback"
    return "retained" if retained == "original" else "improvement"


def _validate_recommendations(group):
    advice = []
    outcomes = group["outcomes"]
    if outcomes.get("quality_failed"):
        advice.append("address_quality_failures")
    if outcomes.get("invalid") or outcomes.get("error"):
        advice.append("preflight_integer_and_topology")
    if outcomes.get("duplicate"):
        advice.append("vary_candidate_mechanisms")
    if not group["eligible"]:
        advice.append("review_no_cost_improvement")
    acceptance = group["acceptance"]
    if acceptance["outcome"] != "passed":
        advice.append("review_independent_failure")
    elif acceptance["retained"] != "original":
        advice.append("validate_deployment")
    _check(_same(group["recommendations"], advice), "invalid_search_evidence")


def _studio_metrics(studio, evaluation):
    code = "invalid_studio"
    actual = _projection(
        studio, ("cost", "passes", "exact", "error", "resources"), code
    )
    if evaluation is None or evaluation["cost"] is None:
        expected = {
            "cost": None,
            "passes": None,
            "exact": None,
            "error": {},
            "resources": {},
        }
        _check(_same(expected, actual), code)
        return
    _check(isinstance(actual["resources"], dict), code)
    actual["resources"] = {
        key: actual["resources"].get(key) for key in evaluation["resources"]
    }
    _check(_same(actual, evaluation), code)


def _studio_group(group, studio, budget, version):
    code = "invalid_studio"
    _check(
        studio.get("strategy") == group["strategy"]
        and studio.get("locked") == group["lock"]["id"],
        code,
    )
    expected = group["attempts"]
    attempts = studio.get("attempts")
    _check(isinstance(attempts, list) and len(attempts) == len(expected), code)
    identity_fields = ("id", "round", "slot", "category")
    for actual, row in zip(attempts, expected):
        _check(
            _same(
                _projection(actual, identity_fields, code),
                {key: row[key] for key in identity_fields},
            ),
            code,
        )
        _studio_metrics(actual, row["evaluation"])
    rounds = studio.get("rounds")
    _check(isinstance(rounds, list) and len(rounds) == budget["rounds"], code)
    for number, turn in enumerate(rounds, 1):
        start = (number - 1) * budget["batch"]
        _check(
            _same(
                _projection(turn, ("round", "attempts"), code),
                {
                    "round": number,
                    "attempts": [
                        row["id"] for row in expected[start : start + budget["batch"]]
                    ],
                },
            ),
            code,
        )
    acceptance = group["acceptance"]
    unit = "对帧" if acceptance["sample_unit"] == "frame_pairs" else "个样本"
    outcome = acceptance["outcome"]
    rendered_outcome = "execution_error" if outcome == "interrupted" else outcome
    rendered_status = (
        "回退"
        if acceptance["fallback"]
        else {
            "passed": "通过",
            "failed": "未通过",
            "execution_error": "执行失败",
            "interrupted": "执行失败",
        }[outcome]
    )
    fields = {
        "status": rendered_status,
        "outcome": rendered_outcome,
        "reasonCode": acceptance["reason_code"],
        "fallback": acceptance["fallback"],
        "requiresExact": group["lock"]["require_exact"],
        "retained": acceptance["retained"],
        "retainedCost": acceptance["cost"],
        "pairs": acceptance["sample_count"],
        "sampleUnit": unit,
    }
    audit = studio.get("audit")
    _check(
        _same(_projection(audit, fields, code), fields)
        and _same(
            _projection(studio, ("retained", "retainedCost"), code),
            {"retained": acceptance["retained"], "retainedCost": acceptance["cost"]},
        ),
        code,
    )
    _studio_metrics(audit, acceptance["evaluation"])
    if version == 2:
        from ispopt.studio.evolution import validate_evolution

        try:
            validate_evolution(studio.get("evolution"), group=studio)
        except (ValueError, TypeError, KeyError):
            raise VerificationError(code) from None


def _studio_events(events, groups, budget):
    code = "invalid_studio"
    _check(isinstance(events, list) and len(events) >= 6, code)
    keys = ("seq", "kind", "phase", "group", "round")
    completed = {}
    transitions = {
        "prepared": [],
        "locking": [],
        "auditing": [],
        "delivering": [],
        "delivered": [],
    }
    previous = 0
    for raw in events:
        event = _projection(raw, keys, code)
        number = event["seq"]
        _check(_count(number, previous + 1, _MAX_SAFE_INT), code)
        previous = number
        kind = event["kind"]
        _check(isinstance(kind, str), code)
        if kind in transitions:
            transitions[kind].append(number)
        if kind == "round_completed":
            group, turn = event["group"], event["round"]
            _check(
                isinstance(group, str)
                and group in groups
                and _count(turn, 1, budget["rounds"])
                and (group, turn) not in completed
                and event["phase"] == "search",
                code,
            )
            completed[group, turn] = number
    _check(
        len(completed) == len(groups) * budget["rounds"]
        and transitions["prepared"] == [events[0]["seq"]]
        and transitions["delivered"] == [previous]
        and all(transitions[kind] for kind in transitions)
        and transitions["prepared"][0]
        < min(completed.values())
        <= max(completed.values())
        < min(transitions["locking"])
        < min(transitions["auditing"])
        < min(transitions["delivering"])
        < previous,
        code,
    )
    for identity in groups:
        ordered = [completed[identity, turn] for turn in range(1, budget["rounds"] + 1)]
        _check(ordered == sorted(ordered), code)


def _validate_studio(studio, summary, card, projected, groups, budget, version):
    code = "invalid_studio"
    _keys(studio, {"version", "defaultCase", "defaultGroup", "cases"}, code)
    cases = studio.get("cases")
    _check(
        type(studio.get("version")) is int
        and studio["version"] == 1
        and isinstance(cases, list)
        and len(cases) == 1,
        code,
    )
    case = cases[0]
    permitted = _STUDIO_CASE_FIELDS | ({"evidence"} if version == 2 else set())
    _check(isinstance(case, dict) and case.keys() <= permitted, code)
    fields = ("phase", "intent", "selection", "budget")
    _check(
        _same(_projection(case, fields, code), {key: summary[key] for key in fields})
        and case.get("id") == studio.get("defaultCase") == "workflow-1",
        code,
    )
    studio_groups = _groups(
        case.get("groups"),
        {key: (row["arm"], row["repeat"]) for key, row in groups.items()},
        code,
    )
    _check(
        isinstance(studio.get("defaultGroup"), str)
        and studio["defaultGroup"] in studio_groups,
        code,
    )
    for group in groups.values():
        _studio_group(group, studio_groups[group["id"]], budget, version)
    baseline = case.get("baseline")
    first = next(iter(studio_groups.values()))
    first_summary = groups[first["id"]]
    _check(
        _same(
            _projection(baseline, ("cost",), code),
            {"cost": first_summary["baseline_cost"]},
        ),
        code,
    )
    baseline_resources = baseline.get("resources")
    _check(
        isinstance(baseline_resources, dict)
        and _same(
            {
                key: baseline_resources.get(key)
                for key in first_summary["baseline_resources"]
            },
            first_summary["baseline_resources"],
        ),
        code,
    )
    _check(
        baseline.get("passes") is True
        and baseline.get("exact") is True
        and isinstance(baseline.get("error"), dict)
        and baseline["error"].keys() == set(ERROR)
        and all(_number(value) and value == 0 for value in baseline["error"].values()),
        code,
    )
    quality = _projection(
        case.get("quality"), ("thresholds", "auditPairs", "sampleUnit"), code
    )
    thresholds = quality.pop("thresholds")
    frozen_thresholds = card["quality"]["thresholds"]
    _check(
        _same(thresholds, frozen_thresholds)
        or (
            version == 1
            and summary["adapter"] == "local"
            and isinstance(thresholds, dict)
            and thresholds.keys() <= frozen_thresholds.keys()
            and all(
                _same(value, frozen_thresholds[key])
                for key, value in thresholds.items()
            )
        ),
        code,
    )
    _check(
        _same(
            quality,
            {
                "auditPairs": first["audit"]["pairs"],
                "sampleUnit": first["audit"]["sampleUnit"],
            },
        ),
        code,
    )
    if "development" in card:
        _check(
            _same(
                case["quality"].get("developmentPairs"),
                card["development"]["sampleCount"],
            ),
            code,
        )
    autonomy = case.get("autonomy")
    _check(
        _same(
            _projection(autonomy, ("version", "execution", "reason"), code),
            {"version": 1, "execution": "delivered", "reason": None},
        ),
        code,
    )
    # V1 Studio releases before the task profile left these fields out entirely.
    legacy_profile = {
        key: value for key, value in projected.items() if key not in _PROFILE
    }
    _check(
        _same(autonomy.get("card"), projected)
        or (
            version == 1
            and not any(key in card for key in _PROFILE)
            and _same(autonomy.get("card"), legacy_profile)
        ),
        code,
    )
    _studio_events(autonomy.get("events"), groups, budget)


def _text_reports(files, summary, card):
    from .autonomous import _card_markdown

    for name, renderer, value, code in (
        ("report.md", markdown, summary, "invalid_report"),
        ("task-card.md", _card_markdown, card, "invalid_card_report"),
    ):
        try:
            _check(files[name] == renderer(value).encode("utf-8"), code)
        except (KeyError, TypeError, ValueError, OverflowError):
            raise VerificationError(code) from None


def _calibration_queue(card, nodes):
    controls = card.get("assurance") or {}
    limit = controls.get("maxRelativeCostUncertainty")
    if nodes is None or limit is None:
        return {"status": "not_configured"}
    candidates = []
    for slot in nodes["trace"]["slots"]:
        checks = slot["checks"]
        if checks is None or checks["withinCostRisk"] is not False:
            continue
        risk = checks["costUncertainty"]
        candidates.append(
            {
                "group": slot["group"],
                "candidate": slot["id"],
                "graph_hash": slot["graphHash"],
                "structure_hash": slot["structureHash"],
                "method": risk["method"],
                "relative": risk["relative"],
                "limit": limit,
            }
        )
    return {"status": "configured", "candidates": candidates}


def _verify(files):
    delivery = _json(files["delivery.json"])
    summary = _json(files["summary.json"])
    card = _json(files["task-card.json"])
    studio = _json(files["studio.json"])
    _validate_identity(delivery, card, summary, files)
    version = delivery["version"]
    projected = _validate_card(card, summary, version)
    budget, groups = _validate_budget(card, summary)
    group_results = []
    for group in groups.values():
        _validate_search(
            group, budget, summary["selection"], card["quality"]["thresholds"]
        )
        decision = _validate_acceptance(
            group, card["quality"]["thresholds"], summary["adapter"], version=version
        )
        if summary["intent"] == "smoke" and decision == "improvement":
            decision = "candidate_retained"
        _validate_recommendations(group)
        acceptance = group["acceptance"]
        group_results.append(
            {
                "id": group["id"],
                "decision": decision,
                "acceptance": acceptance["outcome"],
                "retained": acceptance["retained"],
                "baseline_cost": group["baseline_cost"],
                "effective_cost": acceptance["cost"],
                "saving_pct": acceptance["saving_pct"],
                "sample_count": acceptance["sample_count"],
                "sample_unit": acceptance["sample_unit"],
                **(
                    {"sample_set_hash": acceptance["sample_set_hash"]}
                    if "sample_set_hash" in acceptance
                    else {}
                ),
            }
        )
    paired = summary["mode"] == "comparison"
    expected = comparison(groups.values(), budget) if paired else None
    _check(
        "comparison" in summary and _same(summary["comparison"], expected),
        "invalid_comparison",
    )
    try:
        check_export(summary)
    except ValueError:
        raise VerificationError("invalid_search_evidence") from None
    _validate_studio(studio, summary, card, projected, groups, budget, version)
    _html_evidence(files["studio.html"], studio)
    _text_reports(files, summary, card)
    readiness = nodes = None
    if version == 2:
        nodes = _json(files["nodes.json"])
        _check(
            _same(studio["cases"][0].get("evidence"), nodes), "invalid_node_evidence"
        )
        try:
            from .provenance import validate_nodes

            validate_nodes(
                nodes, summary=summary, card=card, delivery=delivery, studio=studio
            )
        except (ImportError, ValueError, TypeError, KeyError, IndexError):
            raise VerificationError("invalid_node_evidence") from None
        readiness = nodes.get("readiness")
    improved = summary["intent"] == "exploration" and any(
        group["decision"] == "improvement" for group in group_results
    )
    if summary["intent"] == "smoke":
        decision = "smoke"
    elif improved:
        decision = "improvement"
    elif any(group["decision"] == "rollback" for group in group_results):
        decision = "rollback"
    else:
        decision = "retained"
    return {
        "valid": True,
        "version": version,
        "decision": decision,
        "improved": improved,
        "intent": summary["intent"],
        "cost_unit": card["costUnit"],
        "groups": group_results,
        "calibration_queue": _calibration_queue(card, nodes),
        "engineering_readiness": _readiness_result(readiness, card),
        "unpaired_repeats": expected["unpaired"] if paired else [],
        "comparison": ("complete" if expected["complete"] else "unavailable")
        if paired
        else "not_applicable",
    }


def _readiness_result(readiness, card):
    if readiness is None:
        return None
    code = "invalid_node_evidence"
    _keys(readiness, {"version", "ready", "checks"}, code)
    _check(
        _same(readiness["version"], 1)
        and type(readiness["ready"]) is bool
        and isinstance(readiness["checks"], list),
        code,
    )
    passed = {}
    for item in readiness["checks"]:
        _keys(item, {"id", "passed"}, code)
        name = item["id"]
        _check(
            name in _PILOT_CHECKS
            and name not in passed
            and type(item["passed"]) is bool,
            code,
        )
        passed[name] = item["passed"]
    _check(
        set(passed) == set(_PILOT_CHECKS)
        and all(passed.values()) is readiness["ready"],
        code,
    )
    roles = unrestricted_provider_roles(card)
    return {
        "ready": readiness["ready"],
        "missing_checks": [key for key in _PILOT_CHECKS if not passed[key]],
        **({"unrestricted_roles": roles} if roles else {}),
    }


def _pilot_result(result):
    readiness = result["engineering_readiness"]
    groups = result["groups"]
    failed_acceptance = [row["id"] for row in groups if row["acceptance"] != "passed"]
    missing_sample_ids = [
        row["id"] for row in groups if not _digest(row.get("sample_set_hash"))
    ]
    sample_sets = {
        row["sample_set_hash"] for row in groups if row["id"] not in missing_sample_ids
    }
    conflicting_sample_ids = (
        [row["id"] for row in groups if row["id"] not in missing_sample_ids]
        if len(sample_sets) > 1
        else []
    )
    unpaired = result["unpaired_repeats"]
    conditions = {
        "v2_delivery": result["version"] == 2,
        "trusted_digest": result["trust"] == "external_digest_match",
        "engineering_readiness": readiness is not None and readiness["ready"],
        "independent_acceptance": bool(groups) and not failed_acceptance,
        "independent_sample_identity": bool(groups)
        and not missing_sample_ids
        and len(sample_sets) == 1,
        "comparable_groups": result["comparison"] in ("not_applicable", "complete"),
    }
    return {
        "ready": all(conditions.values()),
        "missing_conditions": [key for key, met in conditions.items() if not met],
        "missing_checks": readiness["missing_checks"] if readiness is not None else [],
        "failed_acceptance_groups": failed_acceptance,
        "missing_sample_identity_groups": missing_sample_ids,
        "conflicting_sample_identity_groups": conflicting_sample_ids,
        "unpaired_repeats": unpaired,
    }


def verify_delivery(
    path, *, expected_sha256=None, require_improvement=False, require_pilot=False
):
    """Verify a finished delivery without loading a project or calling its evaluator.

    The optional trusted SHA-256 digest is the digest of the SHA256SUMS bytes.
    Returned errors contain stable codes and never echo data supplied by the archive.
    """
    result = {
        "valid": False,
        "passed": False,
        "decision": "invalid",
        "improved": False,
        "sha256sums_sha256": None,
        "trust": "internal_consistency",
        "groups": [],
        "calibration_queue": None,
        "comparison": "unavailable",
        "pilot": None,
        "errors": [],
    }
    try:
        if expected_sha256 is not None:
            _check(
                isinstance(expected_sha256, str)
                and re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256) is not None,
                "invalid_trusted_digest",
            )
            expected_sha256 = expected_sha256.lower()
        files, manifest_digest = _read_bundle(path, expected_sha256)
        result["sha256sums_sha256"] = manifest_digest
        if expected_sha256 is not None:
            result["trust"] = "external_digest_match"
        result.update(_verify(files))
        result["pilot"] = _pilot_result(result)
        for requested, met, code in (
            (require_improvement, result["improved"], "no_improvement"),
            (require_pilot, result["pilot"]["ready"], "pilot_requirements_unmet"),
        ):
            if requested and not met:
                result["errors"].append({"code": code, "message": _MESSAGES[code]})
        result["passed"] = not result["errors"]
    except VerificationError as error:
        result["errors"].append({"code": error.code, "message": _MESSAGES[error.code]})
    except (KeyError, TypeError, ValueError, IndexError, OverflowError, RecursionError):
        code = "invalid_json"
        result["errors"].append({"code": code, "message": _MESSAGES[code]})
    return result


def _result_markdown(result):
    lines = ["# Delivery verification", ""]
    lines.append(f"**{'PASS' if result['passed'] else 'FAIL'}** · {result['decision']}")
    if result["valid"]:
        lines.extend(
            [
                "",
                f"Cost proxy `{result['cost_unit']}`.",
                f"Paired evidence **{result['comparison']}**.",
                "",
            ]
        )
        for group in result["groups"]:
            cost = group["effective_cost"]
            assessment = (
                "effective cost unavailable"
                if cost is None
                else f"effective cost {cost}"
            )
            savings = (
                ""
                if group["saving_pct"] is None
                else f" · proxy savings {group['saving_pct']:.4f}%"
            )
            samples = (
                ""
                if group["sample_count"] is None
                else f" · {group['sample_count']} {group['sample_unit'].replace('_', ' ')}"
            )
            lines.append(
                f"- `{group['id']}` · {group['decision']} · retained `{group['retained']}`"
                f" · {group['acceptance']} · original cost {group['baseline_cost']}"
                f" · {assessment}{savings}{samples}"
            )
    queue = result["calibration_queue"]
    if queue is not None:
        lines.extend(["", "## Cost calibration queue", ""])
        if queue["status"] == "not_configured":
            lines.append("Cost uncertainty limit not configured.")
        elif not queue["candidates"]:
            lines.append(
                "No verified candidate exceeded the configured cost uncertainty limit."
            )
        else:
            for item in queue["candidates"]:
                structure = (
                    f" · structure `{item['structure_hash']}`"
                    if item["structure_hash"] is not None
                    else ""
                )
                lines.append(
                    f"- `{item['group']}` / `{item['candidate']}` · `{item['method']}`"
                    f" · relative {item['relative']} · limit {item['limit']}"
                    f" · graph `{item['graph_hash']}`{structure}"
                )
    if result["errors"]:
        lines.append("")
        for item in result["errors"]:
            lines.append(f"- `{item['code']}` · {item['message']}")
    if result["pilot"] is not None and (
        result.get("version") == 2
        or any(item["code"] == "pilot_requirements_unmet" for item in result["errors"])
    ):
        pilot = result["pilot"]
        lines.extend(
            ["", f"Engineering pilot gate **{'met' if pilot['ready'] else 'unmet'}**."]
        )
        for label, values in (
            ("Missing conditions", pilot["missing_conditions"]),
            ("Missing readiness checks", pilot["missing_checks"]),
            ("Groups without passing acceptance", pilot["failed_acceptance_groups"]),
            (
                "Groups without a sample-set identity",
                pilot["missing_sample_identity_groups"],
            ),
            (
                "Groups with conflicting sample-set identities",
                pilot["conflicting_sample_identity_groups"],
            ),
        ):
            if values:
                lines.append(
                    label + " " + ", ".join(f"`{item}`" for item in values) + "."
                )
        for pair in pilot["unpaired_repeats"]:
            lines.append(
                f"- Repeat {pair['repeat']} · `direct-{pair['repeat']:02}`, "
                f"`system-{pair['repeat']:02}` · `{pair['reason_code']}`"
            )
    if result["sha256sums_sha256"]:
        lines.extend(["", f"SHA256SUMS digest `{result['sha256sums_sha256']}`."])
    lines.extend(["", f"Trust basis `{result['trust']}`."])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m ispopt.workflow verify")
    parser.add_argument("delivery")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    parser.add_argument("--require-improvement", action="store_true")
    parser.add_argument("--require-pilot", action="store_true")
    parser.add_argument("--expected-sha256", metavar="DIGEST")
    args = parser.parse_args(argv)
    result = verify_delivery(
        args.delivery,
        expected_sha256=args.expected_sha256,
        require_improvement=args.require_improvement,
        require_pilot=args.require_pilot,
    )
    if args.format == "json":
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    else:
        print(_result_markdown(result))
    if result["passed"]:
        return 0
    if result["valid"]:
        return 3
    return 1
