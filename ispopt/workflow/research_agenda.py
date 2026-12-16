"""Build a bounded research agenda from the current group's development prefix."""

from itertools import combinations

from ispopt.explore.planner import _components, _cost, _exact, _passes

from .inquiry import inquiry_graph, inquiry_parent


INSTRUCTIONS = (
    "Treat each algorithmic claim separately from the implementation that tested it. "
    "In an innovation slot derive an alternative from the observable behavior first, "
    "then challenge a dependency of the original and search for a counterexample. "
    "Describe the chosen rule and which computation actually disappears. "
    "Use the optional inquiry field to preserve the principle, the assumption it "
    "depends on and a concrete counterexample to seek. Use relation new with no "
    "sources for a new claim, refine for a changed assumption, combine for a joint "
    "test and retry only for the same untested claim after an implementation fault. "
    "Sources are earlier h IDs from plan.research.inquiry_graph. The executable "
    "parent is still a supplied program, never an h ID or an invalid attempt. "
    "A declared relation does not establish causality. Keep the numerical prediction "
    "in design when available and name what would falsify it. Stay within the batch."
)


def _repair(context, graph):
    # The most recent batch fits in the engine's bounded history. An older
    # statement may have left the request, so never ask the model to guess it.
    previous = {
        row["id"]: row
        for row in context["history"]
        if row.get("round") == context["round"] - 1
    }
    options = []
    for node in graph["nodes"]:
        failed = previous.get(node["latest"])
        if not failed or not node["retryable"]:
            continue
        parent = failed.get("parent") or inquiry_parent(failed)
        if parent == "original" and not isinstance(
            context["baseline"].get("graph"), dict
        ):
            continue
        fault = failed.get("failure_guidance") or {}
        code = fault.get("code")
        # An unclassified adapter error or a malformed legacy envelope is
        # too weak a reason to spend another slot on the same implementation.
        if code in (None, "invalid_proposal", "evaluation_error") and not failed.get(
            "inquiry"
        ):
            continue
        options.append(
            (
                not bool(fault.get("forward_references")),
                node["relation"] == "unlinked",
                node["id"],
                {
                    "kind": "retry_implementation",
                    "basis_id": parent,
                    "sources": [node["id"]],
                    "failed_attempt": failed["id"],
                    "failure": fault,
                    "test": (
                        "Recover the principle and falsifier from the failed attempt in "
                        "context.history. Rebuild from basis_id and declare inquiry.relation "
                        "retry with the given sources. Correct only the implementation fault. "
                        "Check producer order and cycles, all ports and integer bounds before "
                        "submitting. A different rule requires a refinement or a new claim "
                        "if the source was unlinked. The failed attempt has no measurement."
                    ),
                },
            )
        )
    return min(options)[-1] if options else None


def _combine(context, graph):
    """Ask only about complementary, measured improvements, never add their gains."""
    records = {row["id"]: row for row in context["history"]}
    baseline = context["baseline"]
    prior = {
        frozenset(pair)
        for n in graph["nodes"]
        if n["relation"] == "combine"
        for pair in combinations(n["sources"], 2)
    }
    exact_first = context["objective"].get("selection") == "exact-preferred"

    def rank(entry):
        return (exact_first and not _exact(entry[1]), _cost(entry[1]), entry[0])

    improved = []
    for node in graph["nodes"]:
        row = records[node["latest"]]
        if (
            node["relation"] == "unlinked"
            or node["status"] not in ("sample_exact", "passing")
            or not _passes(row)
            or _cost(baseline) is None
            or _cost(row) >= _cost(baseline)
        ):
            continue
        parts = _components(row)
        if not {"logic", "memory"} <= parts.keys():
            continue
        improved.append((node["id"], row, parts))
    options = []
    for left, right in combinations(improved, 2):
        a, b = left[2], right[2]
        if (
            frozenset((left[0], right[0])) in prior
            or max(left[1]["round"], right[1]["round"]) != context["round"] - 1
            or (a["logic"] - b["logic"]) * (a["memory"] - b["memory"]) >= 0
        ):
            continue
        first, second = sorted((left, right), key=rank)
        options.append((rank(first), rank(second), first, second))
    if not options:
        return None
    _, _, first, second = min(options, key=lambda opt: opt[:2])
    return {
        "kind": "combine_inquiries",
        "basis_id": first[1]["id"],
        "other_id": second[1]["id"],
        "sources": [first[0], second[0]],
        "measurements": [
            {
                "attempt": row["id"],
                "logic": parts["logic"],
                "memory": parts["memory"],
                "total": _cost(row),
                "sample_exact": _exact(row),
            }
            for _, row, parts in (first, second)
        ],
        "test": (
            "These passing graphs trade logic for memory. Identify the actual mechanisms "
            "in both programs. Test a joint implementation only if their semantic and "
            "schedule assumptions are compatible. Declare combine and the given sources "
            "when both are used. Look for duplicated work or lost throughput, remeasure "
            "against both totals and never add the two savings. If incompatible, give "
            "the conflict and use this slot for a distinct new hypothesis."
        ),
    }


def agenda(context):
    graph = inquiry_graph(context["history"], baseline=context["baseline"])
    action = None
    remaining = context.get("remaining", {})
    if (
        context.get("slots", 1) > 1
        and remaining.get("slots", 2) > 1
        and remaining.get("rounds", 1) > 0
    ):
        action = _repair(context, graph) or _combine(context, graph)
    return graph, action


def graph_ids(action):
    return [
        action[key]
        for key in ("basis_id", "other_id")
        if action and key in action and action[key] != "original"
    ]
