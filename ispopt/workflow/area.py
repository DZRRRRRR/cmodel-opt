"""Optional area evidence contract, independent of workflow scoring."""

import json
import re
from hashlib import sha256
from math import isfinite

VERSION = 1
UNITS = {
    "resource_proxy": frozenset({"score"}),
    "physical_area": frozenset({"um2", "mm2"}),
}
STATUSES = frozenset({"not_configured", "timeout", "invalid", "failed", "success"})
_SHA256 = re.compile(r"[a-f0-9]{64}")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _hash(value):
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _number(value):
    return (
        type(value) in (int, float)
        and 0 <= value
        and (
            (type(value) is int and value <= 2**53 - 1)
            or (type(value) is float and isfinite(value))
        )
    )


def _version(record):
    _require(
        isinstance(record, dict)
        and type(record.get("version")) is int
        and record["version"] == VERSION,
        "unsupported area contract version",
    )


def validate_request(request):
    """Validate identity and comparability fields. Return the supplied mapping."""
    _version(request)
    _require(
        set(request)
        == {
            "version",
            "run",
            "group",
            "candidate_hash",
            "baseline_hash",
            "input_hash",
            "constraints_hash",
            "config_hash",
            "input_ref",
            "quantity",
            "unit",
            "scope",
        },
        "invalid area request fields",
    )
    for field in (
        "candidate_hash",
        "baseline_hash",
        "input_hash",
        "constraints_hash",
        "config_hash",
    ):
        _require(_hash(request[field]), f"invalid SHA-256 for {field}")
    for field in ("run", "group", "input_ref", "scope"):
        _require(_text(request[field]), f"missing area request {field}")
    quantity, unit = request["quantity"], request["unit"]
    _require(
        _text(quantity)
        and quantity in UNITS
        and _text(unit)
        and unit in UNITS[quantity],
        "area quantity and unit are incompatible",
    )
    return request


def make_request(**fields):
    return validate_request({"version": VERSION, **fields})


def request_id(request):
    payload = json.dumps(
        validate_request(request),
        sort_keys=True,
        ensure_ascii=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return sha256(payload.encode("ascii")).hexdigest()


def validate_response(request, response):
    """Check that a result belongs to this exact request, including failed results."""
    identity = request_id(request)
    _version(response)
    _require(
        set(response)
        == {
            "version",
            "request_id",
            "candidate_hash",
            "baseline_hash",
            "config_hash",
            "tool",
            "status",
            "quantity",
            "unit",
            "scope",
            "value",
            "uncertainty",
            "uncertainty_reason",
            "report",
            "diagnostic",
        },
        "invalid area response fields",
    )
    _require(
        response["request_id"] == identity, "area response request identity mismatch"
    )
    for field in (
        "candidate_hash",
        "baseline_hash",
        "config_hash",
        "quantity",
        "unit",
        "scope",
    ):
        _require(response[field] == request[field], f"area response {field} mismatch")

    status = response["status"]
    _require(_text(status) and status in STATUSES, "invalid area response status")
    tool = response["tool"]
    if status != "not_configured" or tool is not None:
        _require(
            isinstance(tool, dict)
            and set(tool) == {"name", "version"}
            and all(_text(tool[key]) for key in ("name", "version")),
            "invalid area tool identity",
        )
    report = response["report"]
    if report is not None:
        _require(
            isinstance(report, dict)
            and set(report) == {"ref", "sha256"}
            and _text(report["ref"])
            and _hash(report["sha256"]),
            "invalid area report reference",
        )
    diagnostic = response["diagnostic"]
    _require(diagnostic is None or _text(diagnostic), "invalid area diagnostic")
    value, uncertainty, reason = (
        response[key] for key in ("value", "uncertainty", "uncertainty_reason")
    )
    if status == "success":
        _require(
            _number(value),
            "successful area response requires a finite nonnegative value",
        )
        _require(
            report is not None, "successful area response requires a report reference"
        )
        _require(
            (_number(uncertainty) and reason is None)
            or (uncertainty is None and _text(reason)),
            "declare area uncertainty or its missing reason",
        )
    else:
        _require(
            value is None and uncertainty is None and reason is None,
            "unsuccessful area response requires null measurements",
        )
        _require(_text(diagnostic), "unsuccessful area response requires a diagnostic")
    return response


def make_response(
    request,
    *,
    status,
    tool=None,
    value=None,
    uncertainty=None,
    uncertainty_reason=None,
    report=None,
    diagnostic=None,
):
    identity = request_id(request)
    return validate_response(
        request,
        {
            "version": VERSION,
            "request_id": identity,
            **{
                key: request[key]
                for key in (
                    "candidate_hash",
                    "baseline_hash",
                    "config_hash",
                    "quantity",
                    "unit",
                    "scope",
                )
            },
            "tool": tool,
            "status": status,
            "value": value,
            "uncertainty": uncertainty,
            "uncertainty_reason": uncertainty_reason,
            "report": report,
            "diagnostic": diagnostic,
        },
    )


def compare_to_baseline(candidate_request, candidate, baseline_request, baseline):
    """Compare successful values under the same tool and declared conditions."""
    validate_response(candidate_request, candidate)
    validate_response(baseline_request, baseline)
    comparisons = (
        (
            "measurement_unavailable",
            candidate["status"] != "success" or baseline["status"] != "success",
        ),
        (
            "baseline_mismatch",
            not candidate_request["baseline_hash"]
            == baseline_request["candidate_hash"]
            == baseline_request["baseline_hash"],
        ),
        ("tool_mismatch", candidate["tool"] != baseline["tool"]),
        *(
            (f"{field}_mismatch", candidate_request[field] != baseline_request[field])
            for field in (
                "run",
                "group",
                "input_hash",
                "constraints_hash",
                "config_hash",
                "quantity",
                "unit",
                "scope",
            )
        ),
    )
    for reason, blocked in comparisons:
        if blocked:
            return {
                "comparable": False,
                "reason": reason,
                "delta": None,
                "percent": None,
                "unit": None,
            }
    base = baseline["value"]
    delta = candidate["value"] - base
    percent = 100 * (delta / base) if base else None
    return {
        "comparable": True,
        "reason": None,
        "delta": delta,
        "percent": percent if percent is not None and isfinite(percent) else None,
        "unit": candidate["unit"],
    }
