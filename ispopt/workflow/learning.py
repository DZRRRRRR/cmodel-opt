"""Summarize scoped development evidence and replay historical routing offline."""

import argparse
from collections import Counter, defaultdict
from math import isfinite
from pathlib import Path
import re

from ispopt.explore.engine import Engine, fingerprint, read_json
from ispopt.explore.planner import _components, _cost, _exact, _passes
from ispopt.explore.decode import dump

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
            is_dominated = any(
                all(other[axis] <= vector[axis] for axis in axes)
                and any(other[axis] < vector[axis] for axis in axes)
                for _, other in cohort
            )
            if not is_dominated:
                frontier.append({"attempt": identifier, "measured": vector})
    frontier.sort(key=lambda item: (item["measured"]["proxy.total"], item["attempt"]))
    return {
        "basis": "minimize_each_recorded_axis_within_equal_axis_sets",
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


def _route(plan):
    plan = plan or {}
    autonomy = plan.get("autonomy") or {}
    slots = []
    for index, slot in enumerate(autonomy.get("slots") or plan.get("slots") or [], 1):
        parent = _attempt(slot.get("parent_id") or slot.get("parent"))
        mode = _symbol(slot.get("mode") or slot.get("lane"))
        if parent or mode:
            slots.append(
                {
                    "slot": index,
                    "mode": mode,
                    "parent": parent,
                    "reason_codes": [
                        reason
                        for reason in slot.get("reason_codes", [])[:4]
                        if _symbol(reason)
                    ],
                }
            )
    return {
        "slots": slots,
        "planner_parents": [
            parent for parent in plan.get("recommended_parents", []) if _attempt(parent)
        ],
        "guidance_present": bool(autonomy),
        "memory_present": "development_memory" in plan,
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


def replay(run, group_id=None):
    """Use a selected group's ledger to compare observed and re-planned routes."""
    from .experiment import DirectEngine, Experiment
    from .guidance import enrich_request
    from .project import planner

    run = Path(run).resolve()
    manifest = _read_local(run, Path("experiment.json"))
    if manifest.get("version") != 1:
        raise ValueError("unsupported workflow ledger version")
    group = Experiment(run)._group(manifest, group_id)
    identifier, strategy = group["id"], group["strategy"]
    if not re.fullmatch(r"(?:single|system|direct)-[0-9]{2}", identifier):
        raise ValueError("invalid replay group directory")
    direct = strategy == "direct"
    engine_type = DirectEngine if direct else Engine
    engine = engine_type(run, None, planner(strategy))
    ledger = _read_local(run, Path("groups") / identifier / "state.json")
    if ledger.get("version") != 1:
        raise ValueError("unsupported Engine ledger version")
    journal = _read_local(run, Path("autonomy.json"), optional=True) or {}
    provider_plans = _provider_plans(journal.get("events", []), identifier)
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
            {**development, "rounds": rounds[:index], "attempts": prior}
        )
        plan = request["plan"] if direct else enrich_request(request)["plan"]
        sent = provider_plans.get(number)
        observed = []
        if recorded is not None:
            observed = _observations(
                attempts_by_round[number], prior, development["baseline"], direct
            )
        historical_route = _route(sent) if sent is not None else None
        replanned_route = _route(plan)
        row = {
            "round": number,
            "state": "observed" if recorded is not None else "unobserved",
            "historical": {
                "engine_recommendation": _route(recorded.get("plan"))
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
        trace.append(row)
        if recorded is not None:
            prior.extend(attempts_by_round[number])
    return {
        "version": 1,
        "group": identifier,
        "strategy": strategy,
        "scope": "selected_group_development_replay",
        "claims": {
            "observed": "Outcomes are historical development measurements.",
            "replanned": "Current code recommends a route using only earlier completed development rounds.",
            "policy_effect": "Unmeasured. Replay provides no estimate of savings or new strategy performance.",
        },
        "rounds": trace,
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


def markdown(report):
    result = [
        f"# Development replay for {report['group']}",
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
    return "\n".join(result).rstrip()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ispopt.workflow replay")
    parser.add_argument("run", type=Path)
    parser.add_argument("--group")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    args = parser.parse_args(argv)
    try:
        report = replay(args.run, args.group)
    except (KeyError, ValueError, OSError) as error:
        parser.error(str(error))
    print(markdown(report) if args.format == "markdown" else dump(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
