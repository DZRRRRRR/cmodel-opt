"""Decode JSON proposals and apply reviewed structural primitives."""

from copy import deepcopy
import json
from math import isfinite


MAX_RESPONSE = 2_000_000
MAX_EDITS = 64
RESPONSE_SCHEMA = {
    "type": "object",
    "required": ["candidates"],
    "candidate": {
        "required": ["parent", "hypothesis"],
        "one_of": ["graph", "edits"],
        "edits": {
            "replace_node": {
                "op": "replace_node",
                "id": "node_id",
                "node": "complete node",
            },
            "patch_node": {
                "op": "patch_node",
                "id": "node_id",
                "changes": {"body": "return p[0];"},
            },
            "insert_node": {
                "op": "insert_node",
                "before": "existing_node_id",
                "node": "complete node",
            },
            "remove_node": {"op": "remove_node", "id": "node_id"},
            "set_output": {"op": "set_output", "id": "node_id"},
        },
    },
}


def dump(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key}")
        result[key] = value
    return result


def _nonfinite(value):
    raise ValueError(f"non-finite JSON number {value}")


def _float(number):
    value = float(number)
    if not isfinite(value):
        raise ValueError("non-finite JSON float")
    return value


def parse(value):
    if isinstance(value, (str, bytes)):
        if len(value) > MAX_RESPONSE:
            raise ValueError("response exceeds the JSON size limit")
        return json.loads(
            value,
            object_pairs_hook=_object,
            parse_constant=_nonfinite,
            parse_float=_float,
        )
    encoded = dump(value)
    if len(encoded.encode()) > MAX_RESPONSE:
        raise ValueError("response exceeds the JSON size limit")
    return json.loads(encoded, object_pairs_hook=_object)


def decode_batch(value, slots):
    try:
        result = parse(value)
        if not isinstance(result, dict) or set(result) != {"candidates"}:
            raise ValueError("expected a JSON object with candidates")
        candidates = result["candidates"]
        if not isinstance(candidates, list) or len(candidates) > slots:
            raise ValueError(f"expected a candidate array of at most {slots} entries")
    except (TypeError, ValueError, RecursionError) as error:
        return [(None, str(error)[:240])] * slots
    return [(c, None) for c in candidates] + [(None, "missing candidate")] * (
        slots - len(candidates)
    )


def edit_graph(parent, edits):
    if not isinstance(edits, list) or not 1 <= len(edits) <= MAX_EDITS:
        raise ValueError(f"edits must contain 1..{MAX_EDITS} operations")
    result = deepcopy(parent)
    nodes = result.get("nodes")
    if not isinstance(nodes, list):
        raise ValueError("task graph has no editable node array")

    def position(name):
        if not isinstance(name, str):
            raise ValueError("node id must be a string")
        for index, node in enumerate(nodes):
            if node["id"] == name:
                return index
        raise ValueError(f"unknown node id {name}")

    for edit in edits:
        if not isinstance(edit, dict):
            raise ValueError("edit must be an object")
        operation = edit.get("op")
        keys = set(edit)
        if operation == "replace_node" and keys == {"op", "id", "node"}:
            index = position(edit["id"])
            value = edit["node"]
            if not isinstance(value, dict) or value.get("id") != edit["id"]:
                raise ValueError("replacement must preserve the node id")
            nodes[index] = value.copy()
        elif operation == "patch_node" and keys == {"op", "id", "changes"}:
            index = position(edit["id"])
            changes = edit["changes"]
            if not isinstance(changes, dict) or not changes or "id" in changes:
                raise ValueError(
                    "node patch requires nonempty changes and preserves the id"
                )
            nodes[index].update(changes)
        elif operation == "insert_node" and keys in (
            {"op", "node"},
            {"op", "before", "node"},
        ):
            value = edit["node"]
            if not isinstance(value, dict) or not isinstance(value.get("id"), str):
                raise ValueError("insert requires a complete node with an id")
            if any(n["id"] == value["id"] for n in nodes):
                raise ValueError("inserted node id already exists")
            index = position(edit["before"]) if "before" in edit else len(nodes)
            nodes.insert(index, value.copy())
        elif operation == "remove_node" and keys == {"op", "id"}:
            del nodes[position(edit["id"])]
        elif operation == "set_output" and keys == {"op", "id"}:
            position(edit["id"])
            result["output"] = edit["id"]
        else:
            raise ValueError(f"invalid edit operation {operation!r}")
    return result


def decode(candidate, parents):
    if not isinstance(candidate, dict) or set(candidate) not in (
        {"parent", "hypothesis", "graph"},
        {"parent", "hypothesis", "edits"},
    ):
        raise ValueError(
            "candidate requires parent, hypothesis and one of graph or edits"
        )
    parent = candidate["parent"]
    if not isinstance(parent, str) or parent not in parents:
        raise ValueError(
            "candidate parent must be original or an earlier available graph"
        )
    hypothesis = candidate["hypothesis"]
    if (
        not isinstance(hypothesis, str)
        or not hypothesis.strip()
        or len(hypothesis) > 1600
    ):
        raise ValueError("hypothesis must use 1..1600 characters")
    graph = (
        candidate.get("graph")
        if "graph" in candidate
        else edit_graph(parents[parent], candidate["edits"])
    )
    if not isinstance(graph, dict):
        raise ValueError("candidate graph must be a JSON object")
    return parent, hypothesis.strip(), graph
