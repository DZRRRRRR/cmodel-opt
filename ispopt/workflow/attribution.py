"""Check a precommitted implementation against the measured development lineage."""

from copy import deepcopy

from ispopt.explore.engine import fingerprint

from .hypothesis import FAMILIES
from .lab_experiment import _cases
from .lead_evidence import require
from .model_context import _number
from .review import RESOURCE

_FIELDS = ("body", "inputs", "bits", "storage", "level", "signed")
_CHANGES = (*_FIELDS, "added", "removed", "output")


def contract_schema():
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["family", "expect"],
        "properties": {
            "family": {"enum": list(FAMILIES)},
            "prototype": {"type": "string", "pattern": "^r[0-9]+a[0-9]+$"},
            "expect": {
                "type": "array",
                "minItems": 1,
                "maxItems": 8,
                "uniqueItems": True,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["node", "change"],
                    "properties": {
                        "node": {"type": "string", "minLength": 1, "maxLength": 128},
                        "change": {"enum": list(_CHANGES)},
                    },
                },
            },
        },
    }


def _nodes(graph):
    if type(graph) is not dict or type(graph.get("nodes")) is not list:
        return {}
    items = graph["nodes"]
    nodes = {n["id"]: n for n in items if type(n) is dict and type(n.get("id")) is str}
    return nodes if len(nodes) == len(items) else {}


def validate(contract, parents, records, graphs):
    require(
        type(contract) is dict
        and {"family", "expect"} <= contract.keys() <= {"family", "expect", "prototype"}
    )
    require(contract["family"] in FAMILIES)
    known = set().union(*(_nodes(g).keys() for g in graphs))
    expected = contract["expect"]
    require(type(expected) is list and 1 <= len(expected) <= 8)
    seen = {}
    for item in expected:
        require(type(item) is dict and item.keys() == {"node", "change"})
        node, change = item["node"], item["change"]
        require(
            type(node) is str
            and 1 <= len(node) <= 128
            and node.strip()
            and change in _CHANGES
        )
        require(node in known or change in ("added", "output"))
        changes = seen.setdefault(node, set())
        require(change not in changes)
        changes.add(change)
        require("removed" not in changes or len(changes) == 1)
        require("added" not in changes or changes <= {"added", "output"})
    require(sum("output" in changes for changes in seen.values()) <= 1)
    if "prototype" in contract:
        identifier = contract["prototype"]
        require(identifier in parents)
        record = next(r for r in records if r["id"] == identifier)
        p = record["proposal"]
        require(
            p["action"] in ("program", "science", "transfer")
            and record["evidence"]["status"] == "supported"
        )
        require(p["target"]["kind"] == "node" and p["target"]["node"] in seen)


def _observed(item, parent, graph):
    before, after = _nodes(parent), _nodes(graph)
    if not before or not after:
        return None
    name, field = item["node"], item["change"]
    if field == "added":
        return name not in before and name in after
    if field == "removed":
        return name in before and name not in after
    if field == "output":
        return (
            graph.get("output") == name
            and name in after
            and parent.get("output") != name
        )
    return (
        name in before
        and name in after
        and (
            (field in before[name]) != (field in after[name])
            or before[name].get(field) != after[name].get(field)
        )
    )


def _prototype(contract, graph, original, records):
    if "prototype" not in contract:
        return "not_requested"
    record = next(r for r in records if r["id"] == contract["prototype"])
    target = record["proposal"]["target"]
    name = target["node"]
    old, new = _nodes(original).get(name), _nodes(graph).get(name)
    if (
        not old
        or not new
        or any(old.get(k) != new.get(k) for k in ("inputs", "level", "signed", "bits"))
    ):
        return "unavailable"
    try:
        _, _, _, outputs = _cases(graph, {}, target)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return "unavailable"
    return (
        "matched"
        if fingerprint(outputs) == record["evidence"]["outputDigest"]
        else "different"
    )


def _outside(graph, expected):
    """Require exact identity outside the declared edit set, including graph metadata."""
    result = deepcopy(graph)
    nodes = _nodes(result)
    for item in expected:
        key, field = item["node"], item["change"]
        if field == "output":
            result.pop("output", None)
        elif field in ("added", "removed"):
            if key in nodes:
                result["nodes"].remove(nodes[key])
        elif key in nodes:
            nodes[key].pop(field, None)
    return result


def _retains_parent_field(item, parent, alternative):
    name, field = item["node"], item["change"]
    if field == "output":
        return ("output" in parent) == ("output" in alternative) and parent.get(
            "output"
        ) == alternative.get("output")
    before, after = _nodes(parent), _nodes(alternative)
    if field == "added":
        return name not in before and name not in after
    if field == "removed":
        return name in before and name in after and before[name] == after[name]
    return (
        name in before
        and name in after
        and (field in before[name]) == (field in after[name])
        and before[name].get(field) == after[name].get(field)
    )


def _quality_comparable(candidate, control):
    if candidate.get("passes") is not True or control.get("passes") is not True:
        return False
    if candidate.get("exact") is True and control.get("exact") is True:
        return True
    if candidate.get("exact") is not False or control.get("exact") is not False:
        return False
    error = candidate.get("error") or {}
    return _number(error.get("max")) and error == control.get("error")


def _control(row, parent, siblings, expected):
    graph = row.get("graph")
    if row.get("status") != "scored" or not _nodes(graph) or not _nodes(parent):
        return None, False
    outside = _outside(graph, expected)
    candidate = row["evaluation"]
    cost = candidate.get("cost")
    if not _number(cost):
        return None, False
    matches = []
    for other in siblings:
        alternative = other.get("graph")
        if (
            other["id"] == row["id"]
            or other.get("round") != row["round"]
            or other.get("parent") != row.get("parent")
            or other.get("status") != "scored"
            or not _nodes(alternative)
            or not all(_retains_parent_field(c, parent, alternative) for c in expected)
            or _outside(alternative, expected) != outside
        ):
            continue
        matches.append(other)
    if not matches:
        return None, False
    # Choose by preassigned identity. Disagreement anywhere in the eligible
    # control set prevents a quality-matched gain claim.
    chosen = min(matches, key=lambda match: match["id"])
    evidence = chosen["evaluation"]
    if not _number(evidence.get("cost")):
        return None, False
    return dict(
        candidate=chosen["id"],
        total_delta=cost - evidence["cost"],
        passes=evidence.get("passes"),
        exact=evidence.get("exact"),
    ), any(not _quality_comparable(candidate, match["evaluation"]) for match in matches)


def _costs(row):
    e = row.get("evaluation") or {}
    return {
        "total": e.get("cost"),
        **{
            k: e.get("diagnostics", {}).get("resource_components", {}).get(k)
            for k in RESOURCE
        },
    }


def assess(row, parent, original, records, contract, forecast, siblings):
    graph, base = row.get("graph"), parent.get("graph")
    checks = [
        {**item, "observed": _observed(item, base, graph)}
        for item in contract["expect"]
    ]
    prototype = _prototype(contract, graph, original, records)
    verdict = "consistent"
    if prototype == "different" or any(c["observed"] is False for c in checks):
        verdict = "mismatch"
    elif prototype == "unavailable" or any(c["observed"] is None for c in checks):
        verdict = "unknown"
    before, after = _costs(parent), _costs(row)
    deltas = {
        k: after[k] - v if _number(v) and _number(after[k]) else None
        for k, v in before.items()
    }
    control, quality_confounded = (
        _control(row, base, siblings, contract["expect"])
        if verdict == "consistent"
        else (None, False)
    )
    e = row.get("evaluation") or {}
    if row.get("status") != "scored":
        diagnosis = {
            "duplicate": "duplicate",
            "invalid": "invalid",
            "error": "evaluation_failed",
        }.get(row.get("status"), "unmeasured")
        route = "repair_candidate"
    elif verdict != "consistent":
        diagnosis, route = "implementation_" + verdict, "check_implementation"
    elif e.get("passes") is not True:
        diagnosis, route = "quality_failed", "seek_counterexample"
    elif deltas["total"] is None:
        diagnosis, route = "unmeasured", "check_measurement"
    elif (
        deltas["total"] >= 0
        and any(v is not None and v < 0 for v in deltas.values())
        and any(v is not None and v > 0 for v in deltas.values())
    ):
        diagnosis, route = "cost_transfer", "trace_resource_tradeoff"
    elif forecast == "missed":
        diagnosis, route = "forecast_missed", "revise_cost_model"
    elif deltas["total"] >= 0:
        diagnosis, route = "no_net_gain", "rethink_structure"
    elif control is None:
        diagnosis, route = "gain_unisolated", "request_matched_control"
    elif quality_confounded:
        diagnosis, route = "quality_confounded", "request_quality_matched_control"
    elif control["total_delta"] >= 0:
        diagnosis, route = "control_not_beaten", "rethink_structure"
    else:
        diagnosis, route = "paired_gain", "challenge_generalization"
    return dict(
        family=contract["family"],
        verdict=verdict,
        prototype=prototype,
        checks=checks,
        control=control,
        deltas=deltas,
        diagnosis=diagnosis,
        next=route,
        scope="development_edits_and_local_outputs_only",
        passes=e.get("passes"),
        exact=e.get("exact"),
    )
