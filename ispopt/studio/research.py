"""Render-safe retrospective views of recorded development evidence."""

from collections import defaultdict

from ispopt.workflow.contrasts import (
    _gate_description,
    _gate_readings,
    _parent_transition,
    _priorities,
    _slack,
    contrast_evidence,
)
from ispopt.workflow.factorial import retrospective_schedule_study
from ispopt.workflow.inquiry import inquiry_graph
from ispopt.workflow.model_context import (
    _ATTEMPT,
    _MEASURES,
    _PROBES,
    _SCOPES,
    _match,
    _number,
    _signal_study,
    model_state,
)
from ispopt.workflow.parameter_flow import parameter_flow
from ispopt.workflow.research import _losses
from ispopt.workflow.source_math import source_math

_LEDGER_ROW_FIELDS = (
    "id",
    "parent",
    "round",
    "slot",
    "status",
    "category",
    "graph",
    "hash",
    "graph_delta",
    "evaluation",
)
_PUBLIC_PROBE_MEASURES = {
    "output_max_delta",
    "static_reference_min_response",
    "moving_patch_min_low_response",
    "moving_patch_max_retention",
    "flash_max_response",
    "coarse_intervention_min_changed_pixels",
    *(f"probe.{probe}.output_max_delta" for probe in _PROBES),
}
_MAX_SIBLING_CARDS = 8
_INFORMATION_LIMITATIONS = (
    "supplied_development_trace_only",
    "singleton_buckets_do_not_test_conflicts",
    "population_quality_and_equivalence_unverified",
    "realization_and_cost_unmeasured",
)


def _obj(value):
    return value if isinstance(value, dict) else {}


def _items(value):
    return value if isinstance(value, list) else []


def _development(state):
    # Each completed turn optionally specifies its exact attempt IDs. The
    # pending turn and acceptance metadata never participate in this view.
    completed = {}
    for turn in map(_obj, _items(state.get("rounds"))):
        number = turn.get("round")
        if type(number) is int and 1 <= number <= 20:
            ids = turn.get("attempts")
            completed[number] = (
                {key for key in ids if _match(_ATTEMPT, key)}
                if isinstance(ids, list)
                else None
            )

    def take(row):
        return {field: row[field] for field in _LEDGER_ROW_FIELDS if field in row}

    completed_attempts = []
    attempts = {}
    for row in map(_obj, _items(state.get("attempts"))):
        key, when = row.get("id"), row.get("round")
        if (
            not _match(_ATTEMPT, key)
            or key == "original"
            or type(when) is not int
            or when not in completed
            or row.get("status") == "reserved"
            or (completed[when] is not None and key not in completed[when])
        ):
            continue
        completed_attempts.append(row)
        attempts.setdefault(key, row)
    ordered_attempts = sorted(
        attempts.values(),
        key=lambda row: (
            row["round"],
            slot if _number(slot := row.get("slot")) else 0,
            row["id"],
        ),
    )
    baseline = take(_obj(state.get("baseline")))
    baseline["id"] = "original"
    projected = model_state(
        {
            "task": state.get("task"),
            "objective": _obj(state.get("objective")),
            "limits": {"rounds": 0, "batch": 0},
            "rounds": [None] * max(completed, default=0),
            "baseline": baseline,
            "attempts": [take(row) for row in ordered_attempts],
        }
    )
    # The hypothesis graph independently rejects ambiguous candidate IDs.
    return projected, completed_attempts


def _node(names, value):
    return names.node((value, 1)) if isinstance(value, str) else None


def _baseline_math(baseline, objective, names):
    observed = source_math(baseline.get("graph"), objective)
    items = []
    for item in observed["items"]:
        refs = ("node", "source", "upstream")
        tags = ("kind", "obligations", "same_shape_peer_count")
        result = {key: _node(names, item[key]) for key in refs if key in item}
        result.update({key: item[key] for key in tags if key in item})
        if "same_shape_peers" in item:
            result["same_shape_peers"] = [
                {key: _node(names, peer[key]) for key in refs if key in peer}
                for peer in item["same_shape_peers"]
            ]
        if names.public:
            # These tables are computed from the archive's published source.
            numeric_evidence = (
                "levels",
                "source_and_stage_levels",
                "range",
                "symmetry",
                "kernel",
                "rounding",
                "intermediate_rounding",
                "intermediate_range",
                "intermediate",
                "first_accumulator",
                "final_accumulator",
                "int32_accumulators_fit",
                "cost_model",
                "axes",
                "rounding_witness",
            )
            result.update({key: item[key] for key in numeric_evidence if key in item})
        else:
            result["axes"] = [
                {"axis": axis["axis"], "tap_count": len(axis["taps"])}
                for axis in item.get("axes", [])
            ]
            if witness := item.get("rounding_witness"):
                result["rounding_witness"] = {
                    "basis": witness["basis"],
                    "alternative": witness["alternative"],
                }
        items.append(result)
    return {
        "status": observed["status"],
        "items": items,
        "coverage": observed["coverage"],
    }


def _baseline_information(state):
    # Recompute from the original trace using the same contract as planning.
    # The planner can see the declared names; the Studio only exports indexes.
    try:
        observed = _signal_study(
            _obj(state.get("baseline")), _obj(state.get("objective"))
        )
    except ValueError:
        return None
    if not observed or observed.get("status") != "observed":
        return None

    def numbers(item, keys):
        return {key: item[key] for key in keys if type(item.get(key)) is int}

    def indexes(item, key):
        return [index for index in _items(item.get(key)) if type(index) is int]

    def track(item):
        if item is None:
            return None
        conflict = item.get("conflict")
        return {
            **numbers(item, ("max_error", "minimal_count")),
            "minimal": [
                {
                    "columns": indexes(subset, "columns"),
                    **numbers(
                        subset,
                        ("minimum_worst_case_error", "bucket_count", "largest_bucket"),
                    ),
                }
                for subset in item["minimal"]
            ],
            "conflict": (
                {
                    "columns": indexes(conflict, "columns"),
                    "distinguishing_columns": indexes(
                        conflict, "distinguishing_columns"
                    ),
                    **numbers(conflict, ("output_gap", "minimum_worst_case_error")),
                }
                if conflict
                else None
            ),
        }

    coverage = observed["coverage"]
    report = {
        "version": 1,
        "status": "observed",
        "coverage": {
            **numbers(
                coverage,
                ("rows", "signal_columns", "subsets_examined", "full_signal_buckets"),
            ),
            "one_to_one_columns": indexes(coverage, "one_to_one_columns"),
        },
        "exact": track(observed["exact"]),
        "bounded": track(observed["bounded"]),
        "limitations": [
            tag for tag in _INFORMATION_LIMITATIONS if tag in observed["limitations"]
        ],
    }
    interfaces = _obj(observed.get("state_interfaces"))
    if any(interfaces.get(track) for track in ("exact", "bounded")):
        report["state_interfaces"] = {
            track: [
                {
                    "encoded": indexes(cut, "encoded"),
                    "retained": indexes(cut, "retained"),
                    **numbers(
                        cut,
                        (
                            "max_error",
                            "distinct_states",
                            "contexts",
                            "tested_pairs",
                            "incompatible_pairs",
                            "clique_lower_bound",
                            "coloring_upper_bound",
                            "reused_states",
                        ),
                    ),
                    "interval_state_minimum": (
                        cut["interval_state_minimum"]
                        if type(cut.get("interval_state_minimum")) is int
                        else None
                    ),
                }
                for cut in map(_obj, _items(interfaces.get(track))[:2])
            ]
            for track in ("exact", "bounded")
        }
    return report


def _location(location, names):
    return {**location, "node": _node(names, location["node"])}


def _gate(item, names):
    measure = item["measure"]
    if measure not in _MEASURES | _PUBLIC_PROBE_MEASURES:
        return None
    scope = item["scope"]
    if scope not in _SCOPES:
        scope = names.scene(scope)
    return {**item, "scope": scope}


def _contrast(item, names):
    mapping = dict(item)
    change = mapping["graph_change"]
    mapping["graph_change"] = {
        **change,
        "locations": [_location(location, names) for location in change["locations"]],
    }
    mapping["gate_comparisons"] = [
        gate for item in mapping["gate_comparisons"] if (gate := _gate(item, names))
    ]
    if "controls" in mapping:
        controls = dict(mapping["controls"])
        if "isolated_node" in controls:
            controls["isolated_node"] = _node(names, controls["isolated_node"])
        if "isolated_field" in controls:
            field = dict(controls["isolated_field"])
            field["node"] = _node(names, field["node"])
            for key in ("before", "after"):
                value = field[key]
                if isinstance(value, dict) and "source" in value:
                    field[key] = {**value, "source": _node(names, value["source"])}
                if not names.public and field["field"] == "t":
                    field[key] = None
            controls["isolated_field"] = field
        mapping["controls"] = controls
    return mapping


def _binding(item, names):
    result = {
        "source_node": _node(names, item["source_node"]),
        "target_node": _node(names, item["target_node"]),
        "field": "t",
        "matched_contexts": item["matched_contexts"],
        "strength": item["strength"],
    }
    if names.public:
        result["reference_value"] = item["reference_value"]
        result["candidate_value"] = item["candidate_value"]
    return result


def _binding_experiment(binding, losses, measurements, names):
    # The view proposes a one-factor retest. It makes no quality claim about
    # the edit and never writes the candidate or launches development work.
    result = {
        "kind": "parameter_binding_test",
        "node": binding["target_node"],
        "field": binding["field"],
        "source_node": binding["source_node"],
    }
    if names.public and _number(binding.get("reference_value")):
        result["reference_value"] = binding["reference_value"]
    responses = [
        gate for item in losses if (gate := _gate({**item, "scope": "probe"}, names))
    ]
    checks = responses or [
        gate
        for key, observed in sorted(measurements.items())
        if _slack(key[2], key[3], observed) < 0
        and (gate := _gate({**_gate_description(key), "observed": observed}, names))
        and "probe" in gate
    ]
    if checks:
        result["checks"] = checks[:4]
        if len(checks) >= 2:
            result["rival"] = "other_fused_path_change"
            result["prediction"] = "all_checks_recover"
    return result


def _priority(item, names):
    if gate := _gate(item["gate"], names):
        return {
            **item,
            "gate": gate,
            "locations": [_location(location, names) for location in item["locations"]],
        }
    return None


def group_research(state, names):
    """Build one isolated group's versioned research view."""
    projected, completed = _development(state)
    inquiry = inquiry_graph(completed, baseline=_obj(state.get("baseline")))
    objective = projected["objective"]
    baseline = projected["baseline"]
    observations = _baseline_math(baseline, objective, names)
    if information := _baseline_information(state):
        observations["information_study"] = information
    candidates = {}
    rows = {row["id"]: row for row in projected["attempts"]}
    all_rows = {"original": baseline, **rows}
    gates = {key: _gate_readings(row, objective) for key, row in all_rows.items()}
    sibling_sets = defaultdict(list)
    for child_id, child in rows.items():
        parent_id = child.get("parent")
        if parent_id is None or parent_id == child_id:
            continue
        parent = all_rows.get(parent_id, {})
        if parent and parent_id != "original" and parent["round"] >= child["round"]:
            continue
        transition = _parent_transition(
            parent_id,
            child_id,
            parent,
            child,
            gates.get(parent_id, ({}, {})),
            gates[child_id],
        )
        bindings = [
            _binding(item, names)
            for item in parameter_flow(parent.get("graph"), child.get("graph"))
        ]
        # Prefer failed gates that still need a test on this branch. Include
        # the child failure if present and the historical gate if unmeasured.
        focus_gates = {child_id: gates[child_id]}
        focus_order = [child_id]
        if parent_id in rows:
            child_readings = gates[child_id][0]
            focus_gates[parent_id] = (
                {
                    key: value
                    for key, value in gates[parent_id][0].items()
                    if key not in child_readings
                },
                gates[parent_id][1],
            )
            focus_order.append(parent_id)
        priorities = [
            focus
            for item in _priorities(focus_order, all_rows, focus_gates, [transition])
            if (focus := _priority(item, names))
        ]
        candidate = {
            "parent_id": parent_id,
            "parent_transition": _contrast(transition, names),
            "parameter_bindings": bindings,
            "retest_priorities": priorities,
        }
        if bindings:
            candidate["next_experiment"] = _binding_experiment(
                bindings[0],
                _losses(child, baseline, _obj(objective.get("external_probe_limits"))),
                gates[child_id][0],
                names,
            )
        candidates[child_id] = candidate
        if child.get("graph") and child.get("evaluation"):
            sibling_sets[parent_id].append(child)

    siblings = []
    for children in sibling_sets.values():
        if len(children) < 2:
            continue
        comparison = contrast_evidence(
            {
                "baseline": baseline,
                "history": children[-8:],
                "objective": objective,
            }
        )["sibling_contrast"]
        if comparison is not None:
            siblings.append(_contrast(comparison, names))
    siblings.sort(
        key=lambda row: (
            "isolated_field" not in row["controls"],
            "isolated_node" not in row["controls"],
            row["left_id"],
        )
    )
    schedule = retrospective_schedule_study(baseline, list(rows.values()))
    observed = bool(
        observations["items"] or information or schedule or inquiry["nodes"]
    ) or any(
        candidate["parameter_bindings"]
        or transition["graph_change"]["basis"] != "unavailable"
        or transition["quality_changes"]
        or transition["gate_comparisons"]
        or any(
            reading["after"] is not None
            for reading in transition["resource_changes"].values()
        )
        for candidate in candidates.values()
        for transition in [candidate["parent_transition"]]
    )
    return {
        "version": 1,
        "retrospective": True,
        "status": "observed" if observed else "unavailable",
        "baseline": observations,
        "candidates": candidates,
        "sibling_contrasts": siblings[:_MAX_SIBLING_CARDS],
        **({"inquiry_graph": inquiry} if inquiry["nodes"] else {}),
        **({"schedule_study": schedule} if schedule is not None else {}),
    }
