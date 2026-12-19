"""Project a private group ledger onto the inputs shared with proposal planners."""

from copy import deepcopy
from math import isfinite
import re

from .hypothesis import design_evidence, validate_design_evidence
from .review import ERROR, GUIDANCE, RESOURCE

_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}\Z")
_ATTEMPT = re.compile(r"(?:original|c[0-9]{3,6})\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_STATUS = ("baseline", "scored", "error", "duplicate", "invalid", "reserved")
_CATEGORY = ("exact", "bounded", "quality_failed", *_STATUS[2:])
_PRIVATE = {
    "assurance",
    "qualification",
    "private",
    "seed",
    "seeds",
    "audit",
    "holdout",
    "reason",
    "diagnosticerror",
    "measurement",
    "checks",
    "stdout",
    "stderr",
    "log",
    "logs",
    "worker",
    "traceback",
    "prompt",
    "secret",
    "credential",
    "informationtrace",
    "informationcolumns",
    "informationstudy",
    "developmentinterventions",
}
_OBJECTIVE = {
    "selection",
    "description",
    "graph",
    "cost_model",
    "quality_limits",
    "quality_rules",
    "external_probe_limits",
    "development",
    "iq",
    "operator_contracts",
    "contracts",
    "width",
    "height",
    "resolution",
}
_PROBES = {
    "border_and_impulse",
    "edge_shifted",
    "edge_static",
    "flash",
    "flat_mild_reference",
    "flat_same",
    "motion_high",
    "motion_low",
    "ramp_opposite",
    "texture_mild_reference",
    "texture_static",
}
_SCOPES = {
    "overall",
    "probe",
    "edge",
    "motion",
    "boundary",
    "static",
    "current",
    "reference",
}
_MEASURES = {
    *ERROR,
    "all_vs_original_mae",
    "pixel_vs_original_p99",
    "pixel_vs_original_max",
    "scene_vs_original_mae",
    "clean_scene_mae_regression",
    "static_region_mae_regression",
    "motion_region_mae_regression",
    "motion_ghost_regression",
    "read_noise_rmse_vs_input_ratio",
}
_STATUSES = {"version", "previouslyFailed", "passed", "failed", "unmeasured"}
_FIELDS = {
    "body",
    "bits",
    "coord",
    "inputs",
    "ports",
    "kind",
    "level",
    "signed",
    "storage",
    "t",
}
_RESOURCE_TOTALS = {
    "total",
    "width",
    "height",
    "lanes",
    "read_subcycles",
    "cycles_per_frame_proxy",
    "cycle_budget",
    "peak_logical_cache_bits",
    "peak_replicated_cache_bits",
    "external_input_replica_bits",
    "read_bits_per_frame_proxy",
    "write_bits_per_frame_proxy",
}
_STAGE = {
    "points",
    "weighted_logic_per_lane",
    "max_expanded_calls_per_point",
    "pipeline_fill_proxy",
}
_CACHE = {
    "rows",
    "width",
    "word_bits",
    "bits",
    "copies",
    "logical_bits",
    "replicated_bits",
}
_LAYOUT = ("frame", "line", "inline", "declared", "auto")
_KIND = ("map", "sum", "scalar", "point")
_UNITS = (
    "matf_arch_llvm_schedule_proxy_v1",
    "weighted_llvm_ir_proxy",
    "adapter-cost-proxy",
)
_FAILURES = (*GUIDANCE, "topological_order", "evaluation_error", "invalid_proposal")


def _obj(value):
    return value if isinstance(value, dict) else {}


def _entries(value, limit=128):
    return value[:limit] if isinstance(value, list) else []


def _token(value):
    return isinstance(value, str) and _TOKEN.fullmatch(value) is not None


def _number(value):
    return (
        type(value) in (int, float)
        and -(2**53 - 1) <= value <= 2**53 - 1
        and isfinite(value)
    )


def _numeric(value, keys):
    value = _obj(value)
    return {key: value[key] for key in sorted(keys) if _number(value.get(key))}


def _match(expression, value):
    return isinstance(value, str) and expression.fullmatch(value) is not None


def _public_name(key):
    lower = re.sub(r"[^a-z0-9]", "", key.casefold())
    return (
        lower not in _PRIVATE
        and not lower.startswith(
            (
                "holdout",
                "audit",
                "private",
                "secret",
                "credential",
                "worker",
                "internal",
            )
        )
        and not lower.endswith(
            ("seed", "seeds", "log", "logs", "traceback", "elapsedms", "durationms")
        )
    )


def _project_source(value):
    # Graph bodies and explicitly declared task descriptions are model inputs.
    # Strip reserved metadata keys without narrowing native graph dialects.
    if isinstance(value, dict):
        return {
            key: _project_source(child)
            for key, child in value.items()
            if isinstance(key, str) and _public_name(key)
        }
    if isinstance(value, list):
        return [_project_source(child) for child in value]
    return deepcopy(value)


def _graph_symbols(graph):
    names = set()
    for node in _entries(_obj(graph).get("nodes")):
        mapping = _obj(node)
        for value in (
            mapping.get("id"),
            *[
                _obj(port).get("source") if isinstance(port, dict) else port
                for port in _entries(mapping.get("inputs"))
            ],
        ):
            if _token(value):
                names.add(value)
    return names


def _enum_fields(row, specs):
    return {
        key: row[key]
        for key, choices in specs.items()
        if isinstance(row.get(key), str) and row[key] in choices
    }


def _numeric_pair(value):
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(_number(item) for item in value)
    )


def _resources(raw, nodes):
    source = _obj(raw)
    result = _numeric(source, _RESOURCE_TOTALS)
    result.update(_enum_fields(source, {"unit": _UNITS, "layout": _LAYOUT}))
    if "components" in source:
        result["components"] = _numeric(source["components"], RESOURCE)
    if "source_read_ports_per_frame_buffer" in source:
        result["source_read_ports_per_frame_buffer"] = _numeric(
            source["source_read_ports_per_frame_buffer"], nodes
        )
    if "active_layout" in source:
        result["active_layout"] = {
            name: mode
            for name, mode in _obj(source["active_layout"]).items()
            if name in nodes and isinstance(mode, str) and mode in _LAYOUT
        }
    for key in ("stages", "caches"):
        if key not in source:
            continue
        entries = {}
        for name, row in _obj(source[key]).items():
            if name not in nodes or not isinstance(row, dict):
                continue
            if key == "stages":
                allowed = _numeric(row, _STAGE)
                if "read_ports_per_lane" in row:
                    allowed["read_ports_per_lane"] = _numeric(
                        row["read_ports_per_lane"], nodes
                    )
            else:
                allowed = _numeric(row, _CACHE)
                allowed.update(_enum_fields(row, {"mode": _LAYOUT, "policy": _LAYOUT}))
                if _numeric_pair(row.get("lifetime")):
                    allowed["lifetime"] = list(row["lifetime"])
            if allowed:
                entries[name] = allowed
        result[key] = entries
    return result


def _gate_rows(rows, measures, scopes):
    result = []
    for row in _entries(rows):
        row = _obj(row)
        measure = row.get("measure")
        if not _token(measure) or measure not in measures:
            continue
        numeric = _numeric(row, ("observed", "limit", "margin"))
        if not {"observed", "limit"} <= numeric.keys():
            continue
        result.append(
            {
                "measure": measure,
                **numeric,
                **_enum_fields(row, {"direction": ("min", "max"), "scope": scopes}),
            }
        )
    return result


def _diagnostics(source, nodes, measures, scopes, probe_metrics):
    diagnostics = {}
    for key in ("quality_failures", "quality_margins"):
        rows = _gate_rows(source.get(key), measures, scopes)
        if key == "quality_margins":
            rows = [row for row in rows if "margin" in row]
        diagnostics[key] = rows
    if "resource_components" in source:
        diagnostics["resource_components"] = _numeric(
            source["resource_components"], RESOURCE
        )
    if "resource" in source:
        diagnostics["resource"] = _resources(source["resource"], nodes)
    for key in ("resource_stages", "resource_caches"):
        if key in source:
            name = key.removeprefix("resource_")
            diagnostics[key] = _resources({name: source[key]}, nodes)[name]
    diagnostics["counterexamples"] = []
    for row in _entries(source.get("counterexamples"), 4):
        row = _obj(row)
        scene = row.get("scene")
        if not _token(scene) or scene not in scopes or not _number(row.get("error")):
            continue
        witness = {
            "scene": row["scene"],
            **_numeric(row, ("error", "original", "candidate", "pair_index")),
        }
        if type(row.get("moving")) is bool or _number(row.get("moving")):
            witness["moving"] = row["moving"]
        if _numeric_pair(row.get("position_yx")):
            witness["position_yx"] = list(row["position_yx"])
        diagnostics["counterexamples"].append(witness)
    diagnostics["node_signals"] = []
    for row in _entries(source.get("node_signals"), 12):
        row = _obj(row)
        if not _token(row.get("node")) or row["node"] not in nodes:
            continue
        item = {
            "node": row["node"],
            **_numeric(row, ("level", "min", "max", "mean", "std")),
        }
        if _numeric_pair(row.get("shape")):
            item["shape"] = list(row["shape"])
        diagnostics["node_signals"].append(item)
    raw = _obj(source.get("fixed_probes"))
    probes = {
        "interventions": _numeric(raw.get("interventions"), probe_metrics),
        "max_error_positions": [],
    }
    # Per-probe maxima can leave the top-k witness list after a repair.
    # A missing witness is not a zero. Keep only explicitly measured, named
    # development probes for the planner, never source images or free text.
    images = _obj(raw.get("image_probe_summary"))
    if images:
        probes["image_probe_summary"] = {
            name: {"max": value}
            for name in sorted(_PROBES)
            if _number(value := _obj(images.get(name)).get("max")) and value >= 0
        }
    active = raw.get("active_intervention_node")
    if isinstance(active, dict):
        active = active.get("node")
    if _token(active) and active in nodes:
        probes["active_intervention_node"] = active
    for row in _entries(raw.get("max_error_positions"), 4):
        row = _obj(row)
        name = row.get("probe")
        if (
            not _token(name)
            or name not in _PROBES | scopes
            or not _number(row.get("abs_error"))
        ):
            continue
        item = {"probe": name, **_numeric(row, ("abs_error", "original", "candidate"))}
        if _numeric_pair(row.get("position_yx")):
            item["position_yx"] = list(row["position_yx"])
        probes["max_error_positions"].append(item)
    diagnostics["fixed_probes"] = probes
    return diagnostics


def _failure(row, nodes):
    raw = _obj(row.get("failure_guidance"))
    code = raw.get("code")
    locations = []
    for item in _entries(raw.get("locations"), 4):
        item = _obj(item)
        node, field = item.get("node"), item.get("field")
        if _token(node) and node in nodes and _token(field) and field in _FIELDS:
            locations.append({"node": node, "field": field})
    if code not in _FAILURES:
        reason = row.get("reason")
        reason = reason[:512] if isinstance(reason, str) else ""
        width = re.search(
            r"(\w+): returned value outside declared (?:sample|contribution) range",
            reason,
        )
        if width and width[1] in nodes:
            code, locations = "declared_range", [{"node": width[1], "field": "bits"}]
        elif "graph sources must be declared earlier" in reason:
            code = "topological_order"
        else:
            code = {"invalid": "invalid_proposal", "error": "evaluation_error"}.get(
                row.get("status")
            )
    if code is None:
        return None
    paths = []
    for item in _entries(raw.get("declared_consumer_paths"), 8):
        item = _obj(item)
        node = item.get("node")
        if _token(node) and node in nodes:
            paths.append(
                {
                    "node": node,
                    **_enum_fields(item, {"kind": _KIND, "storage": _LAYOUT}),
                }
            )
    return {
        "code": code,
        "locations": locations,
        **({"declared_consumer_paths": paths} if paths else {}),
    }


def _graph_delta(raw, nodes):
    raw = _obj(raw)
    return {
        **{
            key: [name for name in _entries(raw[key]) if _token(name) and name in nodes]
            for key in ("added", "removed")
            if key in raw
        },
        **{
            key: raw[key]
            for key in ("output_changed", "changed")
            if type(raw.get(key)) is bool
        },
        **(
            {
                "changed_nodes": {
                    name: [
                        field
                        for field in _entries(fields, 24)
                        if _token(field) and field in _FIELDS
                    ]
                    for name, fields in _obj(raw["changed_nodes"]).items()
                    if name in nodes
                }
            }
            if "changed_nodes" in raw
            else {}
        ),
    }


def _row(row, nodes, measures, scopes, probe_metrics):
    projected = _numeric(row, ("round", "slot"))
    projected.update(_enum_fields(row, {"status": _STATUS, "category": _CATEGORY}))
    for key in ("id", "parent", "duplicate_of"):
        if _match(_ATTEMPT, row.get(key)):
            projected[key] = row[key]
    if _match(_HASH, row.get("hash")):
        projected["hash"] = row["hash"]
    if isinstance(row.get("hypothesis"), str):
        projected["hypothesis"] = row["hypothesis"][:1600]
    if isinstance(row.get("graph"), dict):
        projected["graph"] = _project_source(row["graph"])
    if "graph_delta" in row:
        projected["graph_delta"] = _graph_delta(row["graph_delta"], nodes)
    if "historicalGates" in row:
        projected["historicalGates"] = _numeric(row["historicalGates"], _STATUSES)
    if guidance := _failure(row, nodes):
        projected["failure_guidance"] = guidance
    if row.get("evaluation"):
        evaluation = _obj(row["evaluation"])
        projected["evaluation"] = {
            "passes": evaluation.get("passes") is True,
            "exact": evaluation.get("exact") is True,
            "cost": evaluation["cost"] if _number(evaluation.get("cost")) else None,
            "error": _numeric(evaluation.get("error"), ERROR),
            "diagnostics": _diagnostics(
                _obj(evaluation.get("diagnostics")),
                nodes,
                measures,
                scopes,
                probe_metrics,
            ),
        }
    return projected


def _signal_study(baseline, objective):
    """Only a predeclared development trace may yield an aggregate for research."""
    from .information import information_study
    from .runtime import quality_limits
    from .state_codes import state_interfaces

    reading = _obj(baseline.get("evaluation"))
    trace = _obj(_obj(reading.get("diagnostics")).get("information_trace"))
    names = objective.get("information_columns")
    if names is None or not trace:
        return None
    if (
        reading.get("passes") is not True
        or reading.get("exact") is not True
        or not isinstance(names, list)
        or not 2 <= len(names) <= 9
        or any(not _token(col) or not _public_name(col) for col in names)
        or len(set(names)) != len(names)
        or names[-1] != "original_output"
        or type(trace.get("version")) is not int
        or trace["version"] != 1
        or trace.get("columns") != names
    ):
        return {"status": "unavailable", "reason": "trace_contract_mismatch"}
    study = information_study(trace.get("rows"), quality_limits(objective).get("max"))
    if study["status"] != "observed":
        return study
    if study["coverage"]["signal_columns"] != len(names) - 1:
        return {"status": "unavailable", "reason": "trace_contract_mismatch"}
    return {
        **study,
        "columns": list(names[:-1]),
        "state_interfaces": state_interfaces(trace["rows"], study),
    }


def _inquiry_context(raw, row, known_nodes):
    """Carry bounded model declarations, never a failed program or its log."""
    from .inquiry import inquiry_parent, parse_inquiry

    if "graph" in row:
        row["has_graph"] = True
    proposal = _obj(raw.get("proposal"))
    declaration = parse_inquiry(proposal.get("inquiry"))
    if declaration:
        row["inquiry"] = declaration
        if "parent" not in row and (parent := inquiry_parent(raw)):
            row["inquiry_parent"] = parent
    elif "inquiry" in proposal:
        row["inquiry"] = None  # Malformed declarations cannot become legacy claims.
    fault = row.get("failure_guidance") or {}
    if fault.get("code") != "topological_order":
        return
    nodes = _obj(proposal.get("graph")).get("nodes")
    if not isinstance(nodes, list) or len(nodes) > 256:
        return
    order = {}
    for index, node in enumerate(nodes):
        symbol = _obj(node).get("id")
        if not _token(symbol) or symbol in order:
            return
        order[symbol] = index
    # A diagnostic by itself cannot establish which port was out of order.
    # Recheck only known names and never project new identifiers from invalid code.
    conflicts = []
    for node in nodes:
        consumer = node["id"]
        if consumer not in known_nodes or not _public_name(consumer):
            continue
        for port in _entries(node.get("inputs")):
            source = port if isinstance(port, str) else _obj(port).get("source")
            if (
                _token(source)
                and source in known_nodes
                and _public_name(source)
                and order.get(source, -1) > order[consumer]
            ):
                edge = {"source": source, "consumer": consumer}
                if edge not in conflicts:
                    conflicts.append(edge)
                if len(conflicts) == 3:
                    break
        if len(conflicts) == 3:
            break
    if conflicts:
        fault["forward_references"] = conflicts


def model_state(state, *, research=False):
    """Produce detached safe inputs for Engine._request without touching the ledger."""
    objective = _project_source(
        {key: value for key, value in state["objective"].items() if key in _OBJECTIVE}
    )
    completed = len(state["rounds"])
    membership = {}
    if research:
        for number, turn in enumerate(state["rounds"], 1):
            ids = _obj(turn).get("attempts")
            if isinstance(ids, list):
                membership[number] = {item for item in ids if _match(_ATTEMPT, item)}
    baseline = state["baseline"]
    attempts = [
        row
        for row in state["attempts"]
        if type(row.get("round")) is int
        and 0 < row["round"] <= completed
        and row.get("status") != "reserved"
        and (
            row["round"] not in membership or row.get("id") in membership[row["round"]]
        )
        and (
            not research
            or "group" not in baseline
            or row.get("group") == baseline["group"]
        )
    ]
    graph_nodes = set().union(
        *(_graph_symbols(row.get("graph")) for row in [baseline, *attempts])
    )
    scenes = _entries(_obj(objective.get("development")).get("scenes"))
    scopes = _SCOPES | {value for value in scenes if _token(value)}
    probes = {
        key for key in _obj(objective.get("external_probe_limits")) if _token(key)
    }
    measures = (
        _MEASURES
        | probes
        | {key for key in _obj(objective.get("quality_limits")) if _token(key)}
        | {f"probe.{key}" for key in probes}
        | {f"probe.{key}.output_max_delta" for key in _PROBES}
    )
    public = [
        _row(row, graph_nodes, measures, scopes, probes)
        for row in [baseline, *attempts]
    ]
    if research:
        study = _signal_study(baseline, state["objective"])
        if study is not None:
            public[0]["evaluation"]["diagnostics"]["information_study"] = study
    known = {row["id"]: row for row in public}
    originals = {row["id"]: row for row in [baseline, *attempts]}
    for raw, row in zip(attempts, public[1:], strict=True):
        if research:
            _inquiry_context(raw, row, graph_nodes)
        evidence = raw.get("designEvidence")
        if evidence is not None:
            try:
                if research and "proposal" in raw:
                    actual = originals.get(row.get("parent"))
                    if not actual or design_evidence(raw, actual) != evidence:
                        continue
                validate_design_evidence(evidence, row, known.get(row.get("parent")))
            except (
                AttributeError,
                KeyError,
                TypeError,
                ValueError,
                RecursionError,
                OverflowError,
            ):
                continue
            row["designEvidence"] = deepcopy(evidence)
    return {
        "task": state["task"],
        "objective": objective,
        "baseline": public[0],
        "attempts": public[1:],
        "rounds": [None] * completed,
        "limits": {key: state["limits"][key] for key in ("rounds", "batch")},
    }
