"""Opt-in, evidence-driven experiments for an ISP development prefix.

This planner can nominate earlier graphs for inspection. Only the engine resolves
those identifiers. All advice is computed before the next proposal is requested.
"""

from collections import Counter

from ispopt.explore.engine import MAX_PARENT_CONTEXT, fingerprint
from ispopt.explore.planner import _cost, _exact, _passes, plan as released_plan

from .challenges import challenge_set, source_analysis_available
from .contrasts import contrast_evidence
from .factorial import schedule_study
from .model_context import _number, _obj, _public_name, _token
from .parameter_flow import parameter_flow
from .research_agenda import INSTRUCTIONS, agenda, graph_ids
from .source_math import source_math


def _prefix(context):
    number = context["round"]
    rows = [
        row
        for row in context["history"]
        if type(row.get("round")) is int and 0 < row["round"] < number
    ]
    known = {row["id"] for row in rows}
    return {
        **context,
        "history": rows,
        "parents": [row for row in context["parents"] if row["id"] in known],
    }


def _signals(row):
    return _obj(
        _obj(
            _obj(_obj(row.get("evaluation")).get("diagnostics")).get("fixed_probes")
        ).get("interventions")
    )


def _losses(row, baseline, limits):
    """A missing lower-bound observation is never treated as zero response."""
    observed, reference = _signals(row), _signals(baseline)
    return [
        {
            "measure": key,
            "limit": limit,
            "direction": "min",
            "original": reference[key],
            "observed": observed[key],
        }
        for key, limit in sorted(limits.items())
        if _token(key)
        and _public_name(key)
        and "_min_" in key
        and _number(limit)
        and limit > 0
        and _number(reference.get(key))
        and reference[key] >= limit
        and _number(observed.get(key))
        and observed[key] == 0
    ][:6]


def _failures(context):
    """Inspect a common lost response even if many output gates failed together."""
    rows, baseline = context["history"], context["baseline"]
    limits = _obj(context["objective"].get("external_probe_limits"))
    best = min((_cost(row) for row in [baseline, *rows] if _passes(row)), default=None)
    tried = {row.get("parent") for row in rows}
    suspects = []
    if best is None or not limits:
        return []
    for row in rows:
        if (
            row.get("category") != "quality_failed"
            or row.get("status") != "scored"
            or row["id"] in tried
            or _cost(row) is None
            or _cost(row) >= best
        ):
            continue
        losses = _losses(row, baseline, limits)
        if len(losses) > 1:
            suspects.append((row, losses))
    return sorted(
        suspects,
        key=lambda pair: (
            -len(pair[1]),
            -pair[0]["round"],
            _cost(pair[0]),
            pair[0]["id"],
        ),
    )


def _candidate_graphs(context):
    rows = context["history"]
    valid = [r for r in rows if r.get("status") == "scored" and _passes(r)]
    exact = [r for r in valid if _exact(r)]
    previous = {row["id"] for row in rows if row.get("status") in ("scored", "error")}
    if "available_graph_ids" in context:
        previous.intersection_update(context["available_graph_ids"])
    chosen = []

    def add(identifier):
        if identifier in previous and identifier not in chosen:
            chosen.append(identifier)

    for lane in (exact, valid):
        if lane:
            best = min(
                lane,
                key=lambda row: (
                    _cost(row),
                    row["evaluation"].get("error", {}).get("mae", float("inf")),
                    row["id"],
                ),
            )
            add(best["id"])
    failures = _failures(context)
    if failures:
        failed = failures[0][0]
        add(failed["id"])
        add(failed.get("parent"))
    _, action = agenda(context)
    for identifier in graph_ids(action):
        add(identifier)
    # A graph-bearing child of a failed parent is a potentially informative
    # test. Keep both programs if possible, including an unsuccessful repair.
    failed_ids = {r["id"] for r in rows if r.get("category") == "quality_failed"}
    for row in reversed(rows):
        if row.get("parent") in failed_ids and row.get("status") == "scored":
            add(row["parent"])
            add(row["id"])
            break
    for row in context["parents"]:
        add(row["id"])
    for row in reversed(rows):
        add(row["id"])
    return chosen[:MAX_PARENT_CONTEXT]


def _question(context, controls):
    graphs = {row["id"]: row["graph"] for row in context["parents"]}
    graphs["original"] = context["baseline"]["graph"]
    for row, losses in _failures(context):
        identifier, parent = row["id"], row.get("parent")
        if identifier not in graphs:
            continue
        # A missing parent is not interchangeable with the original. A fusion
        # hypothesis needs both actual graphs, including explicit bindings.
        matches = parameter_flow(graphs.get(parent), graphs[identifier])
        if len(matches) != 1:
            continue
        binding = matches[0]
        # Do not buy the same local test twice just because a sibling changed
        # the storage schedule elsewhere. This is a routing preference only.
        if any(
            check["control"] == "binding_only"
            and check["reference_id"] == parent
            and check["binding"] == binding
            and [r["measure"] for r in check["responses"]]
            == [r["measure"] for r in losses]
            and _target(graphs[check["parent_id"]], binding)
            == _target(graphs[identifier], binding)
            for check in controls
        ):
            continue
        return {
            "kind": "parameter_binding_test",
            "scope": "development_hypothesis",
            "parent_id": identifier,
            "reference_id": parent,
            "binding": binding,
            "response_losses": losses,
            "control": "Keep topology, source bodies, all other bindings, and storage fixed.",
            "prediction": (
                "If the moved expression lost its parameter, restoring only its source "
                "binding should bring every listed response back to its lower bound."
            ),
            "alternative": (
                "If the controlled edit misses a bound, inspect the altered input path, "
                "alignment and gating logic. A multi-edit child cannot isolate this binding."
            ),
            "cost_test": (
                "Recompute the whole proxy against a passing reference. A path with "
                "lost responses may look cheap merely because its computation vanished."
            ),
        }
    return None


def _target(graph, binding):
    return next(node for node in graph["nodes"] if node["id"] == binding["target_node"])


def _junctions(graph, objective):
    """Find first joins of declared input streams without guessing their meaning."""
    frames = _obj(objective.get("graph")).get("input_frames")
    if not isinstance(frames, list) or not 2 <= len(frames) <= 16:
        return []
    if any(not _token(name) or not _public_name(name) for name in frames):
        return []
    nodes = _obj(graph).get("nodes")
    if not isinstance(nodes, list) or len(nodes) > 256:
        return []
    origin = {name: {name} for name in frames}
    depth, paths, joins = {}, {}, []
    for node in nodes:
        node = _obj(node)
        name, inputs = node.get("id"), node.get("inputs", [])
        if (
            not _token(name)
            or not _public_name(name)
            or name in origin
            or not isinstance(inputs, list)
            or len(inputs) > 128
        ):
            return []
        sources = []
        for port in inputs:
            if isinstance(port, dict) and "coord" in port and "source" not in port:
                continue
            source = port if isinstance(port, str) else _obj(port).get("source")
            if not isinstance(source, str) or source not in origin:
                return []
            if source not in sources:
                sources.append(source)
        paths[name] = sources
        origin[name] = set().union(*(origin[key] for key in sources))
        if len(origin[name]) > 1 and all(
            len(origin[key]) < len(origin[name]) for key in sources
        ):
            joins.append(
                {
                    "node": name,
                    "streams": sorted(origin[name]),
                    "source_groups": [
                        {"node": key, "streams": sorted(origin[key])}
                        for key in sources
                        if origin[key]
                    ][:6],
                    "source_count": len(sources),
                }
            )
    out = graph.get("output")
    if not isinstance(out, str) or out not in paths:
        return []
    depth[out] = 0
    for name in reversed(paths):
        if name in depth:
            for key in paths[name]:
                depth[key] = min(depth.get(key, len(paths) + 1), depth[name] + 1)
    return sorted(
        (row for row in joins if row["node"] in depth),
        key=lambda row: (depth[row["node"]], row["node"]),
    )[:3]


def _controls(context):
    """Summarize observed changes for one-field tests, never infer compliance."""
    graphs = {row["id"]: row["graph"] for row in context["parents"]}
    known = {r["id"]: r for r in context["history"]}
    baseline = context["baseline"]
    graphs["original"] = baseline["graph"]
    limits = _obj(context["objective"].get("external_probe_limits"))
    results = []
    for child in reversed(context["history"]):
        parent = known.get(child.get("parent"))
        if (
            not parent
            or parent["round"] >= child["round"]
            or parent.get("category") != "quality_failed"
            or child.get("status") != "scored"
        ):
            continue
        losses = _losses(parent, baseline, limits)
        if len(losses) < 2:
            continue
        readings = _signals(child)
        outcomes = []
        for gate in losses:
            value = readings.get(gate["measure"])
            status = "unmeasured"
            if _number(value):
                status = "restored" if value >= gate["limit"] else "still_below"
            outcomes.append(
                {
                    "measure": gate["measure"],
                    "limit": gate["limit"],
                    "reading": value if _number(value) else None,
                    "status": status,
                }
            )
        control = "unverified"
        parent_graph = graphs.get(parent["id"])
        child_graph = graphs.get(child["id"])
        matches = parameter_flow(graphs.get(parent.get("parent")), parent_graph)
        if child_graph and len(matches) == 1:
            binding = matches[0]
            restored = {
                **parent_graph,
                "nodes": [
                    {**node, "t": binding["reference_value"]}
                    if node.get("id") == binding["target_node"]
                    else node
                    for node in parent_graph["nodes"]
                ],
            }
            control = (
                "binding_only"
                if fingerprint(restored) == fingerprint(child_graph)
                else "not_binding_only"
            )
        statuses = Counter(row["status"] for row in outcomes)
        verdict = "inconclusive"
        if control == "binding_only":
            if statuses["still_below"]:
                verdict = "prediction_failed"
            elif not statuses["unmeasured"]:
                verdict = "responses_restored_on_development"
        results.append(
            {
                "parent_id": parent["id"],
                "child_id": child["id"],
                "reference_id": parent.get("parent"),
                "binding": matches[0] if len(matches) == 1 else None,
                "scope": "retrospective_control_check",
                "control": control,
                "verdict": verdict,
                "responses": outcomes,
                "all_development_gates_pass": _passes(child),
                "proxy_cost": _cost(child),
            }
        )
        if len(results) == 2:
            break
    return results


class ResearchPlanner:
    """Keep the published strategy intact and add a separately frozen variant."""

    study_information = True

    def select_graphs(self, context):
        return _candidate_graphs(_prefix(context))

    def __call__(self, context):
        context = _prefix(context)
        proposal = released_plan(context)
        baseline = context["baseline"]
        graph, objective = baseline["graph"], context["objective"]
        controls = _controls(context)
        question = _question(context, controls)
        schedule = schedule_study(context)
        inquiries, action = agenda(context)
        available = {row["id"] for row in context["parents"]}
        if (
            question
            or len(proposal["slots"]) < 2
            or not set(graph_ids(action)) <= available
        ):
            action = None
        diagnosis = proposal["diagnosis"]
        selected = [diagnosis["best_exact"], diagnosis["lowest_cost_pass"]]
        if question is not None:
            selected.extend((question["parent_id"], question["reference_id"]))
        elif action:
            selected.extend(graph_ids(action))
        elif schedule and (control := schedule.get("next_control")):
            selected.extend((control["parent_id"], control["schedule_from_id"]))
        proposal["recommended_parents"] = list(
            dict.fromkeys(
                [
                    *selected,
                    *proposal["recommended_parents"],
                    *(row["id"] for row in context["parents"]),
                ]
            )
        )
        arithmetic = source_math(graph, objective)
        proposal["research"] = {
            "version": 1,
            "scope": "prior_completed_development",
            "source_math": arithmetic,
            "source_analysis_available": source_analysis_available(),
            "challenges": challenge_set(
                graph, objective, arithmetic, round_number=context["round"]
            ),
            "inquiry_graph": inquiries,
            "next_inquiry": action,
            "declared_stream_joins": _junctions(graph, objective),
            "contrasts": contrast_evidence(context),
            "controlled_test": question,
            "previous_controls": controls,
        }
        if schedule is not None:
            proposal["research"]["schedule_study"] = schedule
        study = _obj(_obj(baseline.get("evaluation")).get("diagnostics")).get(
            "information_study"
        )
        if study is not None:
            proposal["research"]["information_study"] = study
        proposal["instructions"] += (
            "\nUse plan.research as scoped evidence. Derive what information must survive "
            "on a path before proposing a cheaper representation. Distinguish a mere "
            "schedule change from a new algorithm. A response under intervention is "
            "evidence only for the measured conditions. Keep a competing explanation "
            "and identify a reading that would distinguish it. No extra evaluations."
        )
        proposal["instructions"] += "\n" + INSTRUCTIONS
        if question and len(proposal["slots"]) > 1:
            slot = proposal["slots"][1]
            slot.update(
                parent=question["parent_id"],
                lane="repair",
                focus_component=None,
                objective="Test only the binding in plan.research.controlled_test.",
                reason="Several required responses vanished together after a parameterized fusion.",
                avoid_repeated_gates=[],
            )
        elif action:
            retry = action["kind"] == "retry_implementation"
            proposal["slots"][1].update(
                parent=action["basis_id"],
                lane="repair" if retry else "structural",
                focus_component=None,
                objective=action["test"],
                reason=action["kind"],
                avoid_repeated_gates=[],
            )
        return proposal


plan = ResearchPlanner()


def _interface_question(study):
    """Ask for a computable encoding only if a sample contraction is witnessed."""
    options = study.get("state_interfaces", {})
    for track in ("exact", "bounded"):
        for index, cut in enumerate(options.get(track, [])):
            upper = cut["coloring_upper_bound"]
            if upper >= cut["distinct_states"]:
                continue
            lower = cut["clique_lower_bound"]
            ordered = cut["interval_state_minimum"]
            test = (
                "Derive g(h(X),Y) from the original source. X is encoded upstream "
                "without seeing Y. Only h(X) and Y reach the downstream calculation. "
                "Trace these original signals to real ports in this parent or explain "
                "why the cut cannot be realized. Derive a rule, never a table fitted "
                "to the rows. Account for producing h, storing it, reconstructing the "
                "output and any change in recomputation or throughput. "
            )
            if ordered is not None and ordered > upper:
                test += (
                    "Contiguous bins need more states than a general encoding here. "
                    "Look for a non-monotone invariant in the source. "
                )
            test += (
                "Seek an unseen collision at fixed Y and equal code, especially at "
                "phase and motion boundaries. A target gap above twice the allowed "
                "error refutes this rule. The bounds apply only to the original "
                "trace and do not certify a cheap implementation or quality."
            )
            return {
                "kind": "compress_branch_state",
                "scope": "original_development_trace",
                "track": track,
                "interface_index": index,
                "encoded_signals": [study["columns"][i] for i in cut["encoded"]],
                "retained_signals": [study["columns"][i] for i in cut["retained"]],
                "max_error": cut["max_error"],
                "state_bounds": [lower, upper],
                "interval_state_minimum": ordered,
                "test": test,
            }
    return None


def experiment_question(mode, parent, objective, research, *, stalled=(), assigned=()):
    """Bind the next question to the supplied program, not a template library."""
    question = {"basis_id": parent["id"]}
    evidence = research["contrasts"]
    study = research.get("information_study") or {}
    schedule = research.get("schedule_study") or {}
    control = schedule.get("next_control")
    if (
        mode == "innovate"
        and "isolate_schedule" not in assigned
        and control
        and control["parent_id"] == parent["id"]
        and not research.get("controlled_test")
    ):
        return {
            **question,
            "kind": "isolate_schedule",
            **control,
            "test": (
                "Use only the declared storage choices from schedule_from_id on "
                "the given parent. Keep code, parameters, topology, widths and "
                "ports fixed. Verify the resulting graph is legal and novel. A "
                "different computation or failing output cannot isolate storage. "
                "Compare both matched costs, timing and memory after measurement. "
                "If infeasible, explain the coupling and propose a different "
                "mechanism within this same slot."
            ),
        }
    if mode == "repair_quality":
        target = next(
            (
                item
                for item in evidence["retest_priorities"]
                if item["failure_id"] == parent["id"]
            ),
            None,
        )
        if target:
            return {
                **question,
                "kind": "isolate_failed_gate",
                "gate": target["gate"],
                "evidence_id": target["evidence_id"],
                "test": (
                    "Hold unrelated edits fixed. Distinguish a local numerical change "
                    "from a sampling or alignment error at this gate. A new peak "
                    "location is not a remeasurement of the previous pixel."
                ),
            }
    if mode == "anchor" and parent["id"] == "original":
        kernels = research["source_math"].get("items", [])
        if kernels:
            kernel = kernels[0]
            return {
                **question,
                "kind": "integer_identity",
                "node": kernel["node"],
                "source_math_index": 0,
                "test": (
                    "Check the factorization or repeated tap weights algebraically. "
                    "If the stages are already separated, do not claim that as a new "
                    "saving. Derive a distinct realization and keep the full-precision "
                    "accumulator, normalization point, boundary and phase behavior. "
                    "Account for any extra buffer or recomputation."
                ),
            }
    if mode == "anchor" and study.get("status") == "observed":
        # Do not give two slots the same assignment. The innovation lane
        # owns the encoding question. An exact lane can stress its assumptions.
        if conflict := study["exact"]["conflict"]:
            return {
                **question,
                "kind": "preserve_distinction",
                "indistinguishable_signals": [
                    study["columns"][i] for i in conflict["columns"]
                ],
                "distinguishing_signals": [
                    study["columns"][i] for i in conflict["distinguishing_columns"]
                ],
                "output_gap": conflict["output_gap"],
                "test": (
                    "These original observations collide. Keep enough information "
                    "to distinguish them while deriving an exact computation. If no "
                    "recorded signal distinguishes them, trace additional context in "
                    "the source. Do not assume the listed alternatives suffice."
                ),
            }
    if mode in ("innovate", "pivot"):
        joins = _junctions(parent.get("graph"), objective)
        if study.get("status") == "observed":
            if (
                "compress_branch_state" not in assigned
                and "representation" not in stalled
                and (interface := _interface_question(study))
            ):
                return {**question, **interface}
            return {
                **question,
                "kind": "test_signal_subset",
                "declared_join": joins[0] if joins else None,
                "test": (
                    "Use plan.research.information_study on the ORIGINAL development "
                    "trace. Column indexes are zero-based. A conflict rules out a "
                    "deterministic output from those columns alone at the stated "
                    "maximum error. Preserve distinguishing information or derive a "
                    "new compact statistic. Minimal subsets with mostly singleton "
                    "buckets are weak evidence. Do not fit a lookup table to samples. "
                    "State what will break your representation outside these rows."
                ),
            }
        if joins:
            focus = min(
                joins,
                key=lambda item: sum(
                    any(
                        loc["node"] == item["node"]
                        for loc in row["graph_change"]["locations"]
                    )
                    for row in evidence["parent_transitions"]
                ),
            )
            return {
                **question,
                "kind": "sufficient_information",
                "declared_join": focus,
                "test": (
                    "Trace what each input contributes to the output. Invent a cheaper "
                    "state, decomposition or decision rule. Try to find two admissible "
                    "input neighborhoods with the same proposed state but distinct "
                    "required outputs. Such a collision refutes exact sufficiency. "
                    "Explain how to distinguish the competing mechanisms using the "
                    "frozen development probes. A declared edge alone proves no effect."
                ),
            }
    if mode == "repair_structure":
        return {
            **question,
            "kind": "repair_legality",
            "test": "Separate the reported legality fault from the algorithmic hypothesis. Preserve the intended computation and test the repaired structure.",
        }
    return {
        **question,
        "kind": "isolate_mechanism",
        "test": (
            "Identify one resource bottleneck in this parent. Derive a different way "
            "to compute the required function and a competing explanation for its cost. "
            "State what would change if only the schedule changed. Keep unrelated "
            "choices stable where possible and report inseparable changes as a bundle."
        ),
    }
