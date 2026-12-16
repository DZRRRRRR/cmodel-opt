"""Derive a public hypothesis graph from one completed development history."""

from collections import Counter
import re

from .hypothesis import DELTAS, _number, design_evidence, validate_design_evidence


_SUFFIX = r"(?:00[1-9]|0[1-9][0-9]|[1-9][0-9]{2,5})"
_ATTEMPT_ID = re.compile(rf"c{_SUFFIX}")
_HYPOTHESIS_ID = re.compile(rf"h{_SUFFIX}")
_CARDINALITY = {"new": (0, 0), "refine": (1, 1), "combine": (2, 3), "retry": (1, 1)}
_TEXT = ("principle", "assumption", "counterexample")
_MAX_TEXT = 480
_FIELDS = {"relation", "sources", *_TEXT}
_GRAPH_RESULTS = ("scored", "error", "duplicate")
_COMPLETED = (*_GRAPH_RESULTS, "invalid")
_FAILURES = ("invalid", "error")
_NUMERIC_FALSIFIERS = (*DELTAS, "mae", "p99", "max")
_MISSING = object()


def inquiry_schema():
    """Return a fresh provider-facing schema for optional inquiry metadata."""
    return {
        "type": "object",
        "required": ["relation", "sources", *_TEXT],
        "additionalProperties": False,
        "properties": {
            "relation": {"enum": list(_CARDINALITY)},
            "sources": {
                "type": "array",
                "uniqueItems": True,
                "items": {"type": "string", "pattern": rf"^h{_SUFFIX}(?![\s\S])"},
                "description": "Use hypothesis IDs from earlier completed rounds.",
            },
            **{
                key: {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": _MAX_TEXT,
                    "pattern": r"\S",
                }
                for key in _TEXT
            },
        },
        "allOf": [
            {
                "if": {"properties": {"relation": {"const": relation}}},
                "then": {
                    "properties": {"sources": {"minItems": low, "maxItems": high}}
                },
            }
            for relation, (low, high) in _CARDINALITY.items()
        ],
    }


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def parse_inquiry(value):
    """Return a detached declaration if its fields have valid types and bounds."""
    if not isinstance(value, dict) or value.keys() != _FIELDS:
        return None
    relation, sources = value["relation"], value["sources"]
    if not isinstance(relation, str) or relation not in _CARDINALITY:
        return None
    low, high = _CARDINALITY[relation]
    if (
        not isinstance(sources, list)
        or not low <= len(sources) <= high
        or not all(_matches(_HYPOTHESIS_ID, source) for source in sources)
        or len(set(sources)) != len(sources)
        or any(
            not isinstance(value[key], str)
            or not 1 <= len(value[key]) <= _MAX_TEXT
            or not value[key].strip()
            for key in _TEXT
        )
    ):
        return None
    return {
        "relation": relation,
        "sources": list(sources),
        **{k: value[k] for k in _TEXT},
    }


def _declaration(row):
    if "proposal" not in row:
        return row.get("inquiry", _MISSING)
    proposal = row["proposal"]
    return proposal.get("inquiry", _MISSING) if isinstance(proposal, dict) else _MISSING


def inquiry_parent(row):
    """Return the proposed code parent when an explicit inquiry failed to materialize."""
    if row.get("status") != "invalid" or row.get("parent") is not None:
        return None
    if parse_inquiry(_declaration(row)) is None:
        return None
    if "proposal" in row:
        parent = row["proposal"].get("parent")
    else:
        parent = row.get("inquiry_parent")
    return parent if parent == "original" or _matches(_ATTEMPT_ID, parent) else None


def _completed_rows(rows, baseline):
    ordered = sorted(
        (
            row
            for row in rows
            if isinstance(row, dict)
            and _matches(_ATTEMPT_ID, row.get("id"))
            and type(row.get("round")) is int
            and row["round"] > 0
            and row.get("status") in _COMPLETED
        ),
        key=lambda row: (row["round"], int(row["id"][1:])),
    )
    if not ordered:
        return []
    group = baseline.get("group", ordered[0].get("group"))
    ordered = [row for row in ordered if row.get("group") == group]
    counts = Counter(row["id"] for row in ordered)
    return [row for row in ordered if counts[row["id"]] == 1]


def _available_parent(parent, row, earlier):
    if not isinstance(parent, str):
        return None
    known = earlier.get(parent)
    if parent == "original":
        return known
    if (
        known is None
        or known["round"] >= row["round"]
        or known["status"] not in _GRAPH_RESULTS
    ):
        return None
    if isinstance(known.get("graph"), dict) or (
        "proposal" not in known
        and "graph" not in known
        and known.get("has_graph") is True
    ):
        return known
    return None


def _refuted_prediction(row, parent):
    evidence = row.get("designEvidence")
    if parent is None or not isinstance(evidence, dict):
        return False
    try:
        validate_design_evidence(evidence, row, parent)
        if "proposal" in row and design_evidence(row, parent) != evidence:
            return False
    except (
        AttributeError,
        KeyError,
        OverflowError,
        RecursionError,
        TypeError,
        ValueError,
    ):
        return False
    return (
        evidence["falsifier"]["metric"] in _NUMERIC_FALSIFIERS
        and evidence["falsifier_result"]["status"] == "falsified"
    )


def _status(row, parent):
    if row["status"] in _FAILURES:
        return "implementation_failed"
    if row["status"] == "duplicate":
        return "duplicate"
    reading = row.get("evaluation")
    if (
        not isinstance(reading, dict)
        or type(reading.get("passes")) is not bool
        or not _number(reading.get("cost"))
        or reading["cost"] <= 0
    ):
        return "unmeasured"
    if not reading["passes"]:
        return "quality_failed"
    if _refuted_prediction(row, parent):
        return "prediction_failed"
    return "sample_exact" if reading.get("exact") is True else "passing"


def inquiry_graph(rows, *, baseline=None):
    """Build a detached graph using only earlier hypotheses and recorded results."""
    baseline = {"id": "original"} if baseline is None else baseline
    baseline = baseline if isinstance(baseline, dict) else {}
    earlier = {"original": baseline} if baseline.get("id") == "original" else {}
    nodes, edges = {}, []
    for row in _completed_rows(rows, baseline):
        attempt = row["id"]
        identifier = f"h{attempt[1:]}"
        raw = _declaration(row)
        inquiry = parse_inquiry(raw)
        relation, sources = "unlinked", []
        parent = _available_parent(row.get("parent"), row, earlier)
        repair_parent = parent
        if repair_parent is None:
            repair_parent = _available_parent(inquiry_parent(row), row, earlier)
        outcome = _status(row, parent)
        if inquiry is not None and all(
            source in nodes
            and earlier[nodes[source]["attempts"][0]]["round"] < row["round"]
            for source in inquiry["sources"]
        ):
            proposed, references = inquiry["relation"], inquiry["sources"]
            if proposed == "retry":
                previous = nodes[references[0]]
                if previous["retryable"] and repair_parent is not None:
                    previous["attempts"].append(attempt)
                    previous.update(latest=attempt, status=outcome, retryable=False)
                    earlier[attempt] = row
                    continue
            elif all(nodes[source]["relation"] != "unlinked" for source in references):
                relation, sources = proposed, references
        hypothesis = row.get("hypothesis")
        legacy_intent = (
            raw is _MISSING and isinstance(hypothesis, str) and bool(hypothesis.strip())
        )
        nodes[identifier] = {
            "id": identifier,
            "relation": relation,
            "sources": sources,
            "attempts": [attempt],
            "status": outcome,
            "latest": attempt,
            "retryable": (
                row["status"] in _FAILURES
                and repair_parent is not None
                and (relation != "unlinked" or legacy_intent)
            ),
        }
        edges.extend(
            {"source": source, "target": identifier, "relation": relation}
            for source in sources
        )
        earlier[attempt] = row
    return {"version": 1, "nodes": list(nodes.values()), "edges": edges}
