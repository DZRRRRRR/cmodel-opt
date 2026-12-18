"""Validate the public evidence from one round of source investigation."""

from .study_evidence import (
    _DOMAIN_LIMIT,
    _USAGE_FIELDS,
    _count,
    _decimal,
    _digest,
    _time,
)
from .theory_check import _MAX_ERROR, _POINT_LIMIT


_REPORT_FIELDS = ("round", "steps", "selected", "stop")
_MEASUREMENT_FIELDS = (
    "id",
    "source",
    "checked",
    "domainSize",
    "buckets",
    "ambiguousBuckets",
    "minimumWorstError",
    "maxError",
    "tolerance",
    "repairBits",
    "decoderViolation",
)
_STEP_FIELDS = (
    "index",
    "status",
    *_MEASUREMENT_FIELDS,
    "startedAt",
    "endedAt",
    "requestHash",
    "responseHash",
    "durationMs",
    "usage",
)
_IDS = tuple(f"d{index}" for index in range(1, 9))
_SOURCES = (
    "source_exhaustive",
    "source_sampled",
    "reference_mismatch",
    "declared_subproblem",
)
_MEASURED = (
    "information_loss",
    "decoder_violation",
    "reference_mismatch",
    "arithmetic_mismatch",
    "supported",
)
_FAILURES = ("invalid_response", "transport_error", "interrupted")
_PREPARATION = ("understood", "modeled", "challenged", "invented")
_TERMINAL = {
    "concluded": "concluded",
    "duplicate": "stalled",
    **dict.fromkeys(_FAILURES, "fallback"),
}


def _require(condition):
    if not condition:
        raise ValueError("inconsistent investigation evidence")


def _keys(value, fields):
    _require(
        type(value) is dict
        and len(value) == len(fields)
        and all(type(key) is str and key in fields for key in value)
    )


def _validate_measurements(step):
    _require(step["id"] in _IDS and step["source"] in _SOURCES)
    size = _decimal(step["domainSize"], _DOMAIN_LIMIT)
    checked, buckets, ambiguous = (
        step[key] for key in ("checked", "buckets", "ambiguousBuckets")
    )
    minimum_error = _decimal(step["minimumWorstError"], (_MAX_ERROR + 1) // 2)
    max_error = _decimal(step["maxError"], _MAX_ERROR)
    tolerance = _decimal(step["tolerance"], _MAX_ERROR)
    repair_bits, decoder_violation = step["repairBits"], step["decoderViolation"]
    _require(
        size > 0
        and _count(checked)
        and checked == min(size, _POINT_LIMIT)
        and _count(buckets)
        and 1 <= buckets <= checked
        and _count(ambiguous)
        and ambiguous <= min(buckets, checked - buckets)
        and bool(ambiguous) == bool(minimum_error)
        and (
            repair_bits is None
            or (ambiguous and _count(repair_bits) and 1 <= repair_bits <= 16)
        )
        and type(decoder_violation) is bool
        and (not decoder_violation or buckets < checked)
        and (decoder_violation or minimum_error <= max_error)
    )
    if step["source"] == "reference_mismatch":
        expected = "reference_mismatch"
    elif minimum_error > tolerance:
        expected = "information_loss"
    elif decoder_violation:
        expected = "decoder_violation"
    elif max_error > tolerance:
        expected = "arithmetic_mismatch"
    else:
        expected = "supported"
    _require(step["status"] == expected)


def _validate_step(step, index, previous_end):
    _keys(step, _STEP_FIELDS)
    status = step["status"]
    _require(_count(step["index"]) and step["index"] == index and type(status) is str)
    if status in _MEASURED:
        _validate_measurements(step)
    else:
        _require(
            (status in _TERMINAL or status in _PREPARATION)
            and all(step[key] is None for key in _MEASUREMENT_FIELDS)
        )
    start = _time(step["startedAt"])
    _require(previous_end is None or previous_end <= start)
    _require(_digest(step["requestHash"]))
    _require(
        step["responseHash"] is None
        if status in _FAILURES
        else _digest(step["responseHash"])
    )
    usage = step["usage"]
    _require(type(usage) is dict and len(usage) <= len(_USAGE_FIELDS))
    _require(
        all(
            type(key) is str and key in _USAGE_FIELDS and _count(value)
            for key, value in usage.items()
        )
    )
    if status == "interrupted":
        _require(step["endedAt"] is None and step["durationMs"] is None and not usage)
        return None
    end = _time(step["endedAt"])
    _require(start <= end and _count(step["durationMs"]))
    return end


def validate_round(report, *, limit, complete=False):
    """Reject inconsistent public steps, selections, or stopping conditions."""
    _keys(report, _REPORT_FIELDS)
    steps, selected = report["steps"], report["selected"]
    _require(
        _count(limit)
        and 1 <= limit <= 12
        and _count(report["round"])
        and 1 <= report["round"] <= 20
        and type(steps) is list
        and 1 <= len(steps) <= len(_PREPARATION) + limit
        and type(selected) is list
        and len(selected) <= 2
        and all(item in _IDS for item in selected)
        and len(set(selected)) == len(selected)
    )
    previous_end = None
    outcomes = {}
    stop = "step_limit" if len(steps) == len(_PREPARATION) + limit else "in_progress"
    for index, step in enumerate(steps, start=1):
        previous_end = _validate_step(step, index, previous_end)
        status = step["status"]
        if index <= len(_PREPARATION):
            _require(status == _PREPARATION[index - 1] or status in _FAILURES)
        else:
            _require(status not in _PREPARATION)
        if status == "concluded":
            _require(len(outcomes) >= 2)
        if status in _TERMINAL:
            _require(index == len(steps))
            stop = _TERMINAL[status]
        elif status in _MEASURED:
            outcomes[step["id"]] = status
    _require(report["stop"] == stop and (not complete or stop != "in_progress"))
    if stop in ("fallback", "in_progress") or len(outcomes) < 2:
        _require(not selected)
    else:
        _require(all(outcomes.get(item) == "supported" for item in selected))
