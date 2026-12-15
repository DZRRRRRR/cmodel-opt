"""Select the next development experiment from a frozen Engine request."""

from collections import Counter
from math import isfinite

from ispopt.explore.planner import _components, _cost, _exact, _passes
from ispopt.explore.planner import _resource_delta

from .learning import development_memory, operator_contracts


TASKS = {
    "anchor": "Find a lower-cost sample-exact anchor. Derive equality over legal input and IQ ranges before claiming it, and test arithmetic and boundary extremes.",
    "repair_quality": "Start from the failed measured candidate and isolate one mechanism that plausibly explains its failed gate. Preserve the targeted savings while correcting that mechanism.",
    "repair_structure": "Repair the localized graph or evaluator constraint while keeping the proposed mechanism testable. Check the changed path, types, bounds and effective consumers before submitting.",
    "pivot": "Change the causal mechanism behind the recent rejected or repeated proposals. Select a different active dependency or a genuinely different way to realize it.",
    "innovate": "Design a genuinely different mechanism on the active output path. Use the graph, operands, consumers and measured interventions to explain the original behavior and how your redesign preserves it.",
    "converge": "Advance the passing frontier with one measurable change and a low dependency on further repair. Protect the weakest measured gate and validate the cost change.",
}
FAILURES = {"duplicate", "invalid", "error", "quality_failed"}


def _gates(row, field):
    diagnostics = row.get("evaluation", {}).get("diagnostics", {})
    gates = []
    for gate in diagnostics.get(field, []):
        measure, observed, limit = (
            gate.get(key) for key in ("measure", "observed", "limit")
        )
        if not isinstance(measure, str) or not all(
            type(value) in (int, float) and isfinite(value)
            for value in (observed, limit)
        ):
            continue
        direction = gate.get("direction")
        if direction not in {"min", "max"}:
            tokens = measure.lower().replace("-", "_").split("_")
            minimum = any(token in {"min", "minimum"} for token in tokens)
            maximum = any(token in {"max", "maximum"} for token in tokens)
            margin = gate.get("margin")
            if minimum != maximum:
                direction = "min" if minimum else "max"
            elif observed != limit and margin in (observed - limit, limit - observed):
                direction = "min" if margin == observed - limit else "max"
            elif field == "quality_failures" and observed != limit:
                # A recorded violation determines its inequality if the numeric pair differs.
                direction = "min" if observed < limit else "max"
            else:
                continue
        margin = observed - limit if direction == "min" else limit - observed
        if field == "quality_failures" and margin >= 0:
            continue
        detail = {
            "measure": measure,
            "observed": observed,
            "limit": limit,
            "direction": direction,
            "normalized_slack": margin / (abs(limit) or 1),
        }
        if isinstance(gate.get("scope"), str):
            detail["scope"] = gate["scope"]
        gates.append(detail)
    return sorted(gates, key=lambda gate: (gate["normalized_slack"], gate["measure"]))


def _measured_below(rows, baseline):
    cost = _cost(baseline)
    return [
        row for row in rows if _passes(row) and cost is not None and _cost(row) < cost
    ]


def _nearest_repair(rows, parents, goal):
    options = []
    tried = {row.get("parent") for row in rows}
    for row in rows:
        cost = _cost(row)
        identifier = row["id"]
        if row.get("category") != "quality_failed" or identifier not in parents:
            continue
        if cost is None or goal is None or cost >= goal or identifier in tried:
            continue
        failures = _gates(row, "quality_failures")
        if not failures or len(failures) > 2:
            continue
        severity = max(-gate["normalized_slack"] for gate in failures)
        if 0 < severity <= 0.25:
            available_saving = (goal - cost) / goal
            options.append((severity / available_saving, cost, identifier, row))
    return min(options, default=(0, 0, "", None))[-1]


def _localized_failure(rows, parents):
    tried = {row.get("parent") for row in rows}
    for row in reversed(rows):
        guidance = row.get("failure_guidance") or {}
        if (
            row["id"] in parents
            and row["id"] not in tried
            and row.get("category") == "error"
            and guidance.get("code")
            and guidance.get("locations")
        ):
            return row
    return None


def _sources(node):
    sources = [
        port.get("source") if isinstance(port, dict) else port
        for port in node.get("inputs", [])
    ]
    return list(dict.fromkeys(source for source in sources if isinstance(source, str)))


def _active_path(row, focus, tried):
    graph = row.get("graph") or {}
    output = graph.get("output")
    nodes = {
        node["id"]: {
            "id": node["id"],
            "kind": node.get("kind"),
            "level": node.get("level"),
            "bits": node.get("bits"),
            "storage": node.get("storage"),
            "sources": _sources(node),
            "consumers": [],
        }
        for node in graph.get("nodes", [])
        if isinstance(node, dict) and isinstance(node.get("id"), str)
    }
    active = set()
    upstream = [output] if isinstance(output, str) else []
    while upstream:
        name = upstream.pop()
        if name not in active and name in nodes:
            active.add(name)
            upstream.extend(nodes[name]["sources"])
    for name in sorted(active):
        for source in nodes[name]["sources"]:
            if source in active:
                nodes[source]["consumers"].append(name)

    # Rank declared paths only. A graph port alone does not prove functional influence.
    def rank(node):
        storage = node["storage"]
        placed = storage in ("line", "frame")
        matches = placed if focus == "memory" else node["kind"] == "map"
        return (node["id"] in tried, not matches, -len(node["consumers"]), node["id"])

    prioritized = sorted((nodes[name] for name in active), key=rank)[:5]
    return {
        "output": output if isinstance(output, str) else None,
        "focus_nodes": prioritized,
        "basis": "declared_output_ancestry",
    }


def _experiment(
    mode, row, ancestor, baseline, graph_row, recent, focus_offset, champion
):
    diagnostics = row.get("evaluation", {}).get("diagnostics", {})
    failures = _gates(row, "quality_failures")
    margins = _gates(row, "quality_margins")
    counterexamples = [
        {
            key: witness[key]
            for key in ("scene", "error", "original", "candidate", "moving")
            if key in witness
        }
        for witness in diagnostics.get("counterexamples", [])[:2]
    ]
    probes = diagnostics.get("fixed_probes", {})
    probe_witnesses = [
        {key: probe[key] for key in ("probe", "abs_error") if key in probe}
        for probe in (probes.get("max_error_positions") or [])[:2]
    ]
    parts = _components(graph_row)
    ranked = sorted(parts, key=lambda name: (-parts[name], name))
    focus = ranked[focus_offset % len(ranked)] if ranked else None
    avoid = {
        node
        for item in recent
        if item.get("category") in FAILURES
        for node in (item.get("graph_delta") or {}).get("changed_nodes", {})
    }
    guidance = row.get("failure_guidance") or {}
    delta = row.get("graph_delta") or {}
    target = champion if mode in ("repair_quality", "repair_structure") else row
    structure = None
    if mode == "repair_structure":
        structure = {
            "code": guidance.get("code"),
            "locations": [
                {key: location[key] for key in ("node", "field") if key in location}
                for location in guidance.get("locations", [])[:4]
            ],
        }
    return {
        "task": TASKS[mode],
        "focus_component": focus,
        "cost": _cost(row),
        "cost_target": {"id": target["id"], "cost": _cost(target)},
        "relative_to_parent": _resource_delta(row, ancestor),
        "relative_to_original": _resource_delta(row, baseline),
        "observed_parent_edit": {
            key: delta[key]
            for key in ("added", "removed", "changed_nodes", "output_changed")
            if key in delta
        },
        "path": _active_path(graph_row, focus, avoid if mode == "pivot" else ()),
        "tightest_development_gates": (failures or margins)[:3],
        "counterexamples": counterexamples,
        "fixed_probe_witnesses": probe_witnesses,
        "structure_failure": structure,
        "preserve": [
            "Frozen observable interface, IQ, integer legality and evaluation conditions",
            "Any required output behavior and temporal or boundary invariants",
        ]
        + (
            ["Sample-exact output; distinguish tested equality from proof"]
            if mode == "anchor"
            else []
        ),
        "falsifier": (
            "Reject the claimed improvement if it does not reduce the targeted measured "
            "cost against cost_target, breaches an unchanged development "
            "gate, or fails the predicted scenario/probe or active-path check. "
            "Name the specific failure regime and predicted observation before evaluation."
        ),
        "avoid_attempts": [
            item["id"] for item in recent if item.get("category") in FAILURES
        ],
    }


def enrich_request(request):
    """Add autonomous advice without modifying planner or evaluator inputs."""
    context = request["context"]
    plan = request["plan"]
    baseline = {**context["baseline"], "id": "original"}
    history = context["history"]
    parents = {"original": baseline, **{row["id"]: row for row in context["parents"]}}
    rows = {**parents, **{row["id"]: row for row in history}}
    available = [row for row in history if row["id"] in parents]
    slots = request["slots"]
    remaining = context["remaining"]
    recent = history[-max(2, slots * 2) :]
    improvements = _measured_below(available, baseline)

    def ranking(row):
        return (
            _cost(row),
            row["evaluation"].get("error", {}).get("mae", float("inf")),
            row["id"],
        )

    best = min(improvements, key=ranking, default=baseline)
    anchor = min(
        (row for row in improvements if _exact(row)), key=ranking, default=baseline
    )
    exact_preferred = context["objective"].get("selection") == "exact-preferred"
    champion = anchor if exact_preferred and anchor["id"] != "original" else best
    repair = _nearest_repair(history, parents, _cost(champion))
    structural = _localized_failure(recent, parents)
    gates = Counter(
        (gate["measure"], gate.get("scope"))
        for row in recent
        for gate in _gates(row, "quality_failures")
    )
    blocked = sum(row.get("category") in FAILURES for row in recent)
    stuck = len(recent) >= 2 and blocked * 2 >= len(recent)
    repeated_gate = any(count > 1 for count in gates.values())
    narrowing = remaining["slots"] <= slots
    weak_gates = _gates(champion, "quality_margins")
    thin_margin = bool(weak_gates) and weak_gates[0]["normalized_slack"] <= 0.05

    routes = []
    if (
        anchor["id"] == "original"
        and (exact_preferred or not history)
        and not stuck
        and not (narrowing and champion["id"] != "original")
    ):
        routes.append(("anchor", anchor, "no_lower_cost_exact_anchor"))
    if repair is not None:
        routes.append(("repair_quality", repair, "low_cost_narrow_gate_failure"))
    if structural is not None:
        routes.append(("repair_structure", structural, "localized_structure_failure"))
    if stuck or repeated_gate:
        reason = "repeated_development_gate" if repeated_gate else "recent_wasted_slots"
        routes.append(("pivot", champion, reason))
    if champion["id"] != "original" and (narrowing or thin_margin):
        reason = "last_available_batch" if narrowing else "thin_quality_margin"
        routes.append(("converge", champion, reason))
    routes.append(("innovate", best, "unexplored_output_mechanism"))
    if not any(mode == "anchor" for mode, _, _ in routes):
        routes.append(("anchor", anchor, "protect_sample_exact_frontier"))
    if len(routes) > 2 and routes[0][0] != "innovate" and not stuck:
        innovative = next(
            index for index, (mode, _, _) in enumerate(routes) if mode == "innovate"
        )
        routes.insert(1, routes.pop(innovative))

    assigned = []
    offset = Counter()
    for index in range(slots):
        mode, row, reason = routes[index % len(routes)]
        identifier = row["id"]
        experiment = _experiment(
            mode,
            row,
            rows.get(row.get("parent"), {}),
            baseline,
            parents[identifier],
            recent,
            offset[identifier],
            champion,
        )
        offset[identifier] += 1
        assigned.append(
            {
                "slot": index + 1,
                "mode": mode,
                "parent_id": identifier,
                "reason_codes": [reason],
                "experiment": experiment,
            }
        )

    primary = assigned[0]
    autonomy = {
        "version": 1,
        "mode": primary["mode"],
        "parent_id": primary["parent_id"],
        "reason_codes": primary["reason_codes"],
        "remaining": {"rounds": remaining["rounds"], "slots": remaining["slots"]},
        "evidence": {
            "attempt_ids": list(
                dict.fromkeys(
                    [
                        *(row["id"] for row in recent),
                        *(
                            row["parent_id"]
                            for row in assigned
                            if row["parent_id"] != "original"
                        ),
                    ]
                )
            ),
            "exact_anchor": anchor["id"],
            "lowest_cost_pass": best["id"],
            "lock_candidate": champion["id"],
            "recent_rejected_or_duplicate": blocked,
            "recent_attempt_count": len(recent),
        },
        "slots": assigned,
    }
    instructions = (
        "Use plan.autonomy.slots in order as the assigned development experiments. "
        "The frozen planner's plan.slots and recommended_parents remain recorded as its "
        "original recommendations; autonomy supplies the current slot objectives and "
        "parent recommendations. Follow the frozen graph language, evaluation rules, "
        "budget and selection. Study declared paths and measured interventions separately; "
        "a connected port does not by itself prove signal influence. Explain the original "
        "mechanism, your new mechanism, predicted component savings, preserved invariants, "
        "and a specific falsifier using development evidence. Use plan.development_memory "
        "to recognize repeated failures, exact duplicates and previously measured trade-offs. "
        "For a revisit, name the changed mechanism or the discriminating evidence. Treat "
        "operator contracts according to their scope. Extra slots on the same route require "
        "distinct hypotheses. You may redesign the entire graph or use supported edits. Never use "
        "unknown or unseen measurements as evidence. Return exactly the requested number "
        "of proposals in response_schema order."
    )
    planner_instructions = plan.get("model_instructions")
    if not isinstance(planner_instructions, str):
        planner_instructions = plan.get("instructions", "")
    if planner_instructions:
        instructions = planner_instructions + "\n\n" + instructions
    enhanced = {
        **plan,
        "autonomy": autonomy,
        "model_instructions": instructions,
        "development_memory": development_memory(context),
    }
    contracts = operator_contracts(context)
    if contracts is not None:
        enhanced["operator_contracts"] = contracts
    if "operator_contracts" in context["objective"]:
        objective = {
            key: value
            for key, value in context["objective"].items()
            if key != "operator_contracts"
        }
        context = {**context, "objective": objective}
    return {**request, "plan": enhanced, "context": context}
