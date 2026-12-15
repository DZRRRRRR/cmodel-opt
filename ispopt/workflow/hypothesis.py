"""Validate optional design hypotheses and derive development-only evidence."""

from copy import deepcopy
from math import isfinite
from operator import eq, ge, gt, le, lt, ne
import re

from ispopt.explore.engine import fingerprint

FAMILIES = (
    "cache",
    "fusion",
    "arithmetic",
    "precision",
    "representation",
    "sampling",
    "temporal",
    "topology",
    "recomputation",
    "other",
)
INVARIANTS = (
    "interface",
    "iq",
    "border",
    "phase",
    "rounding",
    "signedness",
    "saturation",
    "temporal_state",
    "causality",
    "sample_exact",
    "quality_limits",
    "latency",
    "throughput",
    "resource_budget",
    "other",
)
TERMS = ("logic", "memory", "traffic", "total")
DELTAS = {f"{term}_delta": term for term in TERMS}
METRICS = (*DELTAS, "mae", "p99", "max", "passes", "exact")
PREDICATES = {"lt": lt, "le": le, "gt": gt, "ge": ge, "eq": eq, "ne": ne}
MAX_NUMBER = 2**53 - 1
MAX_PATHS = 4
MAX_PATH_LENGTH = 12
MAX_INVARIANTS = 6
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_PREDICTION_FIELDS = (
    "version",
    "structure_family",
    "expected_delta",
    "preserved_invariants",
    "falsifier",
)


def _object(properties):
    return {
        "type": "object",
        "required": list(properties),
        "additionalProperties": False,
        "properties": properties,
    }


def _prediction_schema():
    delta = {"type": "number", "minimum": -MAX_NUMBER, "maximum": MAX_NUMBER}
    return {
        "version": {"const": 1},
        "structure_family": {"enum": list(FAMILIES)},
        "expected_delta": _object(
            {
                term: {**delta, "type": ["number", "null"]}
                if term != "total"
                else delta
                for term in TERMS
            }
        ),
        "preserved_invariants": {
            "type": "array",
            "minItems": 1,
            "maxItems": MAX_INVARIANTS,
            "uniqueItems": True,
            "items": {"enum": list(INVARIANTS)},
        },
        "falsifier": _object(
            {
                "metric": {"enum": list(METRICS)},
                "op": {"enum": list(PREDICATES)},
                "threshold": delta,
            }
        ),
    }


def design_schema():
    """Return the provider-facing schema for an optional design property."""
    return _object(
        {
            **_prediction_schema(),
            "affected_paths": {
                "type": "array",
                "minItems": 0,
                "maxItems": MAX_PATHS,
                "uniqueItems": True,
                "items": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_PATH_LENGTH,
                    "items": {"type": "string", "minLength": 1, "maxLength": 64},
                },
                "description": (
                    "Give at least one contiguous upstream-to-downstream node path for "
                    "graphs with known nodes. A single node describes a local change. "
                    "An empty list is valid for an opaque task-native graph."
                ),
            },
        }
    )


def _number(value):
    return (
        type(value) in (int, float)
        and -MAX_NUMBER <= value <= MAX_NUMBER
        and isfinite(value)
    )


def _keys(data, fields):
    return isinstance(data, dict) and data.keys() == set(fields)


def _enum_list(data, options):
    return (
        isinstance(data, list)
        and 1 <= len(data) <= MAX_INVARIANTS
        and all(isinstance(value, str) and value in options for value in data)
        and len(set(data)) == len(data)
    )


def _prediction(design, *, fields):
    if not _keys(design, fields):
        raise ValueError("unexpected design fields")
    if type(design["version"]) is not int or design["version"] != 1:
        raise ValueError("unsupported design version")
    if design["structure_family"] not in FAMILIES:
        raise ValueError("unsupported structure family")
    if not _enum_list(design["preserved_invariants"], INVARIANTS):
        raise ValueError("invalid preserved invariants")
    delta = design["expected_delta"]
    if not _keys(delta, TERMS) or any(
        not _number(delta[key]) and (key == "total" or delta[key] is not None)
        for key in TERMS
    ):
        raise ValueError("invalid predicted proxy deltas")
    falsifier = design["falsifier"]
    if (
        not _keys(falsifier, ("metric", "op", "threshold"))
        or falsifier["metric"] not in METRICS
        or falsifier["op"] not in tuple(PREDICATES)
        or not _number(falsifier["threshold"])
    ):
        raise ValueError("invalid development falsifier")
    if falsifier["metric"] in ("mae", "p99", "max") and falsifier["threshold"] < 0:
        raise ValueError("error falsifier threshold must be nonnegative")
    if falsifier["metric"] in ("passes", "exact") and (
        falsifier["threshold"] not in (0, 1) or falsifier["op"] not in ("eq", "ne")
    ):
        raise ValueError("Boolean falsifier requires eq or ne and threshold 0 or 1")


def _graph_path(graph):
    if not isinstance(graph, dict) or not isinstance(graph.get("nodes"), list):
        return {}, set()
    nodes = {
        node["id"]: node
        for node in graph["nodes"]
        if isinstance(node, dict) and isinstance(node.get("id"), str)
    }
    edges = set()
    for name, node in nodes.items():
        ports = node.get("inputs", [])
        if not isinstance(ports, list):
            continue
        for port in ports:
            source = port.get("source") if isinstance(port, dict) else port
            if isinstance(source, str):
                edges.add((source, name))
    return nodes, edges


def _valid_path(path, graph_path):
    nodes, edges = graph_path
    # A leading external input is allowed when a declared port connects it.
    return path[-1] in nodes and all(edge in edges for edge in zip(path, path[1:]))


def validate_design(design, parent_graph, graph):
    """Raise ValueError when design metadata is malformed or paths are unsupported."""
    _prediction(design, fields=(*_PREDICTION_FIELDS, "affected_paths"))
    paths = design["affected_paths"]
    if not isinstance(paths, list) or len(paths) > MAX_PATHS:
        raise ValueError("invalid affected paths")
    available = [_graph_path(parent_graph), _graph_path(graph)]
    if not paths and any(nodes for nodes, _ in available):
        raise ValueError("design requires one path for a graph with identifiable nodes")
    seen = set()
    for path in paths:
        if (
            not isinstance(path, list)
            or not 1 <= len(path) <= MAX_PATH_LENGTH
            or any(
                not isinstance(node, str) or not 1 <= len(node) <= 64 for node in path
            )
            or len(set(path)) != len(path)
            or tuple(path) in seen
        ):
            raise ValueError("invalid affected path")
        if not any(_valid_path(path, view) for view in available):
            raise ValueError("affected path is absent or disconnected in both graphs")
        seen.add(tuple(path))


def _measurements(row):
    if not isinstance(row, dict):
        return {}
    reading = row.get("evaluation") or {}
    res = reading.get("resources")
    if res is None:
        res = (reading.get("diagnostics") or {}).get("resource_components", {})
    return {
        "total": reading.get("cost"),
        **{key: res.get(key) for key in TERMS if key != "total"},
    }


def _delta(row, parent_row):
    candidate, parent = _measurements(row), _measurements(parent_row)
    return {
        term: candidate[term] - parent[term]
        if _number(candidate.get(term))
        and candidate[term] >= 0
        and _number(parent.get(term))
        and parent[term] >= 0
        else None
        for term in TERMS
    }


def _falsifier(falsifier, row, delta):
    metric = falsifier["metric"]
    evaluation = row.get("evaluation") or {}
    if metric in DELTAS:
        value = delta[DELTAS[metric]]
    elif metric in ("passes", "exact"):
        raw = evaluation.get(metric)
        value = (
            int(raw) if type(raw) is bool and _number(evaluation.get("cost")) else None
        )
    else:
        value = (evaluation.get("error") or {}).get(metric)
    status = "unmeasured"
    if _number(value):
        predicate = PREDICATES[falsifier["op"]]
        status = (
            "falsified" if predicate(value, falsifier["threshold"]) else "not_falsified"
        )
    return {"status": status, "observed": value if _number(value) else None}


def design_evidence(row, parent_row):
    """Project valid private proposal metadata and its measured comparison safely."""
    proposal = row.get("proposal") or {}
    if not isinstance(proposal, dict) or "design" not in proposal or "graph" not in row:
        return None
    design = proposal["design"]
    validate_design(design, parent_row.get("graph"), row["graph"])
    facts = _delta(row, parent_row)
    return {
        **deepcopy({key: design[key] for key in _PREDICTION_FIELDS}),
        "design_hash": fingerprint(design),
        "path_hashes": [fingerprint(path) for path in design["affected_paths"]],
        "observed_delta": facts,
        "falsifier_result": _falsifier(design["falsifier"], row, facts),
        "scope": "development_actual_parent",
    }


def _hash(value):
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def validate_design_evidence(value, row, parent_row):
    """Recompute every claimed measurement against public attempt readings."""
    if value is None:
        return
    _prediction(
        value,
        fields=(
            *_PREDICTION_FIELDS,
            "design_hash",
            "path_hashes",
            "observed_delta",
            "falsifier_result",
            "scope",
        ),
    )
    path_hashes = value["path_hashes"]
    if (
        value["scope"] != "development_actual_parent"
        or not _hash(value["design_hash"])
        or not isinstance(path_hashes, list)
        or len(path_hashes) > MAX_PATHS
        or not all(map(_hash, path_hashes))
        or len(set(path_hashes)) != len(path_hashes)
    ):
        raise ValueError("invalid design evidence identity")
    delta = _delta(row, parent_row)
    expected = _falsifier(value["falsifier"], row, delta)
    claimed_delta = value["observed_delta"]
    claimed_result = value["falsifier_result"]
    if (
        not _keys(claimed_delta, TERMS)
        or any(
            reading is not None and not _number(reading)
            for reading in claimed_delta.values()
        )
        or not _keys(claimed_result, ("status", "observed"))
        or claimed_result["status"] not in ("falsified", "not_falsified", "unmeasured")
        or (
            claimed_result["observed"] is not None
            and not _number(claimed_result["observed"])
        )
        or fingerprint(claimed_delta) != fingerprint(delta)
        or fingerprint(claimed_result) != fingerprint(expected)
    ):
        raise ValueError("design evidence conflicts with development measurements")
