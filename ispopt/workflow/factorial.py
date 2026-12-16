"""Compare computation and explicit storage using completed development rows."""

import re

from ispopt.explore.engine import MAX_PARENT_CONTEXT, fingerprint
from ispopt.explore.planner import _cost, _passes

from .parameter_flow import _topology


_ID = re.compile(r"c[0-9]{3,6}\Z")
_STORAGE = {"line", "frame", "inline"}
_COST_PAIRS = {
    "compute_at_0": ("A0", "B0"),
    "compute_at_1": ("A1", "B1"),
    "schedule_at_A": ("A0", "A1"),
    "schedule_at_B": ("B0", "B1"),
}


def _changes(before, after):
    """Locate the two factors while holding the whole remaining graph fixed."""
    active, _ = _topology(before)
    if not active or before.get("output") not in active:
        return None
    if fingerprint({k: v for k, v in before.items() if k != "nodes"}) != fingerprint(
        {k: v for k, v in after.items() if k != "nodes"}
    ):
        return None
    old, new = before["nodes"], after.get("nodes")
    if not isinstance(new, list) or len(old) != len(new):
        return None
    computed = False
    scheduled = []
    for index, (first, second) in enumerate(zip(old, new)):
        if not isinstance(second, dict):
            return None
        allowed = {"body", "t", "storage"} if first["id"] in active else set()
        if fingerprint(
            {k: v for k, v in first.items() if k not in allowed}
        ) != fingerprint({k: v for k, v in second.items() if k not in allowed}):
            return None
        if not allowed:
            continue
        compute_fields = ("body", "t")
        if fingerprint(
            {k: first[k] for k in compute_fields if k in first}
        ) != fingerprint({k: second[k] for k in compute_fields if k in second}):
            if any(
                type(node.get("body")) is not str
                and "body" in node
                or type(node.get("t")) is not int
                and "t" in node
                for node in (first, second)
            ):
                return None
            computed = True
        if ("storage" in first, first.get("storage")) == (
            "storage" in second,
            second.get("storage"),
        ):
            continue
        if any(
            type(node.get("storage")) is not str or node["storage"] not in _STORAGE
            for node in (first, second)
        ):
            return None
        scheduled.append(index)
    return scheduled if computed and scheduled else None


def _cross(computation, schedule, indexes):
    nodes = list(computation["nodes"])
    for index in indexes:
        nodes[index] = {**nodes[index], "storage": schedule["nodes"][index]["storage"]}
    return fingerprint({**computation, "nodes": nodes})


def _eligible(row):
    return row.get("status") == (
        "baseline" if row["id"] == "original" else "scored"
    ) and (isinstance(row.get("evaluation"), dict) and _passes(row) and _cost(row) >= 0)


def _cell(row, visible, retrospective):
    if row is None:
        return None
    if not visible:
        return {"id": row["id"], "status": "outside_context", "cost": None}
    if _eligible(row):
        return {"id": row["id"], "status": "passing", "cost": _cost(row)}
    cost = None
    if (
        retrospective
        and row.get("status") == "scored"
        and isinstance(row.get("evaluation"), dict)
    ):
        cost = _cost(row)
    return {"id": row["id"], "status": "ineligible", "cost": cost}


def _study(first, second, graphs, seen, retrospective):
    a0, b1 = graphs[first["id"]], graphs[second["id"]]
    indexes = _changes(a0, b1)
    if indexes is None:
        return None
    rows = {
        "A0": first,
        "A1": seen.get(_cross(a0, b1, indexes)),
        "B0": seen.get(_cross(b1, a0, indexes)),
        "B1": second,
    }
    cells = {
        key: _cell(row, row is not None and row["id"] in graphs, retrospective)
        for key, row in rows.items()
    }
    costs = {
        key: cell["cost"]
        for key, cell in cells.items()
        if cell is not None and cell["status"] == "passing"
    }
    contrasts = {
        key: costs[after] - costs[before]
        for key, (before, after) in _COST_PAIRS.items()
        if costs.get(after) is not None and costs.get(before) is not None
    }
    if len(contrasts) == len(_COST_PAIRS):
        contrasts["interaction"] = contrasts["compute_at_1"] - contrasts["compute_at_0"]
    result = {
        "kind": "schedule_factorial",
        "status": "complete"
        if "interaction" in contrasts
        else "partial"
        if contrasts
        else "confounded",
        "cells": cells,
        "contrasts": contrasts,
        "missing_contrasts": [
            key for key in (*_COST_PAIRS, "interaction") if key not in contrasts
        ],
    }
    for key, parent, schedule in (("B0", second, first), ("A1", first, second)):
        if not retrospective and rows[key] is None:
            result["next_control"] = {
                "cell": key,
                "parent_id": parent["id"],
                "schedule_from_id": schedule["id"],
            }
            break
    return result


def schedule_study(context):
    """Return one storage/computation contrast from the group's bounded prefix."""
    return _select_study(context, context["parents"][:MAX_PARENT_CONTEXT])


def retrospective_schedule_study(baseline, attempts):
    """Return the strongest observed comparison without proposing future work."""
    return _select_study(
        {
            "baseline": baseline,
            "history": attempts,
            "round": max((row["round"] for row in attempts), default=0) + 1,
        },
        attempts,
        retrospective=True,
    )


def _select_study(context, visible, *, retrospective=False):
    number = context["round"]
    baseline = context["baseline"]
    if baseline.get("id") != "original":
        return None
    rows = {"original": baseline}
    ambiguous = set()
    for row in context["history"]:
        ident, turn = row.get("id"), row.get("round")
        if not isinstance(ident, str) or not _ID.fullmatch(ident):
            continue
        if type(turn) is not int or not 0 < turn < number:
            continue
        if ident in rows:
            ambiguous.add(ident)
        rows[ident] = row
    for ident in ambiguous:
        del rows[ident]

    graphs = {}
    for parent in (baseline, *visible):
        ident = parent.get("id")
        if ident not in rows or (ident == "original" and parent is not baseline):
            continue
        graph = parent.get("graph")
        if isinstance(graph, dict) and fingerprint(graph) == rows[ident].get("hash"):
            graphs[ident] = graph

    seen = {}
    for row in rows.values():
        digest = row.get("hash")
        if not isinstance(digest, str) or (retrospective and row["id"] not in graphs):
            continue
        prior = seen.get(digest)
        rank = (row["id"] in graphs and _eligible(row), row["id"] in graphs)
        if prior is None or rank > (
            prior["id"] in graphs and _eligible(prior),
            prior["id"] in graphs,
        ):
            seen[digest] = row

    best = None
    for ident in graphs.keys() - {"original"}:
        child = rows[ident]
        parent_id = child.get("parent")
        if parent_id not in graphs:
            continue
        parent = rows[parent_id]
        if parent_id != "original" and parent["round"] >= child["round"]:
            continue
        if _eligible(parent) and _eligible(child) and _cost(child) < _cost(parent):
            if result := _study(parent, child, graphs, seen, retrospective):
                key = (len(result["contrasts"]), _cost(parent) - _cost(child), ident)
                if best is None or key > best[0]:
                    best = key, result
    return best[1] if best is not None else None
