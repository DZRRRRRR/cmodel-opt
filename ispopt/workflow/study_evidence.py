"""Independently validate one group's public prestudy evidence."""

from datetime import datetime
import re

from .theory_check import _MAX_ERROR, _POINT_LIMIT


_REPORT_FIELDS = ("status", "calls", "stages", "routes", "selected")
_STAGE_FIELDS = (
    "phase",
    "status",
    "startedAt",
    "endedAt",
    "durationMs",
    "requestHash",
    "responseHash",
    "usage",
)
_ROUTE_FIELDS = ("id", "verdict", "status", "check")
_CHECK_FIELDS = ("status", "checked", "domain_size", "max_error", "tolerance")
_USAGE_FIELDS = ("requestBytes", "responseBytes", "inputTokens", "outputTokens")
_STAGE_STATUSES = ("completed", "invalid_response", "transport_error", "interrupted")
_CHECK_STATUSES = ("exhaustive_domain", "sampled_domain", "counterexample")
_ROUTE_IDS = ("r1", "r2", "r3", "r4")
_SAFE_INTEGER = 2**53 - 1
_DOMAIN_LIMIT = 2**64
_DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
_DECIMAL = re.compile(r"(?:0|[1-9][0-9]{0,19})", re.ASCII)
_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z", re.ASCII
)


def _require(condition):
    if not condition:
        raise ValueError("inconsistent prestudy evidence")


def _keys(value, fields):
    _require(
        type(value) is dict
        and len(value) == len(fields)
        and all(key in fields for key in value)
    )


def _count(value):
    return type(value) is int and 0 <= value <= _SAFE_INTEGER


def _digest(value):
    return type(value) is str and _DIGEST.fullmatch(value) is not None


def _time(value):
    _require(
        type(value) is str and len(value) == 27 and _TIME.fullmatch(value) is not None
    )
    try:
        return datetime.fromisoformat(value[:-1])
    except ValueError:
        pass
    raise ValueError("inconsistent prestudy timestamp")


def _decimal(value, maximum):
    _require(
        type(value) is str
        and len(value) <= 20
        and _DECIMAL.fullmatch(value) is not None
    )
    number = int(value)
    _require(number <= maximum)
    return number


def _validate_stage(stage, phase, previous_end):
    _keys(stage, _STAGE_FIELDS)
    status = stage["status"]
    _require(stage["phase"] == phase and status in _STAGE_STATUSES)
    start = _time(stage["startedAt"])
    _require(previous_end is None or previous_end <= start)
    _require(_digest(stage["requestHash"]))
    _require(
        _digest(stage["responseHash"])
        if status == "completed"
        else stage["responseHash"] is None
    )
    usage = stage["usage"]
    _require(type(usage) is dict and len(usage) <= len(_USAGE_FIELDS))
    _require(
        all(key in _USAGE_FIELDS and _count(value) for key, value in usage.items())
    )
    if status == "interrupted":
        _require(stage["endedAt"] is None and stage["durationMs"] is None and not usage)
        return None
    end = _time(stage["endedAt"])
    _require(start <= end and _count(stage["durationMs"]))
    return end


def _validate_check(check):
    _keys(check, _CHECK_FIELDS)
    size = _decimal(check["domain_size"], _DOMAIN_LIMIT)
    error = _decimal(check["max_error"], _MAX_ERROR)
    tolerance = _decimal(check["tolerance"], _MAX_ERROR)
    _require(
        size > 0
        and _count(check["checked"])
        and check["checked"] == min(size, _POINT_LIMIT)
    )
    expected = "exhaustive_domain" if size <= _POINT_LIMIT else "sampled_domain"
    if error > tolerance:
        expected = "counterexample"
    _require(check["status"] == expected)


def _validate_route(route):
    _keys(route, _ROUTE_FIELDS)
    _require(route["id"] in _ROUTE_IDS)
    verdict, status, check = route["verdict"], route["status"], route["check"]
    if check is not None:
        _validate_check(check)
    if verdict == "reject":
        _require(status == "rejected")
    elif verdict == "revise":
        _require(status == "needs_revision")
    else:
        _require(verdict == "advance")
        if check is None:
            _require(status in ("shortlisted", "invalid_claim"))
        elif check["status"] == "counterexample":
            _require(status == "contradicted")
        else:
            _require(status == "shortlisted")


def _rank(route):
    check = route["check"]
    if check is None:
        return True, len(_CHECK_STATUSES)
    return check["tolerance"] != "0", _CHECK_STATUSES.index(check["status"])


def validate_report(report, *, complete=False):
    """Reject inconsistent or nonpublic fields in a single-group report."""
    _keys(report, _REPORT_FIELDS)
    stages, routes, selected = report["stages"], report["routes"], report["selected"]
    _require(type(stages) is list and len(stages) <= 2)
    _require(_count(report["calls"]) and report["calls"] == len(stages))
    _require(type(routes) is list and type(selected) is list and len(selected) <= 2)
    if stages:
        behavior_end = _validate_stage(stages[0], "behavior", None)
        if len(stages) == 2:
            _require(stages[0]["status"] == "completed")
            _validate_stage(stages[1], "critique", behavior_end)

    if not stages:
        status = "pending"
    elif stages[-1]["status"] != "completed":
        status = "fallback"
    elif len(stages) == 1:
        status = "in_progress"
    else:
        status = "ready" if selected else "no_selection"
    _require(
        report["status"] == status
        and (not complete or status not in ("pending", "in_progress"))
    )

    if status not in ("ready", "no_selection"):
        _require(not routes and not selected)
        return
    _require(2 <= len(routes) <= len(_ROUTE_IDS))
    for route in routes:
        _validate_route(route)
    _require(len({route["id"] for route in routes}) == len(routes))
    shortlist = (route for route in routes if route["status"] == "shortlisted")
    expected = [route["id"] for route in sorted(shortlist, key=_rank)[:2]]
    _require(selected == expected)
