"""Select the next development experiment from a frozen Engine request."""

from collections import Counter, defaultdict
from math import isfinite

from ispopt.explore.planner import _components, _cost, _exact, _passes
from ispopt.explore.planner import _resource_delta

from .hypothesis import FAMILIES, TERMS
from .learning import _symbol, development_memory, operator_contracts


TASKS = {
    "anchor": "Find a lower-cost sample-exact anchor. Derive equality over legal input and IQ ranges before claiming it, and test arithmetic and boundary extremes.",
    "repair_quality": "Start from the failed measured candidate and isolate one mechanism that plausibly explains its failed gate. Preserve the targeted savings while correcting that mechanism.",
    "repair_structure": "Repair the localized graph or evaluator constraint while keeping the proposed mechanism testable. Check the changed path, types, bounds and effective consumers before submitting.",
    "pivot": "Change the causal mechanism behind the recent rejected or repeated proposals. Select a different active dependency or a genuinely different way to realize it.",
    "innovate": "Design a genuinely different mechanism on the active output path. Use the graph, operands, consumers and measured interventions to explain the original behavior and how your redesign preserves it.",
    "converge": "Advance the passing frontier with one measurable change and a low dependency on further repair. Protect the weakest measured gate and validate the cost change.",
}
FAILURES = {"duplicate", "invalid", "error", "quality_failed"}
_DIRECTION_COMPONENTS = {
    "cache": "memory",
    "fusion": "logic",
    "arithmetic": "logic",
    "precision": "memory",
    "representation": "memory",
    "sampling": "traffic",
    "temporal": "traffic",
    "topology": "total",
    "recomputation": "memory",
}
_EDIT_FIELDS = {
    "body",
    "bits",
    "inputs",
    "ports",
    "kind",
    "level",
    "signed",
    "storage",
    "t",
}


def _prior_rows(context):
    current = context.get("round")
    if type(current) is not int:
        return context["history"]
    return [
        row
        for row in context["history"]
        if type(row.get("round")) is int and 0 < row["round"] < current
    ]


def _edit_pattern(row):
    delta = row.get("graph_delta") or {}
    changed = delta.get("changed_nodes") or {}
    footprint = tuple(
        (name, tuple(sorted(field for field in fields if field in _EDIT_FIELDS)))
        for name, fields in sorted(changed.items())
        if any(field in _EDIT_FIELDS for field in fields)
    )
    added = tuple(sorted(delta.get("added", [])))
    removed = tuple(sorted(delta.get("removed", [])))
    return (footprint, added, removed, delta.get("output_changed") is True)


def _sign(value):
    if type(value) in (int, float) and isfinite(value):
        return (value > 0) - (value < 0)
    return None


def _coverage(history, baseline, recent, *, current_round):
    if type(current_round) is not int or current_round <= 1:
        return None
    baseline_cost = _cost(baseline)
    by_id = {"original": baseline, **{row["id"]: row for row in history}}
    best_by_lane = {}
    evidence = defaultdict(Counter)
    family_history, pattern_history = defaultdict(list), defaultdict(list)
    recent_ids = {row["id"] for row in recent}
    for row in history:
        cost = _cost(row)
        passes = _passes(row)
        exact = _exact(row)
        leader = best_by_lane.get(exact, baseline_cost)
        parent = _cost(by_id.get(row.get("parent"), {}))
        if passes and (leader is None or cost < leader):
            best_by_lane[exact] = cost
        design = row.get("designEvidence")
        if not isinstance(design, dict) or (
            design.get("scope") != "development_actual_parent"
            or type(design.get("version")) is not int
            or design["version"] != 1
            or design.get("structure_family") not in FAMILIES
        ):
            continue
        family = design["structure_family"]
        verdict = design.get("falsifier_result") or {}
        prediction = design.get("expected_delta") or {}
        actual = design.get("observed_delta") or {}
        if not all(isinstance(item, dict) for item in (verdict, prediction, actual)):
            continue
        contribution = (
            passes
            and leader is not None
            and cost < leader
            and (
                cost < parent
                if parent is not None
                else _sign(actual.get("total")) == -1
            )
        )
        counters = evidence[family]
        counters["attempted"] += 1
        counters["measured"] += int(cost is not None)
        counters["passed"] += int(passes)
        counters["contributions"] += int(contribution)
        falsified = verdict.get("status") == "falsified"
        counters["falsified"] += int(falsified)
        signs = [
            (_sign(prediction.get(term)), _sign(actual.get(term))) for term in TERMS
        ]
        direction_error = any(
            a is not None and b is not None and a != b for a, b in signs
        )
        counters["direction_errors"] += int(direction_error)
        if row["id"] in recent_ids:
            stagnant = not contribution and (
                cost is not None or falsified or direction_error
            )
            trial = (row["round"], stagnant)
            if family != "other":
                family_history[family].append(trial)
            pattern = _edit_pattern(row)
            if any(pattern):
                pattern_history[pattern].append(trial)
    if not evidence:
        return None

    def repeated(trials):
        per_round = {}
        for number, stagnant in trials:
            per_round[number] = per_round.get(number, True) and stagnant
        outcomes = list(per_round.values())
        return len(outcomes) >= 2 and all(outcomes[-2:])

    stalled_families = sorted(
        family for family, trials in family_history.items() if repeated(trials)
    )
    stalled_patterns = [
        pattern for pattern, trials in pattern_history.items() if repeated(trials)
    ]
    nodes = {
        name
        for edits, added, removed, _ in stalled_patterns
        for name in (*[name for name, _ in edits], *added, *removed)
    }
    coverage = {
        "basis": "earlier_completed_development_designs",
        "families": {
            family: dict(counters) for family, counters in sorted(evidence.items())
        },
        "recent_stalled_families": stalled_families,
        "recent_stalled_edit_patterns": len(stalled_patterns),
    }
    return coverage, nodes


def _planner_hotspots(plan):
    evidence = plan.get("evidence") or {}
    rows = [
        evidence.get("baseline_measurements"),
        *evidence.get("selected_history", []),
    ]
    return {
        row["id"]: row["resource_hotspots"]
        for row in rows
        if isinstance(row, dict)
        and "id" in row
        and isinstance(row.get("resource_hotspots"), dict)
    }


def _direction(
    experiment, parent, coverage, stalled_nodes, used_families, used_nodes, hotspots
):
    components = _components(parent)
    families = coverage["families"]
    avoid = coverage["recent_stalled_families"]
    family = min(
        (name for name in _DIRECTION_COMPONENTS if name not in used_families),
        key=lambda name: (
            name in avoid,
            families.get(name, {}).get("measured", 0),
            families.get(name, {}).get("attempted", 0),
            _DIRECTION_COMPONENTS[name] not in components,
            _DIRECTION_COMPONENTS[name] in used_families.values(),
            -components.get(_DIRECTION_COMPONENTS[name], 0),
            name,
        ),
    )
    target = _DIRECTION_COMPONENTS[family]
    component = target if target in components else "total"
    used_families[family] = component
    active = [node for node in experiment["path"]["focus_nodes"] if _symbol(node["id"])]
    hotspot_type = "caches" if target == "memory" else "stages"
    hotspot_field = (
        "replicated_bits" if target == "memory" else "weighted_logic_per_lane"
    )
    measured = (
        {
            item["node"]: item[hotspot_field]
            for item in hotspots.get(hotspot_type, [])[:3]
            if isinstance(item, dict)
            and _symbol(item.get("node"))
            and _sign(item.get(hotspot_field)) is not None
        }
        if target in ("logic", "memory")
        else {}
    )

    def rank(node):
        identifier = node["id"]
        return (
            identifier in used_nodes,
            identifier in stalled_nodes,
            -measured.get(identifier, 0),
            -len(node["consumers"]),
            identifier,
        )

    target_node = min(active, key=rank, default=None)
    if target_node:
        used_nodes.add(target_node["id"])
    return {
        "family_hint": family,
        "focus_component": component,
        "focus_node": target_node["id"] if target_node else None,
        "basis": "diversify_development_evidence",
        "focus_basis": (
            "measured_resource_hotspot"
            if target_node and target_node["id"] in measured
            else "declared_output_ancestry"
        ),
        "falsifier": {"metric": f"{component}_delta", "op": "ge", "threshold": 0},
    }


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
    history = _prior_rows(context)
    visible = {row["id"] for row in history}
    parents = {
        "original": baseline,
        **{
            row["id"]: row
            for row in context["parents"]
            if type(context.get("round")) is not int or row["id"] in visible
        },
    }
    rows = {**parents, **{row["id"]: row for row in history}}
    available = [row for row in history if row["id"] in parents]
    slots = request["slots"]
    remaining = context["remaining"]
    recent = history[-max(2, slots * 2) :]
    learning = _coverage(history, baseline, recent, current_round=context.get("round"))
    rotate = bool(
        learning
        and (
            learning[0]["recent_stalled_families"]
            or learning[0]["recent_stalled_edit_patterns"]
        )
    )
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

    research = plan.get("research") or {}
    question = research.get("controlled_test")
    inquiry = research.get("next_inquiry")
    if inquiry and (
        slots < 2
        or question
        or inquiry["basis_id"] not in parents
        or ("other_id" in inquiry and inquiry["other_id"] not in parents)
    ):
        inquiry = None
    if question and question["parent_id"] in parents and slots >= 2:
        # One diagnostic slot at most. Preserve an independent improvement
        # route, even when the failed program appears implausibly cheap.
        keep = (
            ("anchor", anchor, "protect_sample_exact_frontier")
            if exact_preferred
            else ("converge", champion, "last_available_batch")
            if narrowing and champion["id"] != "original"
            else ("innovate", best, "unexplored_output_mechanism")
        )
        routes = [
            keep,
            (
                "repair_quality",
                parents[question["parent_id"]],
                "parameter_binding_test",
            ),
        ] + [
            route
            for route in routes
            if route != keep and route[1]["id"] != question["parent_id"]
        ]
    elif inquiry:
        keep = (
            ("anchor", anchor, "protect_sample_exact_frontier")
            if exact_preferred
            else ("innovate", best, "unexplored_output_mechanism")
        )
        retry = inquiry["kind"] == "retry_implementation"
        routes = [
            keep,
            (
                "repair_structure" if retry else "innovate",
                parents[inquiry["basis_id"]],
                inquiry["kind"],
            ),
            *[
                route
                for route in routes
                if route != keep and route[0] != "repair_structure"
            ],
        ]

    assigned = []
    # Reserve a single-slot batch for the normal improvement route. A larger
    # batch can include a single matched diagnostic alongside another design.
    research_questions = set() if slots > 1 and not inquiry else {"isolate_schedule"}
    offset = Counter()
    used_families, used_nodes = {}, set()
    hotspots = _planner_hotspots(plan) if rotate else {}
    for index in range(slots):
        route = routes[index % len(routes)]
        if index > 1 and route[2] in (
            "parameter_binding_test",
            "retry_implementation",
            "combine_inquiries",
        ):
            route = routes[0]
        mode, row, reason = route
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
        reasons = [reason]
        if reason == "parameter_binding_test":
            reasons.append("joint_response_loss")
            experiment.update(
                task=(
                    "Isolate the binding from plan.research.controlled_test on its "
                    "actual failed parent. Restore only the indicated field. State why "
                    "this differs from a broken data path and predict the responses. "
                    "Recheck total cost against the passing cost_target."
                ),
                falsifier=(
                    "A measured response remaining below its stated lower bound "
                    "refutes the joint-recovery prediction. Missing data are inconclusive."
                ),
                focus_component=None,
            )
            experiment["avoid_attempts"] = [
                item for item in experiment["avoid_attempts"] if item != identifier
            ]
        elif inquiry and reason == inquiry["kind"]:
            experiment.update(
                research_question=inquiry,
                task=inquiry["test"],
                focus_component=None,
                structure_failure=inquiry.get("failure"),
            )
            if failed_id := inquiry.get("failed_attempt"):
                experiment["avoid_attempts"] = [
                    item for item in experiment["avoid_attempts"] if item != failed_id
                ]
        elif research:
            from .research import experiment_question

            experiment["research_question"] = experiment_question(
                mode,
                parents[identifier],
                context["objective"],
                research,
                stalled=learning[0]["recent_stalled_families"] if learning else (),
                assigned=research_questions,
            )
            research_questions.add(experiment["research_question"]["kind"])
            if (
                mode in ("innovate", "pivot", "anchor")
                and experiment["research_question"]["kind"] != "isolate_schedule"
                and research.get("challenges")
            ):
                # Questions describe the original, even if a prior implementation
                # is now the executable parent. Never assume the same path survives.
                options = research["challenges"]
                source = [
                    i
                    for i, item in enumerate(options)
                    if item["kind"] == "challenge_dependency"
                ]
                use_behavior = (
                    mode in ("innovate", "pivot")
                    and options[0]["kind"] == "behavior_first"
                    and "behavior_first" not in research_questions
                )
                key = 0 if use_behavior or not source else source[index % len(source)]
                research_questions.add(options[key]["kind"])
                experiment["challenge_index"] = key
                experiment["task"] += (
                    f" Address plan.research.challenges[{key}] in this same proposal. "
                    "If the path survives in your parent, try to refute the strongest "
                    "simplifying assumption. Do not spend a second slot on it."
                )
                if use_behavior and source:
                    experiment["source_check_index"] = source[-1]
                    experiment["task"] += (
                        f" After deriving the rule, use challenges[{source[-1]}] "
                        "as a source cross-check if it addresses the same behavior."
                    )
        if (
            rotate
            and mode in ("innovate", "pivot")
            and experiment.get("research_question", {}).get("kind")
            not in ("isolate_schedule", "compress_branch_state", "combine_inquiries")
        ):
            experiment["direction"] = _direction(
                experiment,
                parents[identifier],
                learning[0],
                learning[1],
                used_families,
                used_nodes,
                hotspots.get(identifier, {}),
            )
            reasons.append("stalled_structure_diversification")
        assigned.append(
            {
                "slot": index + 1,
                "mode": mode,
                "parent_id": identifier,
                "reason_codes": reasons,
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
    if learning:
        autonomy["family_coverage"] = learning[0]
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
    if rotate:
        instructions += (
            " For each direction hint, use the parent-relative development falsifier "
            "to make a distinct test. A different mechanism is valid when it states "
            "a distinct measurable hypothesis and preserves the frozen gates."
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
