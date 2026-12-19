"""Summarize scoped development evidence and replay historical routing offline."""

import argparse
from collections import Counter, defaultdict
from math import isfinite
from pathlib import Path
import re

from ispopt.explore.engine import Engine, MAX_BATCH, MAX_ROUNDS, fingerprint, read_json
from ispopt.explore.planner import _components, _cost, _exact, _passes
from ispopt.explore.decode import dump

from .hypothesis import FAMILIES, METRICS, PREDICATES, TERMS
from .review import ERROR, RESOURCE

SYMBOL = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:+-]{0,63}\Z")
ATTEMPT = re.compile(r"(?:original|c[0-9]{3,6})\Z")
CATEGORIES = {"exact", "bounded", "duplicate", "invalid", "error", "quality_failed"}
FIELDS = {
    "body": "arithmetic",
    "t": "parameter",
    "inputs": "ports",
    "ports": "ports",
    "kind": "operator",
    "storage": "cache_layout",
    "bits": "width",
    "signed": "signedness",
    "level": "scale",
}
ARITHMETIC = {
    "division_or_modulo": r"[/%]",
    "shift": r"<<|>>",
    "bitwise": r"(?<!&)&(?!&)|(?<!\|)\|(?!\|)|\^|~",
    "multiply": r"\*",
    "branch_or_clamp": r"\bif\s*\(|\?",
    "loop": r"\b(?:for|while)\s*\(",
}
MATF_GRAPH = "77c9b62d34a836d3f7e936656a7b300a7dc5af8eb2269e7d3e1b9e1b151e613a"
MATF_SOURCE = "benchmark/matf_arch/original.json"
MATF_REFERENCE = "benchmark/matf_arch/graph.py"
FRONTIER_BASIS = "minimize_each_recorded_axis_within_equal_axis_sets"
FRONTIER_LANES = ("sample_exact", "bounded_quality")
FRONTIER_AXES = (
    "proxy.total",
    *(f"proxy.{name}" for name in RESOURCE),
    *(f"error.{name}" for name in ERROR),
)


def _card(identifier, nodes, ports, invariants, limits):
    return {
        "id": identifier,
        "revision": 1,
        "nodes": nodes,
        "scope": "Frozen original MATF DAG only",
        "ports": ports,
        "invariants": invariants,
        "evidence": [MATF_SOURCE, MATF_REFERENCE],
        "limits": limits,
    }


MATF_OPERATOR_CONTRACTS = {
    "version": 1,
    "cards": [
        _card(
            "pyramid_5tap",
            [
                "c1_horizontal",
                "r1_horizontal",
                "c2_horizontal",
                "r2_horizontal",
                "c1",
                "r1",
                "c2",
                "r2",
            ],
            [
                "Horizontal reads ordered x offsets -2 through +2 at its declared level.",
                "Vertical reads ordered y offsets -2 through +2 from the horizontal map.",
            ],
            [
                "Each pass uses 1,4,6,4,1 coefficients. Only the vertical pass adds 128 and divides by 256.",
                "Preserve the graph interpreter's level mapping and replicated boundary behavior for equality.",
            ],
            [
                "Applies to the original pyramid arithmetic. Scheduling and cost depend on actual consumers."
            ],
        ),
        _card(
            "frame_cut",
            ["absolute", "net", "coverage", "cut"],
            [
                "Reductions read current and reference level-2 samples. The cut scalar reads the three sums and the level-2 pixel count."
            ],
            [
                "Absolute difference, signed difference and threshold coverage are distinct statistics.",
                "The cut signal gates temporal confidence in the original spatial-motion nodes.",
            ],
            [
                "Threshold semantics are specific to the frozen original MATF implementation."
            ],
        ),
        _card(
            "spatial_motion",
            [f"spatial_motion_{level}" for level in range(3)],
            [
                "p[0..8] and p[9..17] are the current and reference row-major 3x3 neighborhoods. p[18] is the frame cut flag. t is level-specific."
            ],
            [
                "Low 10 bits contain the filtered current sample, the next 10 the filtered reference sample, and the high bits the temporal confidence.",
                "Center spatial and range weights give each denominator at least 256. Each filter rounds by adding half the denominator before division.",
                "Frame cut produces zero confidence. The reference frame is supplied by the caller.",
            ],
            [
                "Original 10-bit representation and per-level IQ only. Packing compatibility alone says nothing about estimator equivalence."
            ],
        ),
        _card(
            "history_reconstruction",
            ["history_2", "history_1", "history_0", "out"],
            [
                "History reads the same-level packed spatial-motion port first. Fine levels also read four packed coarse neighbors, four signed history neighbors, and target y/x phases.",
                "Output reads packed current and its same-level history correction.",
            ],
            [
                "The coarsest history rounds the weighted signed difference symmetrically. Fine levels round coarse and detail contributions separately, then add. History maps are signed 12-bit.",
                "Output adds the signed correction to the filtered current sample and clips to the 10-bit range. History stays within the graph.",
            ],
            [
                "Applicable to the original signed reconstruction. Development equality alone does not establish equality at all phases and boundaries."
            ],
        ),
    ],
}


def _symbol(value):
    return value if isinstance(value, str) and SYMBOL.fullmatch(value) else None


def _attempt(value):
    return value if isinstance(value, str) and ATTEMPT.fullmatch(value) else None


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _nodes(graph):
    return {
        node["id"]: node
        for node in graph.get("nodes", [])
        if isinstance(node, dict) and _symbol(node.get("id"))
    }


def _card_lines(value):
    if not isinstance(value, list):
        return []
    return [
        text.strip()
        for text in value[:3]
        if isinstance(text, str) and text.strip() and len(text) <= 240
    ]


def operator_contracts(context):
    """Select explicitly authorized cards for nodes actually present in the request."""
    base = context["baseline"].get("graph") or {}
    graphs = [
        _nodes(graph)
        for graph in [base, *(row.get("graph") or {} for row in context["parents"])]
    ]
    cards = context["objective"].get("operator_contracts")
    builtin = (
        cards is None
        and context.get("task") == "matf-arch"
        and fingerprint(base) == MATF_GRAPH
    )
    if builtin:
        cards = MATF_OPERATOR_CONTRACTS
    if (
        not isinstance(cards, dict)
        or type(cards.get("version")) is not int
        or cards["version"] != 1
        or not isinstance(cards.get("cards"), list)
    ):
        return None
    matched = []
    for card in cards["cards"][:24]:
        if not isinstance(card, dict):
            continue
        identifier, revision = _symbol(card.get("id")), card.get("revision")
        names, scope = card.get("nodes"), card.get("scope")
        if (
            not identifier
            or type(revision) is not int
            or not 1 <= revision <= 9999
            or not isinstance(names, list)
            or not isinstance(scope, str)
            or not scope.strip()
            or len(scope) > 160
        ):
            continue
        # Built-in semantics describe original bodies and ports, including the
        # original upstream graph. Owner cards specify their own applicability.
        relevant = graphs[:1] if builtin else graphs
        nodes = sorted(
            {
                name
                for name in names[:24]
                if _symbol(name) and any(name in graph for graph in relevant)
            }
        )
        lines = {
            field: _card_lines(card.get(field))
            for field in ("ports", "invariants", "evidence", "limits")
        }
        if nodes and all(lines.values()):
            matched.append(
                {
                    "id": identifier,
                    "revision": revision,
                    "nodes": nodes,
                    "scope": scope.strip(),
                    **lines,
                }
            )
    if matched:
        return {
            "version": 1,
            "source": "frozen_matf_original" if builtin else "frozen_project_objective",
            "cards": matched[:4],
        }
    return None


def _relative(row, reference):
    after, before = _cost(row), _cost(reference)
    if after is None or before is None:
        return None
    parts, older = _components(row), _components(reference)
    delta = after - before
    return {
        "proxy_delta": delta,
        "proxy_saving_fraction": round(-delta / before, 5) if before > 0 else None,
        "component_deltas": {
            key: parts[key] - older[key]
            for key in sorted(parts.keys() & older.keys(), key=str)[:8]
            if _symbol(key)
        },
    }


def _syntax(node):
    body = node.get("body")
    if not isinstance(body, str):
        return set()
    code = re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", "", body)
    return {name for name, pattern in ARITHMETIC.items() if re.search(pattern, code)}


def _mechanism(row, graphs):
    delta = row.get("graph_delta") or {}
    changes = delta.get("changed_nodes") or {}
    added = [name for name in delta.get("added", []) if _symbol(name)]
    removed = [name for name in delta.get("removed", []) if _symbol(name)]
    nodes = sorted(set(added + removed) | {name for name in changes if _symbol(name)})
    kinds = {
        FIELDS.get(field, "other_graph_edit")
        for name in nodes
        for field in changes.get(name, [])
    }
    if added or removed or delta.get("output_changed"):
        kinds.add("topology")
    if delta.get("changed"):
        kinds.add("opaque_graph_edit")
    previous = graphs.get(row.get("parent"), {})
    current = graphs.get(row["id"], {})
    cache, arithmetic = [], []
    for name in nodes:
        left, right = previous.get(name, {}), current.get(name, {})
        if left and right and left.get("storage") != right.get("storage"):
            before, after = left.get("storage"), right.get("storage")
            if _symbol(before) and _symbol(after):
                cache.append({"node": name, "from": before, "to": after})
        if right and (name in added or "body" in changes.get(name, [])):
            before, after = _syntax(left), _syntax(right)
            if before or after:
                arithmetic.append(
                    {
                        "node": name,
                        "candidate_syntax": sorted(after),
                        "added_syntax": sorted(after - before) if left else None,
                        "removed_syntax": sorted(before - after) if left else None,
                    }
                )
    return {
        "kinds": sorted(kinds),
        "nodes": nodes[:8],
        "added_count": len(added),
        "removed_count": len(removed),
        "cache_transitions": cache[:4],
        "arithmetic_syntax": arithmetic[:4],
    }


def _diagnostics(row):
    return row.get("evaluation", {}).get("diagnostics", {})


def _failed_gates(row):
    for gate in _diagnostics(row).get("quality_failures", [])[:16]:
        measure, scope = _symbol(gate.get("measure")), _symbol(gate.get("scope"))
        observed, limit = gate.get("observed"), gate.get("limit")
        if measure and _number(observed) and _number(limit):
            yield measure, scope, observed, limit


def _witnesses(row):
    diagnostics = _diagnostics(row)
    records = []
    for item in diagnostics.get("counterexamples", [])[:2]:
        point = {
            key: item[key]
            for key in ("error", "original", "candidate", "moving")
            if key in item and (_number(item[key]) or type(item[key]) is bool)
        }
        scene = _symbol(item.get("scene"))
        if scene:
            point["scene"] = scene
        if point:
            records.append(point)
    fixed = diagnostics.get("fixed_probes") or {}
    for item in (fixed.get("max_error_positions") or [])[:1]:
        probe, error = _symbol(item.get("probe")), item.get("abs_error")
        if probe and _number(error):
            records.append({"probe": probe, "abs_error": error})
    return records


def _observed(row, known, graphs):
    category = row.get("category")
    parent = _attempt(row.get("parent"))
    record = {
        "attempt": row["id"],
        "category": category if category in CATEGORIES else "unknown",
        "parent": parent,
        "cost": _cost(row),
        "relative_to_parent": _relative(row, known.get(parent, {})),
        "relative_to_original": _relative(row, known["original"]),
        "mechanism": _mechanism(row, graphs),
    }
    if category == "duplicate":
        record["duplicate_of"] = _attempt(row.get("duplicate_of"))
    if category == "error":
        guidance = row.get("failure_guidance") or {}
        record["failure_code"] = _symbol(guidance.get("code"))
    if category == "quality_failed":
        record["failed_development_gates"] = [
            {"measure": name, "scope": scope, "observed": observed, "limit": limit}
            for name, scope, observed, limit in list(_failed_gates(row))[:3]
        ]
        record["counterexamples"] = _witnesses(row)
    return record


def _dominates(left, right, axes):
    return all(left[axis] <= right[axis] for axis in axes) and any(
        left[axis] < right[axis] for axis in axes
    )


def _pareto(rows):
    cohorts = defaultdict(list)
    for row in rows:
        errors = row["evaluation"].get("error") or {}
        vector = {
            "proxy.total": _cost(row),
            **{
                f"proxy.{key}": value
                for key, value in _components(row).items()
                if _symbol(key) and key != "total"
            },
            **{
                f"error.{key}": errors[key]
                for key in ("mae", "p99", "max")
                if _number(errors.get(key))
            },
        }
        axes = tuple(sorted(vector))
        cohorts[axes].append((row["id"], vector))

    frontier = []
    for axes, cohort in cohorts.items():
        for identifier, vector in cohort:
            is_dominated = any(_dominates(other, vector, axes) for _, other in cohort)
            if not is_dominated:
                frontier.append({"attempt": identifier, "measured": vector})
    frontier.sort(key=lambda item: (item["measured"]["proxy.total"], item["attempt"]))
    return {
        "basis": FRONTIER_BASIS,
        "comparable_axis_sets": len(cohorts),
        "frontier_count": len(frontier),
        "members_by_proxy_cost": frontier[:3],
    }


def _lane(history, baseline, exact):
    passing = [row for row in history if _passes(row) and _exact(row) == exact]
    cost = _cost(baseline)
    improved = [row for row in passing if cost is not None and _cost(row) < cost]
    best = min(improved, key=lambda row: (_cost(row), row["id"]), default=None)
    return {
        "development_passes_in_context": len(passing),
        "lower_cost_passes_in_context": len(improved),
        "best_lower_cost_attempt": best["id"] if best else None,
        "context_pareto": _pareto(passing),
    }


def _archive_vector(evaluation):
    resources = evaluation.get("resources") or {}
    errors = evaluation.get("error") or {}
    readings = {
        "proxy.total": evaluation.get("cost"),
        **{f"proxy.{key}": resources.get(key) for key in RESOURCE},
        **{f"error.{key}": errors.get(key) for key in ERROR},
    }
    return {
        axis: value for axis, value in readings.items() if _number(value) and value >= 0
    }


def _admit_frontier(cohort, identifier, vector, observations):
    axes = tuple(vector)
    if any(_dominates(observations[key]["measured"], vector, axes) for key in cohort):
        return
    cohort[:] = [
        key
        for key in cohort
        if not _dominates(vector, observations[key]["measured"], axes)
    ]
    cohort.append(identifier)


def _archive_rank(observation):
    measured = observation["measured"]
    return measured["proxy.total"], measured.get("error.mae", float("inf"))


def _archive_select(eligible, observations):
    if not eligible:
        return {"selected": "original", "ties_before_id": []}
    best = min(_archive_rank(observations[key]) for key in eligible)
    tied = sorted(key for key in eligible if _archive_rank(observations[key]) == best)
    return {"selected": tied[0], "ties_before_id": tied}


def frontier_archive(group):
    """Reconstruct all development prefix frontiers from one full-budget public group."""
    rows = group["attempts"]
    rounds = group["completed_rounds"]
    if (
        not isinstance(rows, list)
        or type(rounds) is not int
        or not 1 <= rounds <= MAX_ROUNDS
        or rounds != len(group["rounds"])
        or len(rows) != group["attempted"]
        or len(rows) % rounds
        or not 1 <= len(rows) // rounds <= MAX_BATCH
    ):
        raise ValueError("frontier archive requires the full frozen group budget")
    batch = len(rows) // rounds
    baseline = group["baseline_cost"]
    observations, snapshots = {}, []
    frontiers = {lane: defaultdict(list) for lane in FRONTIER_LANES}
    qualifying = {lane: [] for lane in FRONTIER_LANES}
    counts = Counter()
    for index, row in enumerate(rows):
        round_number, slot = index // batch + 1, index % batch + 1
        identifier = f"c{index + 1:03d}"
        if (row["id"], row["round"], row["slot"]) != (identifier, round_number, slot):
            raise ValueError(
                "frontier archive requires consecutive development attempts"
            )
        evaluation = row["evaluation"]
        vector = _archive_vector(evaluation)
        cost = vector.get("proxy.total")
        category = row["category"]
        lane = None
        if category in ("exact", "bounded") and evaluation["passes"] is True and cost:
            lane = "sample_exact" if category == "exact" else "bounded_quality"
        eligible = bool(lane and _number(baseline) and cost < baseline)
        observations[identifier] = {
            "round": round_number,
            "category": category if category in CATEGORIES else "unknown",
            "lane": lane,
            "eligible": eligible,
            "measured": vector,
            "missing_axes": [axis for axis in FRONTIER_AXES if axis not in vector],
        }
        if lane:
            counts[lane] += 1
            cohort = frontiers[lane][tuple(sorted(vector))]
            _admit_frontier(cohort, identifier, vector, observations)
            if eligible:
                qualifying[lane].append(identifier)
        if slot != batch:
            continue
        exact, bounded = (qualifying[name] for name in FRONTIER_LANES)
        snapshots.append(
            {
                "round": round_number,
                "attempts_seen": index + 1,
                "lanes": {
                    name: {
                        "passing_count": counts[name],
                        "frontier_count": sum(map(len, frontiers[name].values())),
                        "cohorts": [
                            {"axes": list(axes), "members": list(members)}
                            for axes, members in sorted(frontiers[name].items())
                        ],
                    }
                    for name in FRONTIER_LANES
                },
                "lock_routes": {
                    "cheapest": _archive_select(exact + bounded, observations),
                    "exact_preferred": _archive_select(exact or bounded, observations),
                },
            }
        )
    return {
        "version": 1,
        "scope": "complete_group_development",
        "basis": FRONTIER_BASIS,
        "budget": {"rounds": rounds, "batch": batch},
        "observations": observations,
        "rounds": snapshots,
        "final": snapshots[-1],
    }


def _rows(context):
    number = context.get("round")
    return [
        row
        for row in context["history"]
        if _attempt(row.get("id"))
        and row["id"] != "original"
        and row.get("status") != "reserved"
        and (
            type(number) is not int
            or (type(row.get("round")) is int and 0 < row["round"] < number)
        )
    ]


def _hypothesis_feedback(history):
    outcomes = Counter()
    directions = Counter()
    examples = []
    for row in history:
        evidence = row.get("designEvidence")
        if (
            not isinstance(evidence, dict)
            or evidence.get("scope") != "development_actual_parent"
        ):
            continue
        family = evidence.get("structure_family")
        if evidence.get("version") != 1 or family not in FAMILIES:
            continue
        prediction = evidence.get("expected_delta") or {}
        measured = evidence.get("observed_delta") or {}
        rule = evidence.get("falsifier") or {}
        result = evidence.get("falsifier_result") or {}
        if not all(
            isinstance(item, dict) for item in (prediction, measured, rule, result)
        ):
            continue
        metric, op, threshold = (rule.get(key) for key in ("metric", "op", "threshold"))
        if (
            metric not in METRICS
            or op not in tuple(PREDICATES)
            or not _number(threshold)
        ):
            continue
        observed = result.get("observed")
        status = "unmeasured"
        if _number(observed):
            status = (
                "falsified" if PREDICATES[op](observed, threshold) else "not_falsified"
            )
        if result.get("status") != status:
            continue
        outcomes[status] += 1
        mismatches = []
        for name in TERMS:
            expected, actual = prediction.get(name), measured.get(name)
            if _number(expected) and _number(actual):
                expected_sign = (expected > 0) - (expected < 0)
                actual_sign = (actual > 0) - (actual < 0)
                if expected_sign != actual_sign:
                    directions[name] += 1
                    mismatches.append(
                        {"term": name, "expected": expected, "observed": actual}
                    )
        if status == "falsified" or mismatches:
            examples.append(
                {
                    "attempt": row["id"],
                    "structure_family": family,
                    "falsifier": {
                        "metric": metric,
                        "op": op,
                        "threshold": threshold,
                        "status": status,
                        "observed": observed if _number(observed) else None,
                    },
                    "direction_mismatches": mismatches,
                }
            )
    examples.reverse()
    examples.sort(key=lambda item: item["falsifier"]["status"] != "falsified")
    return {
        "outcomes": dict(sorted(outcomes.items())),
        "direction_mismatch_counts": dict(sorted(directions.items())),
        "examples": examples[:4],
        "action": (
            "Identify the assumption behind each falsified prediction or wrong cost direction. "
            "For a related edit, state the mechanism change and the measurement that would distinguish it."
        ),
    }


def development_memory(context):
    """Create bounded memory solely from the current proposal request's earlier evidence."""
    history = _rows(context)
    baseline = context["baseline"]
    known = {row["id"]: row for row in history}
    graphs = {
        row["id"]: _nodes(row.get("graph") or {})
        for row in context["parents"]
        if row.get("id") in known
    }
    known["original"] = baseline
    graphs["original"] = _nodes(baseline.get("graph") or {})
    attempts = [_observed(row, known, graphs) for row in history]
    lanes = {
        "sample_exact": _lane(history, baseline, True),
        "bounded_quality": _lane(history, baseline, False),
    }
    mechanism_groups = defaultdict(list)
    for record in attempts:
        mechanism = record["mechanism"]
        if mechanism["kinds"]:
            key = (tuple(mechanism["kinds"]), tuple(mechanism["nodes"]))
            mechanism_groups[key].append(record)
    repeated = sorted(
        (group for group in mechanism_groups.values() if len(group) > 1),
        key=lambda group: (-len(group), group[0]["attempt"]),
    )
    failures = defaultdict(list)
    for row in history:
        if row.get("category") == "quality_failed":
            for key in sorted(
                {(name, scope or "") for name, scope, _, _ in _failed_gates(row)}
            ):
                failures[key].append(row["id"])
    repeated_gates = sorted(
        ((key, ids) for key, ids in failures.items() if len(ids) > 1),
        key=lambda pair: (-len(pair[1]), pair[0]),
    )
    ids = dict.fromkeys(
        [
            *(lane["best_lower_cost_attempt"] for lane in lanes.values()),
            *(ids[-1] for _, ids in repeated_gates[:2]),
            *(record["attempt"] for record in reversed(attempts[-6:])),
        ]
    )
    indexed = {record["attempt"]: record for record in attempts}
    return {
        "version": 1,
        "scope": "current_group_earlier_development_context",
        "confidence_limits": [
            "Counts cover rows supplied in this request. Older non-parent rows can be omitted.",
            "Graph edit patterns and arithmetic syntax are descriptive. They do not establish causal or semantic equivalence.",
            "Proxy changes use the current task's estimator. Gates and witnesses apply to this task's development conditions.",
            "Sample-exact means equality on development samples. Both lanes need independent validation.",
        ],
        "attempts_in_context": len(attempts),
        "category_counts": dict(
            sorted(Counter(row["category"] for row in attempts).items())
        ),
        "failure_evidence_coverage": {
            "quality_failures": sum(
                row["category"] == "quality_failed" for row in attempts
            ),
            "quality_failures_with_gate": sum(
                bool(row.get("failed_development_gates")) for row in attempts
            ),
            "quality_failures_with_witness": sum(
                bool(row.get("counterexamples")) for row in attempts
            ),
            "evaluator_errors": sum(row["category"] == "error" for row in attempts),
            "evaluator_errors_with_code": sum(
                bool(row.get("failure_code")) for row in attempts
            ),
        },
        "lanes": lanes,
        "hypothesis_feedback": _hypothesis_feedback(history),
        "repeated_graph_edit_patterns": [
            {
                "kinds": group[0]["mechanism"]["kinds"],
                "nodes": group[0]["mechanism"]["nodes"],
                "attempt_count": len(group),
                "categories": dict(
                    sorted(Counter(row["category"] for row in group).items())
                ),
                "latest_attempts": [row["attempt"] for row in group[-3:]],
            }
            for group in repeated[:4]
        ],
        "repeated_development_gates": [
            {
                "measure": name,
                "scope": scope or None,
                "attempt_count": len(group),
                "latest_attempts": group[-3:],
            }
            for (name, scope), group in repeated_gates[:4]
        ],
        "examples": [
            indexed[identifier] for identifier in ids if identifier in indexed
        ][:6],
    }


def _read_local(run, relative, *, optional=False):
    path = run / relative
    if path.resolve() != path:
        raise ValueError("replay ledger paths must stay in the selected run")
    if optional and not path.exists():
        return None
    return read_json(path)


_ROUTE_MODES = (
    "exact",
    "bounded",
    "structural",
    "pivot",
    "repair",
    "anchor",
    "explore",
    "refactor",
    "reinvent",
    "repair_quality",
    "repair_structure",
    "innovate",
    "converge",
)
_ROUTE_REASONS = (
    "no_lower_cost_exact_anchor",
    "low_cost_narrow_gate_failure",
    "localized_structure_failure",
    "repeated_development_gate",
    "recent_wasted_slots",
    "last_available_batch",
    "thin_quality_margin",
    "unexplored_output_mechanism",
    "protect_sample_exact_frontier",
    "stalled_structure_diversification",
    "joint_response_loss",
    "parameter_binding_test",
    "retry_implementation",
    "combine_inquiries",
)
_FAMILY_COUNTS = (
    "attempted",
    "measured",
    "passed",
    "contributions",
    "falsified",
    "direction_errors",
)


def _route_count(value):
    return type(value) is int and 0 <= value <= MAX_BATCH * MAX_ROUNDS


def _route_family_coverage(value):
    if (
        not isinstance(value, dict)
        or value.get("basis") != "earlier_completed_development_designs"
    ):
        return None
    raw = value.get("families")
    if not isinstance(raw, dict):
        return None
    families = {}
    for family in FAMILIES:
        counters = raw.get(family)
        if isinstance(counters, dict):
            public = {
                key: counters[key]
                for key in _FAMILY_COUNTS
                if _route_count(counters.get(key))
            }
            if public:
                families[family] = public
    stalled = value.get("recent_stalled_families")
    patterns = value.get("recent_stalled_edit_patterns")
    return {
        "basis": "earlier_completed_development_designs",
        "families": families,
        "recent_stalled_families": [
            family
            for family in FAMILIES
            if isinstance(stalled, list) and family in stalled
        ],
        "recent_stalled_edit_patterns": patterns if _route_count(patterns) else None,
    }


def _route_direction(value):
    if (
        not isinstance(value, dict)
        or value.get("basis") != "diversify_development_evidence"
    ):
        return None
    family, component, focus = (
        value.get(key)
        for key in (
            "family_hint",
            "focus_component",
            "focus_basis",
        )
    )
    if family not in FAMILIES or component not in TERMS:
        return None
    summary = {
        "family_hint": family,
        "focus_component": component,
        "basis": "diversify_development_evidence",
    }
    if focus in ("measured_resource_hotspot", "declared_output_ancestry"):
        summary["focus_basis"] = focus
    condition = value.get("falsifier")
    if isinstance(condition, dict):
        metric, operator, threshold = (
            condition.get(key) for key in ("metric", "op", "threshold")
        )
        if (
            metric in METRICS
            and isinstance(operator, str)
            and operator in PREDICATES
            and type(threshold) in (int, float)
            and -(2**53 - 1) <= threshold <= 2**53 - 1
        ):
            summary["falsifier"] = {
                "metric": metric,
                "op": operator,
                "threshold": threshold,
            }
    return summary


def _route(plan, *, direct=False, research=False):
    plan = plan if isinstance(plan, dict) else {}
    autonomy = plan.get("autonomy")
    autonomy = autonomy if isinstance(autonomy, dict) and not direct else {}
    slots = []
    raw_slots = autonomy.get("slots") or plan.get("slots")
    if not isinstance(raw_slots, list) or direct:
        raw_slots = []
    for index, slot in enumerate(raw_slots[:MAX_BATCH], 1):
        if not isinstance(slot, dict):
            continue
        parent = _attempt(slot.get("parent_id") or slot.get("parent"))
        mode = slot.get("mode") or slot.get("lane")
        mode = mode if mode in _ROUTE_MODES else None
        if parent or mode:
            reasons = slot.get("reason_codes")
            entry = {
                "slot": index,
                "mode": mode,
                "parent": parent,
                "reason_codes": [item for item in reasons[:4] if item in _ROUTE_REASONS]
                if isinstance(reasons, list)
                else [],
            }
            experiment = slot.get("experiment")
            if autonomy and isinstance(experiment, dict):
                direction = _route_direction(experiment.get("direction"))
                if direction is not None:
                    entry["direction"] = direction
                if research:
                    for field in ("challenge_index", "source_check_index"):
                        index_hint = experiment.get(field)
                        if type(index_hint) is int and 0 <= index_hint < 3:
                            entry[field] = index_hint
                    question = experiment.get("research_question")
                    if isinstance(question, dict):
                        entry["research_question"] = question
                    elif "parameter_binding_test" in entry["reason_codes"]:
                        entry["research_question"] = {
                            "kind": "parameter_binding_test",
                            "basis_id": parent,
                            "test": experiment["task"],
                            "falsifier": experiment["falsifier"],
                        }
            slots.append(entry)
    coverage = _route_family_coverage(autonomy.get("family_coverage"))
    parents = plan.get("recommended_parents")
    return {
        "slots": slots,
        "planner_parents": [
            parent for parent in parents[:MAX_BATCH] if _attempt(parent)
        ]
        if isinstance(parents, list) and not direct
        else [],
        "guidance_present": bool(autonomy),
        "memory_present": "development_memory" in plan and not direct,
        **({"family_coverage": coverage} if coverage is not None else {}),
    }


def _match_parent(observed, route):
    parents = {slot["slot"]: slot["parent"] for slot in route["slots"]} if route else {}
    return {
        row["slot"]: row["parent"] == parents[row["slot"]]
        for row in observed
        if row["parent"] is not None and parents.get(row["slot"]) is not None
    }


def _provider_plans(events, group):
    dispatches, plans = {}, {}
    for event in events:
        if event.get("group") != group:
            continue
        number, retry = event.get("round"), event.get("retry")
        if (
            event.get("kind") == "provider_attempt"
            and event.get("disposition") == "dispatching"
        ):
            dispatches[number, retry] = event.get("plan")
        if (
            event.get("kind") == "provider_result"
            and event.get("disposition") == "received"
            and (number, retry) in dispatches
        ):
            plans[number] = dispatches[number, retry]
    return plans


def _observations(rows, prior, baseline, direct):
    known = {row["id"]: row for row in prior}
    known["original"] = baseline
    graphs = {
        identifier: _nodes(row.get("graph") or {}) for identifier, row in known.items()
    }
    graphs.update({row["id"]: _nodes(row.get("graph") or {}) for row in rows})
    observed = []
    for row in rows:
        record = _observed(row, known, graphs)
        if direct:
            record = {
                key: record[key] for key in ("attempt", "category", "parent", "cost")
            }
        observed.append({"slot": row["slot"], **record})
    return observed


def _retrospective_controls(prefix):
    """Check observed controls directly, without dispatching a new route."""
    from .research import _controls

    rounds, attempts = prefix["rounds"], prefix["attempts"]
    if not rounds:
        return []
    final_ids = {row["id"] for row in attempts if row["round"] == len(rounds)}
    if not final_ids:
        return []
    controls = _controls(
        {
            "history": attempts,
            "parents": [row for row in attempts if "graph" in row],
            "baseline": prefix["baseline"],
            "objective": prefix["objective"],
        }
    )
    return [row for row in controls if row["child_id"] in final_ids]


def replay(run, group_id=None, *, strategy=None):
    """Compare observed routes with an offline replay of earlier development evidence."""
    from .experiment import DirectEngine, Experiment
    from .guidance import enrich_request
    from .model_context import model_state
    from .project import planner

    run = Path(run).resolve()
    manifest = _read_local(run, Path("experiment.json"))
    if manifest.get("version") != 1:
        raise ValueError("unsupported workflow ledger version")
    group = Experiment(run)._group(manifest, group_id)
    identifier, recorded_strategy = group["id"], group["strategy"]
    if not re.fullmatch(r"(?:single|system|direct)-[0-9]{2}", identifier):
        raise ValueError("invalid replay group directory")
    if strategy not in (None, "research"):
        raise ValueError("only the research strategy can be selected for replay")
    direct = recorded_strategy == "direct"
    if direct and strategy is not None:
        raise ValueError("a direct group cannot be replayed with the research strategy")
    replan_strategy = strategy or recorded_strategy
    research = replan_strategy == "research"
    engine_type = DirectEngine if direct else Engine
    engine = engine_type(run, None, planner(replan_strategy))
    ledger = _read_local(run, Path("groups") / identifier / "state.json")
    if ledger.get("version") != 1:
        raise ValueError("unsupported Engine ledger version")
    journal = _read_local(run, Path("autonomy.json"), optional=True) or {}
    provider_plans = _provider_plans(journal.get("events", []), identifier)
    recorded_research = {}
    recorded_lead = {}
    if not direct and "leadResearch" in manifest.get("config", {}):
        from .lead import verify_records

        recorded_lead = {
            r["round"]: r for r in verify_records(run, journal)[identifier]
        }
    if "deepResearch" in manifest.get("config", {}):
        from .investigation import reports

        recorded_research = {r["round"]: r for r in reports(journal)[identifier]}
    development = {
        field: ledger[field] for field in ("task", "objective", "baseline", "limits")
    }
    rounds = ledger["rounds"]
    attempts_by_round = defaultdict(list)
    for row in ledger["attempts"]:
        attempts_by_round[row["round"]].append(row)
    trace, prior = [], []
    for index in range(len(rounds) + (len(rounds) < development["limits"]["rounds"])):
        number = index + 1
        recorded = rounds[index] if index < len(rounds) else None
        if recorded is not None and recorded["round"] != number:
            raise ValueError("replay requires consecutive completed rounds")
        request = engine._request(
            model_state(
                {**development, "rounds": rounds[:index], "attempts": prior},
                research=research,
            )
        )
        plan = request["plan"] if direct else enrich_request(request)["plan"]
        sent = provider_plans.get(number)
        observed = []
        if recorded is not None:
            observed = _observations(
                attempts_by_round[number], prior, development["baseline"], direct
            )
        historical_route = _route(sent, direct=direct) if sent is not None else None
        replanned_route = _route(plan, direct=direct, research=research)
        row = {
            "round": number,
            "state": "observed" if recorded is not None else "unobserved",
            "historical": {
                "engine_recommendation": _route(recorded.get("plan"), direct=direct)
                if recorded
                else None,
                "provider_recommendation": historical_route,
                "provider_parent_matches_by_slot": _match_parent(
                    observed, historical_route
                ),
            },
            "observed": observed,
            "replanned": {
                "recommendation": replanned_route,
                "historical_parent_matches_by_slot": _match_parent(
                    observed, replanned_route
                ),
                "earlier_attempt_count": len(prior),
            },
        }
        if not direct:
            row["replanned"]["development_memory"] = plan["development_memory"]
            if "operator_contracts" in plan:
                row["replanned"]["operator_contracts"] = plan["operator_contracts"]
        if research:
            row["replanned"]["research"] = plan["research"]
        if number in recorded_lead:
            row["historical"]["leadResearch"] = recorded_lead[number]
        if number in recorded_research:
            row["historical"]["investigation"] = recorded_research[number]
        trace.append(row)
        if recorded is not None:
            prior.extend(attempts_by_round[number])
    final_controls = []
    final_inquiries = None
    if research and rounds:
        from .inquiry import inquiry_graph

        completed = model_state(
            {**development, "rounds": rounds, "attempts": prior}, research=True
        )
        final_controls = _retrospective_controls(completed)
        final_inquiries = inquiry_graph(
            completed["attempts"], baseline=completed["baseline"]
        )
    return {
        "version": 1,
        "group": identifier,
        "strategy": recorded_strategy,
        "recorded_strategy": recorded_strategy,
        "replan_strategy": replan_strategy,
        "scope": "selected_group_development_replay",
        "claims": {
            "observed": "Outcomes are historical development measurements.",
            "replanned": "Current code recommends a route using only earlier completed development rounds.",
            "policy_effect": "Unmeasured. Replay provides no estimate of savings or new strategy performance.",
        },
        "rounds": trace,
        **({"inquiry_graph": final_inquiries} if final_inquiries is not None else {}),
        **(
            {
                "retrospective": {
                    "scope": "completed_development_without_new_recommendation",
                    "through_round": len(rounds),
                    "budget_exhausted": len(rounds) == development["limits"]["rounds"],
                    "controls": final_controls,
                }
            }
            if final_controls
            else {}
        ),
    }


def _markdown_route(route):
    if route is None:
        return "Unavailable"
    if route["slots"]:
        return ", ".join(
            f"{slot['slot']} {slot['mode'] or 'unspecified'} / {slot['parent'] or 'unspecified'}"
            for slot in route["slots"]
        )
    return ", ".join(route["planner_parents"]) or "No parent recommendation"


def _markdown_route_evidence(label, route):
    if route is None:
        return []
    lines = []
    coverage = route.get("family_coverage")
    if coverage is not None:
        lines.append(
            f"- {label} structure-family coverage from earlier completed development:"
        )
        for family, counts in coverage["families"].items():
            details = ", ".join(
                f"{key.replace('_', ' ')} {value}" for key, value in counts.items()
            )
            lines.append(f"  - `{family}` · {details}")
        if coverage["recent_stalled_families"]:
            lines.append(
                "  - Recently stalled families · "
                + ", ".join(
                    f"`{family}`" for family in coverage["recent_stalled_families"]
                )
            )
        if coverage["recent_stalled_edit_patterns"] is not None:
            lines.append(
                f"  - Recently stalled edit patterns · {coverage['recent_stalled_edit_patterns']}"
            )
    for slot in route["slots"]:
        direction = slot.get("direction")
        if direction is None:
            continue
        line = (
            f"- {label} slot {slot['slot']} · family `{direction['family_hint']}` "
            f"· cost component `{direction['focus_component']}`"
        )
        if slot["reason_codes"]:
            line += " · route reasons " + ", ".join(
                f"`{reason}`" for reason in slot["reason_codes"]
            )
        if direction.get("focus_basis"):
            line += f" · evidence `{direction['focus_basis']}`"
        if condition := direction.get("falsifier"):
            line += f" · falsifier `{condition['metric']} {condition['op']} {condition['threshold']}`"
        lines.append(line)
    return lines


def _markdown_controls(controls):
    lines = []
    for row in controls:
        responses = ", ".join(
            f"`{reading['measure']}` {reading['reading']} / {reading['limit']}"
            if reading["reading"] is not None
            else f"`{reading['measure']}` unmeasured"
            for reading in row["responses"]
        )
        lines.append(
            f"- `{row['parent_id']}` → `{row['child_id']}` · "
            f"{row['control'].replace('_', ' ')} · {row['verdict'].replace('_', ' ')}"
            + (
                f" · development readings and lower bounds {responses}"
                if responses
                else ""
            )
        )
    return lines


def _markdown_research(replanned):
    research = replanned["research"]
    lines = ["### Replanned research", ""]
    for slot in replanned["recommendation"]["slots"]:
        for field in ("challenge_index", "source_check_index"):
            if field not in slot:
                continue
            challenge = research["challenges"][slot[field]]
            evidence = challenge["evidence"]
            path = (
                f" · `{evidence['source']}` → `{evidence['consumer']}`"
                if challenge["kind"] == "challenge_dependency"
                else ""
            )
            lines.append(
                f"- Slot {slot['slot']} · {challenge['kind'].replace('_', ' ')}{path} · "
                f"{challenge['test']}"
            )
        if question := slot.get("research_question"):
            refs = ", ".join(question.get("sources", []))
            lines.append(
                f"- Slot {slot['slot']} · {question['kind'].replace('_', ' ')} "
                + (f"({refs}) " if refs else "")
                + "· "
                + question["test"]
            )
    if test := research.get("controlled_test"):
        binding = test["binding"]
        lost = ", ".join(
            f"`{item['measure']}` {item['original']} → {item['observed']} (minimum {item['limit']})"
            for item in test["response_losses"]
        )
        lines.append(
            f"- Controlled hypothesis on `{test['parent_id']}` · "
            f"`{binding['source_node']}.{binding['field']}` → "
            f"`{binding['target_node']}.{binding['field']}` · "
            f"restore {binding['candidate_value']} → {binding['reference_value']} · {lost}"
        )
    for item in research["source_math"]["items"][:2]:
        text = (
            f"- Source arithmetic `{item['node']}` · {item['kind'].replace('_', ' ')}"
        )
        if witness := item.get("rounding_witness"):
            text += (
                f" · synthetic local rounding result {witness['original_result']} → "
                f"{witness['alternative_result']}"
            )
        lines.append(text)
    for join in research["declared_stream_joins"][:2]:
        lines.append(
            f"- Declared stream join `{join['node']}` · "
            + ", ".join(f"`{name}`" for name in join["streams"])
        )
    study = research.get("information_study") or {}
    if study.get("status") == "observed":
        lines.append(
            f"- Information study · {study['coverage']['rows']} supplied development "
            f"rows · {study['exact']['minimal_count']} inclusion-minimal exact subsets "
            "not refuted by these rows."
        )
        for label in ("exact", "bounded"):
            track = study.get(label)
            if track and (witness := track.get("conflict")):
                columns = ", ".join(study["columns"][i] for i in witness["columns"])
                lines.append(
                    f"  - {label.capitalize()} sample conflict on {columns or 'no signals'} · "
                    f"minimum possible worst-case error {witness['minimum_worst_case_error']} "
                    f"exceeds {track['max_error']}."
                )
            for cut in study.get("state_interfaces", {}).get(label, []):
                encoded = ", ".join(study["columns"][i] for i in cut["encoded"])
                retained = ", ".join(study["columns"][i] for i in cut["retained"])
                ordered = cut["interval_state_minimum"]
                n = cut["distinct_states"]
                lines.append(
                    f"  - {label.capitalize()} code for {encoded} with {retained} retained · "
                    f"{cut['clique_lower_bound']}–{cut['coloring_upper_bound']} states "
                    f"on this trace · {cut['tested_pairs']}/{n * (n - 1) // 2} pairs compared"
                    + (f" · minimum {ordered} contiguous intervals" if ordered else "")
                )
    if schedule := research.get("schedule_study"):
        cells = ", ".join(
            f"{name} {cell['id']} ({cell['status']})" if cell else f"{name} missing"
            for name, cell in schedule["cells"].items()
        )
        lines.append(f"- Computation and storage · {schedule['status']} · {cells}")
        for key, change in schedule["contrasts"].items():
            lines.append(f"  - {key.replace('_', ' ')} · {change:+} proxy units")
    for item in research["contrasts"]["parent_transitions"][:2]:
        for gate in item["gate_comparisons"]:
            if gate["status"] not in ("recovered", "still_failed", "new_failure"):
                continue
            lines.append(
                f"- Prior contrast `{item['parent_id']}` → `{item['child_id']}` "
                f"({item['attribution']}) · `{gate['measure']}` "
                f"{gate['before']} → {gate['after']} · {gate['status'].replace('_', ' ')}"
                + (
                    " · peak moved"
                    if gate.get("peak_positions", {}).get("status") == "moved"
                    else ""
                )
            )
    lines.extend(_markdown_controls(research["previous_controls"]))
    return [*lines, ""]


def markdown(report):
    result = [
        f"# Development replay for {report['group']}",
        "",
        f"Recorded strategy — `{report.get('recorded_strategy', report['strategy'])}`",
        f"Replanned strategy — `{report.get('replan_strategy', report['strategy'])}`",
        "",
        *(report["claims"].values()),
        "",
    ]
    for row in report["rounds"]:
        historical, replanned = row["historical"], row["replanned"]
        result.extend(
            [
                f"## Round {row['round']} ({row['state']})",
                "",
                f"- Recorded engine route — {_markdown_route(historical['engine_recommendation'])}",
                f"- Recorded provider route — {_markdown_route(historical['provider_recommendation'])}",
                f"- Replanned route — {_markdown_route(replanned['recommendation'])}",
                f"- Earlier completed attempts used to form the replay context — {replanned['earlier_attempt_count']}",
                *_markdown_route_evidence(
                    "Recorded engine", historical["engine_recommendation"]
                ),
                *_markdown_route_evidence(
                    "Recorded provider", historical["provider_recommendation"]
                ),
                *_markdown_route_evidence("Replanned", replanned["recommendation"]),
                "",
            ]
        )
        if lead := historical.get("leadResearch"):
            result.extend(
                [
                    f"Recorded lead research · {len(lead['steps'])} actions · {lead['stop']} · selected {', '.join(lead['selected']) or 'none'}. No model calls repeated.",
                    "",
                ]
            )
        if study := historical.get("investigation"):
            result.extend(
                [
                    f"Recorded research · {len(study['steps'])} steps · {study['stop']} · "
                    f"selected {', '.join(study['selected']) or 'none'}. "
                    "Offline planning did not repeat these model calls.",
                    "",
                ]
            )
        if row["observed"]:
            result.extend(
                [
                    "| Slot | Attempt | Actual parent | Outcome | Development proxy |",
                    "| --- | --- | --- | --- | ---: |",
                ]
            )
            for observed in row["observed"]:
                cost = observed["cost"] if observed["cost"] is not None else "—"
                result.append(
                    f"| {observed['slot']} | {observed['attempt']} | {observed['parent'] or '—'} "
                    f"| {observed['category']} | {cost} |"
                )
            result.append("")
        memory = replanned.get("development_memory")
        if memory:
            coverage = memory["failure_evidence_coverage"]
            result.append(
                f"Development memory includes {memory['attempts_in_context']} earlier attempts. "
                f"{coverage['quality_failures_with_witness']} of {coverage['quality_failures']} "
                "quality failures have a recorded witness."
            )
            result.append("")
        if "research" in replanned:
            result.extend(_markdown_research(replanned))
    if graph := report.get("inquiry_graph"):
        result.extend(
            [
                "## Research hypotheses through completed development",
                "",
                "Relations are declarations. A failed implementation leaves the claim untested. "
                "Unlinked attempts have no verified declaration. No new slots are allocated.",
                "",
                "| Hypothesis | Relation | Sources | Implementations | Latest observation |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for node in graph["nodes"]:
            result.append(
                f"| {node['id']} | {node['relation']} | {', '.join(node['sources']) or '—'} | "
                f"{', '.join(node['attempts'])} | {node['status']} |"
            )
        result.append("")
    if terminal := report.get("retrospective"):
        result.extend(
            [
                f"## Retrospective controls through round {terminal['through_round']}",
                "",
                "Completed development evidence only."
                + (
                    " The proposal budget is exhausted."
                    if terminal["budget_exhausted"]
                    else ""
                ),
                "",
                *_markdown_controls(terminal["controls"]),
                "",
            ]
        )
    return "\n".join(result).rstrip()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ispopt.workflow replay")
    parser.add_argument("run", type=Path)
    parser.add_argument("--group")
    parser.add_argument(
        "--strategy", choices=("research",), help="replan a guided group offline"
    )
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    args = parser.parse_args(argv)
    try:
        report = replay(args.run, args.group, strategy=args.strategy)
    except (KeyError, ValueError, OSError) as error:
        parser.error(str(error))
    print(markdown(report) if args.format == "markdown" else dump(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
