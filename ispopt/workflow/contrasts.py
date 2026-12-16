"""Bounded development-only comparisons for the next exploration round."""

from itertools import combinations
import json
import re

from .model_context import (
    _ATTEMPT,
    _FIELDS,
    _MEASURES,
    _PROBES,
    _SCOPES,
    _match,
    _number,
    _obj,
    _public_name,
    _token,
)
from .review import ERROR, RESOURCE

_IMAGE_GATE = re.compile(r"probe\.([A-Za-z_][A-Za-z0-9_-]*)\.output_max_delta")
_ENUMS = {
    "coord": ("phase_x", "phase_y", "pixels"),
    "kind": ("map", "sum", "scalar", "point"),
    "storage": ("inline", "line", "frame", "declared", "auto"),
}


def _name(value):
    return _token(value) and _public_name(value)


def _reading(value):
    return value if _number(value) else None


def _nonnegative(value):
    return value if _number(value) and value >= 0 else None


def _diagnostics(row):
    return _obj(_obj(row.get("evaluation")).get("diagnostics"))


def _delta(before, after):
    if before is None and after is None:
        return None
    return {
        "before": before,
        "after": after,
        "delta": None if before is None or after is None else after - before,
    }


def _numerical_changes(before, after):
    evaluations = [_obj(row.get("evaluation")) for row in (before, after)]
    components = []
    schedule_keys = ("lanes", "cycles_per_frame_proxy", "peak_replicated_cache_bits")
    for row, evaluation in zip((before, after), evaluations, strict=True):
        diagnostics = _diagnostics(row)
        resource = _obj(diagnostics.get("resource"))
        components.append(
            {
                **_obj(resource.get("components")),
                **_obj(diagnostics.get("resource_components")),
                **{key: resource.get(key) for key in schedule_keys},
                "total": (
                    evaluation["cost"]
                    if _nonnegative(evaluation.get("cost")) is not None
                    else resource.get("total")
                ),
            }
        )
    resources = {
        key: change
        for key in ("total", *RESOURCE, *schedule_keys)
        if (change := _delta(*(_nonnegative(row.get(key)) for row in components)))
        is not None
    }
    quality = {
        key: change
        for key in ERROR
        if (
            change := _delta(
                *(_nonnegative(_obj(row.get("error")).get(key)) for row in evaluations)
            )
        )
        is not None
    }
    return resources, quality


def _peak_readings(diagnostics):
    peaks = {}
    for item in _obj(diagnostics.get("fixed_probes")).get("max_error_positions") or []:
        probe, value = item.get("probe"), _reading(item.get("abs_error"))
        if not _name(probe):
            continue
        if value is None or value < 0:
            peaks[probe] = (None, None)
            continue
        position = item.get("position_yx")
        if not (
            isinstance(position, list)
            and len(position) == 2
            and all(
                type(coord) is int and 0 <= coord <= 2**53 - 1 for coord in position
            )
        ):
            position = None
        previous_value, previous_position = peaks.get(probe, (value, position))
        if previous_value != value:
            peaks[probe] = (None, None)
        else:
            peaks[probe] = (value, position if position == previous_position else None)
    return peaks


def _gate_readings(row, objective):
    diagnostics = _diagnostics(row)
    external = _obj(objective.get("external_probe_limits"))
    limits = _obj(objective.get("quality_limits"))
    scopes = _SCOPES | {
        scene
        for scene in _obj(objective.get("development")).get("scenes", [])
        if _name(scene)
    }
    peaks = _peak_readings(diagnostics)
    gates = {}
    conflicts = set()

    def record(key, observed):
        if key in gates and gates[key] != observed:
            conflicts.add(key)
        gates[key] = observed

    for source in ("quality_failures", "quality_margins"):
        for item in diagnostics.get(source) or []:
            measure = item.get("measure")
            if not _name(measure):
                continue
            image = _IMAGE_GATE.fullmatch(measure)
            probe = image[1] if image else None
            intervention = measure.removeprefix("probe.")
            scope = item.get("scope")
            direction = item.get("direction")
            observed, limit = (_reading(item.get(key)) for key in ("observed", "limit"))
            if observed is None or limit is None:
                continue
            margin = _reading(item.get("margin"))
            contracted_direction = None
            if probe in _PROBES:
                frozen_limit = _nonnegative(external.get("output_max_delta"))
                if frozen_limit is not None and limit != frozen_limit:
                    continue
                if observed < 0 or limit < 0 or scope not in (None, "probe"):
                    conflicts.add((measure, "probe", "max", limit))
                    continue
                scope, contracted_direction = "probe", "max"
            elif intervention in external:
                # The legacy failure rows prefix the same intervention metric.
                frozen_limit = _reading(external.get(intervention))
                if frozen_limit is None or limit != frozen_limit:
                    continue
                contracted_direction = "min" if "_min_" in intervention else "max"
                if scope not in (None, "probe"):
                    conflicts.add((intervention, "probe", contracted_direction, limit))
                    continue
                measure, scope = intervention, "probe"
            elif measure in _MEASURES or measure in limits:
                frozen_limit = _reading(limits.get(measure))
                if frozen_limit is not None and limit != frozen_limit:
                    continue
                if scope is None and measure in (
                    *ERROR,
                    "all_vs_original_mae",
                    "pixel_vs_original_p99",
                    "pixel_vs_original_max",
                ):
                    scope = "overall"
                if direction is None and measure in _MEASURES:
                    direction = "max"
                if direction is None and observed != limit:
                    if margin == limit - observed:
                        direction = "max"
                    elif margin == observed - limit:
                        direction = "min"
            else:
                continue
            if contracted_direction is not None:
                if direction not in (None, contracted_direction):
                    conflicts.add((measure, scope, contracted_direction, limit))
                    continue
                direction = contracted_direction
            if (
                not _token(scope)
                or scope not in scopes
                or direction not in ("min", "max")
            ):
                continue
            key = (measure, scope, direction, limit)
            slack = _slack(direction, limit, observed)
            if (source == "quality_failures" and slack >= 0) or (
                margin is not None and (margin < 0) != (slack < 0)
            ):
                conflicts.add(key)
                continue
            record(key, observed)

    fixed = _obj(diagnostics.get("fixed_probes"))
    for measure, observed in _obj(fixed.get("interventions")).items():
        limit = _reading(external.get(measure))
        if (
            _name(measure)
            and measure != "output_max_delta"
            and limit is not None
            and _number(observed)
        ):
            direction = "min" if "_min_" in measure else "max"
            record((measure, "probe", direction, limit), observed)

    image_limit = _nonnegative(external.get("output_max_delta"))
    if image_limit is not None:
        # The peak list is truncated. Its entries agree with the corresponding
        # image summaries only when both represent the same measured maximum.
        images = _obj(fixed.get("image_probe_summary"))
        for probe in sorted(_PROBES):
            key = (f"probe.{probe}.output_max_delta", "probe", "max", image_limit)
            if probe in images:
                value = _nonnegative(_obj(images[probe]).get("max"))
                if value is None:
                    conflicts.add(key)
                else:
                    record(key, value)
            if probe in peaks:
                value, _ = peaks[probe]
                if value is None:
                    conflicts.add(key)
                else:
                    record(key, value)
    return {key: value for key, value in gates.items() if key not in conflicts}, peaks


def _slack(direction, limit, observed):
    return limit - observed if direction == "max" else observed - limit


def _gate_description(key):
    measure, scope, direction, limit = key
    item = {"measure": measure, "scope": scope, "direction": direction, "limit": limit}
    if (image := _IMAGE_GATE.fullmatch(measure)) and image[1] in _PROBES:
        item["probe"] = image[1]
    return item


def _gate_comparisons(left, right):
    before, before_peaks = left
    after, after_peaks = right
    comparisons = []
    for key in sorted(before.keys() | after.keys()):
        a, b = before.get(key), after.get(key)
        direction, limit = key[2:]
        failed_before = a is not None and _slack(direction, limit, a) < 0
        failed_after = b is not None and _slack(direction, limit, b) < 0
        if b is None:
            if not failed_before:
                continue
            status = "not_retested"
        elif a is None:
            if not failed_after:
                continue
            status = "parent_not_measured"
        elif failed_before:
            status = "still_failed" if failed_after else "recovered"
        elif failed_after:
            status = "new_failure"
        elif a != b:
            status = "measured_change"
        else:
            continue
        item = {**_gate_description(key), "before": a, "after": b, "status": status}
        if a is not None and b is not None:
            item["delta"] = b - a
        if "probe" in item:
            probe = item["probe"]
            positions = []
            for value, peaks in ((a, before_peaks), (b, after_peaks)):
                reading, position = peaks.get(probe, (None, None))
                positions.append(position if value == reading else None)
            if any(position is not None for position in positions):
                same = positions[0] == positions[1]
                status_at_peak = (
                    "unknown"
                    if None in positions
                    else ("same_position" if same else "moved")
                )
                item["peak_positions"] = {
                    "before": positions[0],
                    "after": positions[1],
                    "status": status_at_peak,
                }
        comparisons.append(item)
    importance = {
        "recovered": 0,
        "still_failed": 1,
        "new_failure": 2,
        "not_retested": 3,
        "parent_not_measured": 4,
        "measured_change": 5,
    }
    return sorted(
        comparisons,
        key=lambda item: (
            importance[item["status"]],
            "probe" not in item,
            -(
                abs(item["after"] - item["before"])
                if item["after"] is not None and item["before"] is not None
                else 0
            ),
        ),
    )


def _graph_index(graph):
    nodes = _obj(graph).get("nodes")
    if not isinstance(nodes, list) or not _name(graph.get("output")):
        return None
    if any(not isinstance(node, dict) or not _name(node.get("id")) for node in nodes):
        return None
    indexed = {node["id"]: node for node in nodes}
    return (
        indexed if len(nodes) == len(indexed) and graph["output"] in indexed else None
    )


def _safe_field_value(field, value):
    if type(value) is bool or _number(value):
        return value
    if field in _ENUMS and value in _ENUMS[field]:
        return value
    return None


def _port_values(port, symbols):
    if isinstance(port, str) and port in symbols:
        return {"source": port}
    port = _obj(port)
    values = {}
    if _name(source := port.get("source")) and source in symbols:
        values["source"] = source
    if (coord := port.get("coord")) in _ENUMS["coord"]:
        values["coord"] = coord
    for field in ("dy", "dx", "level", "mod"):
        if _number(port.get(field)):
            values[field] = port[field]
    return values if values and values.keys() == port.keys() else None


def _field_change(node, field, a, b, symbols):
    result = {
        "node": node,
        "field": field,
        "before": _safe_field_value(field, a),
        "after": _safe_field_value(field, b),
    }
    if (
        field not in ("inputs", "ports")
        or not isinstance(a, list)
        or not isinstance(b, list)
    ):
        return result
    result["before_count"], result["after_count"] = len(a), len(b)
    if len(a) != len(b):
        return result
    changed = [
        (index, left, right)
        for index, (left, right) in enumerate(zip(a, b, strict=True))
        if left != right
    ]
    if len(changed) == 1:
        index, left, right = changed[0]
        result.update(
            port_index=index,
            before=_port_values(left, symbols),
            after=_port_values(right, symbols),
        )
    return result


def _full_graph_change(left, right):
    a, b = _graph_index(left), _graph_index(right)
    if a is None or b is None:
        return None
    locations = []
    isolated_fields = []
    symbols = a.keys() | b.keys() | {"current", "reference"}
    opaque = False
    for node in sorted(a.keys() | b.keys()):
        if node not in a or node not in b:
            locations.append(
                {
                    "node": node,
                    "change": "added" if node in b else "removed",
                    "fields": [],
                }
            )
            continue
        fields = sorted(
            key
            for key in a[node].keys() | b[node].keys()
            if key not in a[node] or key not in b[node] or a[node][key] != b[node][key]
        )
        if not fields:
            continue
        safe = [field for field in fields if field in _FIELDS]
        opaque |= len(safe) != len(fields)
        locations.append({"node": node, "change": "modified", "fields": safe})
        isolated_fields.extend(
            _field_change(node, field, a[node].get(field), b[node].get(field), symbols)
            for field in safe
        )

    common = a.keys() & b.keys()
    order_changed = [key for key in a if key in common] != [
        key for key in b if key in common
    ]
    output_changed = left["output"] != right["output"]
    opaque |= {k: v for k, v in left.items() if k not in ("nodes", "output")} != {
        k: v for k, v in right.items() if k not in ("nodes", "output")
    }
    extra = opaque or order_changed or output_changed
    changes = {
        "basis": "full_graphs",
        "locations": locations,
        "output_changed": output_changed,
        "node_order_changed": order_changed,
        "other_changes": opaque,
    }
    controls = {
        "unchanged_node_count": len(common)
        - sum(item["change"] == "modified" for item in locations),
        "same_output": not output_changed,
        "same_relative_node_order": not order_changed,
        "same_remaining_graph_fields": not opaque,
    }
    if len(locations) == 1 and not extra:
        controls["isolated_node"] = locations[0]["node"]
        if len(isolated_fields) == 1:
            controls["isolated_field"] = isolated_fields[0]
    return changes, controls


def _recorded_change(raw):
    raw = _obj(raw)
    if not (
        all(isinstance(raw.get(key), list) for key in ("added", "removed"))
        and isinstance(raw.get("changed_nodes"), dict)
        and type(raw.get("output_changed")) is bool
    ):
        return {"basis": "unavailable", "locations": []}
    locations = []
    opaque = False
    for key, operation in (("added", "added"), ("removed", "removed")):
        for node in raw[key]:
            if _name(node):
                locations.append({"node": node, "change": operation, "fields": []})
            else:
                opaque = True
    for node, fields in raw["changed_nodes"].items():
        safe = (
            sorted({field for field in fields if _token(field) and field in _FIELDS})
            if isinstance(fields, list)
            else []
        )
        if not _name(node):
            opaque = True
            continue
        opaque |= not safe or len(safe) != len(fields)
        locations.append({"node": node, "change": "modified", "fields": safe})
    return {
        "basis": "recorded_parent_delta",
        "locations": sorted(locations, key=lambda row: (row["node"], row["change"])),
        "output_changed": raw["output_changed"],
        "other_changes": opaque,
    }


def _attribution(change):
    count = len(change["locations"])
    extra = (
        change.get("output_changed")
        or change.get("node_order_changed")
        or change.get("other_changes")
    )
    if count > 1 or (count and extra):
        return "compound"
    if count == 1:
        return "single_node"
    return "unattributable"


def _bounded_change(change):
    locations = change["locations"]
    if len(locations) <= 4:
        return change
    return {**change, "locations": locations[:4], "location_count": len(locations)}


def _parent_transition(parent_id, child_id, parent, child, parent_gates, child_gates):
    full = _full_graph_change(parent.get("graph"), child.get("graph"))
    change = full[0] if full else _recorded_change(child.get("graph_delta"))
    resource, quality = _numerical_changes(parent, child)
    comparisons = _gate_comparisons(parent_gates, child_gates)
    return {
        "evidence_id": f"parent:{parent_id}:{child_id}",
        "parent_id": parent_id,
        "child_id": child_id,
        "attribution": _attribution(change),
        "graph_change": _bounded_change(change),
        **({"controls": full[1]} if full else {}),
        "resource_changes": resource,
        "quality_changes": quality,
        "gate_comparisons": comparisons[:4],
    }


def contrast_evidence(context):
    """Compare same-group attempts using only development evidence visible at ask."""
    previous_round = context.get("round")
    baseline = _obj(context.get("baseline"))
    baseline = {"original": baseline} if baseline.get("id") == "original" else {}
    rows, graphs = {}, {}
    # The parent cards supply graphs. The history can supply richer readings
    # than a parent card summarizing the same attempt.
    for row in (*context.get("parents", []), *context.get("history", [])):
        attempt = row.get("id")
        if (
            _match(_ATTEMPT, attempt)
            and attempt != "original"
            and type(row.get("round")) is int
            and 0 < row["round"]
            and (type(previous_round) is not int or row["round"] < previous_round)
        ):
            rows[attempt] = {**rows.get(attempt, {}), **row}
            if _graph_index(row.get("graph")) is not None:
                graphs[attempt] = row["graph"]
    if baseline:
        graphs["original"] = baseline["original"].get("graph")
    known = {**baseline, **rows}
    objective = _obj(context.get("objective"))
    gates = {key: _gate_readings(row, objective) for key, row in known.items()}
    no_gates = ({}, {})
    transitions = []
    siblings = {}
    ordered = sorted(rows, key=lambda key: (-rows[key]["round"], key))
    for child_id in ordered:
        row = rows[child_id]
        parent_id = row.get("parent")
        if not _match(_ATTEMPT, parent_id) or child_id == parent_id:
            continue
        parent = known.get(parent_id, {})
        if parent and parent_id != "original" and parent["round"] >= row["round"]:
            continue
        transitions.append(
            _parent_transition(
                parent_id,
                child_id,
                parent,
                row,
                gates.get(parent_id, no_gates),
                gates[child_id],
            )
        )
        if child_id in graphs and row.get("evaluation"):
            siblings.setdefault(parent_id, []).append(child_id)

    sibling = None
    best = None
    for parent_id, children in sorted(siblings.items()):
        for left, right in combinations(sorted(children), 2):
            change, controls = _full_graph_change(graphs[left], graphs[right])
            if not change["locations"] and not any(
                change[key]
                for key in ("other_changes", "node_order_changed", "output_changed")
            ):
                continue
            resource, quality = _numerical_changes(rows[left], rows[right])
            comparisons = _gate_comparisons(gates[left], gates[right])
            rank = (
                "isolated_field" in controls,
                "isolated_node" in controls,
                not change["other_changes"],
                -len(change["locations"]),
                sum(
                    gate["status"] in ("recovered", "still_failed", "new_failure")
                    for gate in comparisons
                ),
                max(rows[left]["round"], rows[right]["round"]),
            )
            if best is not None and rank <= best:
                continue
            best = rank
            sibling = {
                "evidence_id": f"sibling:{left}:{right}",
                "common_parent_id": parent_id,
                "left_id": left,
                "right_id": right,
                "controls": controls,
                "attribution": _attribution(change),
                "graph_change": _bounded_change(change),
                "resource_changes": resource,
                "quality_changes": quality,
                "gate_comparisons": comparisons[:3],
            }

    transitions.sort(
        key=lambda item: (
            not any(gate["status"] == "recovered" for gate in item["gate_comparisons"]),
            not any(
                gate["status"] == "still_failed" for gate in item["gate_comparisons"]
            ),
            not bool(item["resource_changes"]),
        )
    )
    priorities = _priorities(ordered, rows, gates, transitions)
    return _fit_evidence(transitions, sibling, priorities)


def _fit_evidence(transitions, sibling, priorities):
    result = {
        "parent_transitions": [],
        "sibling_contrast": sibling,
        "retest_priorities": priorities,
    }

    def fits():
        return len(json.dumps(result, separators=(",", ":"))) <= 5000

    for item in transitions:
        selected = result["parent_transitions"]
        selected.append(item)
        if fits():
            if len(selected) == 4:
                break
            continue
        if len(selected) > 1:
            selected.pop()
            continue
        # Preserve the best actual-parent transition first. Drop excess lower
        # priority details before considering another transition.
        while len(priorities) > 1 and not fits():
            priorities.pop()
        if sibling:
            while sibling["gate_comparisons"] and not fits():
                sibling["gate_comparisons"].pop()
        if not fits():
            result["sibling_contrast"] = None
        while len(item["gate_comparisons"]) > 1 and not fits():
            item["gate_comparisons"].pop()
        if not fits():
            selected.pop()

    # A priority carries its own gate evidence even when the incoming edge
    # was outside the bounded view.
    visible = {item["evidence_id"] for item in result["parent_transitions"]}
    for priority in priorities:
        if priority["evidence_id"] not in visible:
            priority["evidence_id"] = f"failure:{priority['failure_id']}"
    return result


def _priorities(ordered, rows, gates, transitions):
    incoming = {row["child_id"]: row for row in transitions}
    priorities = []
    seen = set()
    # Prefer a historical failure with a distinct threshold and a concrete
    # local edit to isolate. A passing sibling does not establish recovery.
    for attempt in reversed(ordered):
        measurements, peaks = gates[attempt]
        transition = incoming.get(attempt, {})
        for key, observed in sorted(
            measurements.items(),
            key=lambda item: (
                not bool(_IMAGE_GATE.fullmatch(item[0][0])),
                _slack(item[0][2], item[0][3], item[1]) / (abs(item[0][3]) or 1),
                item[0],
            ),
        ):
            if key in seen or _slack(key[2], key[3], observed) >= 0:
                continue
            seen.add(key)
            gate = {**_gate_description(key), "observed": observed}
            if "probe" in gate:
                value, position = peaks.get(gate["probe"], (None, None))
                if value == observed and position is not None:
                    gate["peak_position"] = position
            change = transition.get("graph_change")
            if change is None:
                change = _recorded_change(rows[attempt].get("graph_delta"))
            priorities.append(
                {
                    "evidence_id": transition.get("evidence_id", f"failure:{attempt}"),
                    "failure_id": attempt,
                    "gate": gate,
                    "locations": change["locations"][:2],
                }
            )
            if len(priorities) == 3:
                return priorities
    return priorities
