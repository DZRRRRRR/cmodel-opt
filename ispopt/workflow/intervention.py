"""Bounded pointwise interventions on original integer return expressions."""

import ast
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from itertools import chain
from math import prod

from .lab_probe import _ALIASES as _STANDARD_ALIASES
from .oracle import (
    _SOURCE_BINARY,
    _active_node,
    _int32,
    _port_index,
    _source_term,
    _source_tree,
)
from .source_math import _I32, _int_range, _name, _ordered_nodes
from .theory_check import (
    _DEPTH_LIMIT,
    _NODE_LIMIT,
    _POINT_LIMIT,
    _UNARY_NAMES,
    _evaluate,
    _interval,
    _parse,
    _point_at,
)


_ALIASES = (*_STANDARD_ALIASES, "a", "b", "c", "d")
_MAX_NODES = 12
_MAX_PORTS = 128
_MAX_TOLERANCE = 2**32 - 1
_SPEC_FIELDS = {
    "nodes",
    "observe",
    "intervene",
    "bindings",
    "variables",
    "change",
    "model",
}
_UNIT = "observe_node_integer_units"
_LIMITS = (
    "original_single_return_int32_subset",
    "pointwise_same_level_zero_offset_internal_edges",
    "opaque_boundary_inputs_held_fixed",
    "challenge_from_same_declared_domain_not_independent_holdout",
)


class _Unavailable(ValueError):
    pass


def _require(condition, reason):
    if not condition:
        raise _Unavailable(reason)


def _integer(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def _integer_schema(minimum, maximum):
    return {"type": "integer", "minimum": minimum, "maximum": maximum}


def _object_schema(properties, *, minimum=None):
    result = {"type": "object", "properties": properties, "additionalProperties": False}
    if minimum is None:
        result["required"] = list(properties)
    else:
        result["minProperties"] = minimum
    return result


def schema():
    """Return the spec schema for a lead action of type intervene."""
    node = {"type": "string", "pattern": "^[A-Za-z_][A-Za-z0-9_]{0,31}$"}
    expression = {"type": "string", "minLength": 1, "maxLength": 512}
    ports = {
        "type": "array",
        "minItems": 1,
        "maxItems": _MAX_PORTS,
        "uniqueItems": True,
        "items": _object_schema(
            {"node": node, "port": _integer_schema(0, _MAX_PORTS - 1)}
        ),
    }
    axes = {
        "type": "array",
        "minItems": 2,
        "maxItems": 2,
        "items": _integer_schema(-32768, 32767),
    }
    return _object_schema(
        {
            "nodes": {
                "type": "array",
                "minItems": 2,
                "maxItems": _MAX_NODES,
                "uniqueItems": True,
                "items": node,
            },
            "observe": node,
            "intervene": node,
            "bindings": _object_schema(dict.fromkeys(_ALIASES, ports), minimum=1),
            "variables": _object_schema(dict.fromkeys(_ALIASES, axes), minimum=1),
            "change": {
                "oneOf": [
                    _object_schema(
                        {"kind": {"const": "fix"}, "value": _integer_schema(*_I32)}
                    ),
                    _object_schema(
                        {"kind": {"const": "replace"}, "expression": expression}
                    ),
                    _object_schema(
                        {"kind": {"const": "mask"}, "mask": _integer_schema(0, _I32[1])}
                    ),
                ]
            },
            "model": _object_schema(
                {
                    "baseline": expression,
                    "effect": {
                        "oneOf": [
                            expression,
                            _object_schema(
                                {
                                    "fit": {"const": "affine"},
                                    "variable": {"enum": list(_ALIASES)},
                                }
                            ),
                        ]
                    },
                    "tolerance": _integer_schema(0, _MAX_TOLERANCE),
                }
            ),
        }
    )


def describe():
    """Describe the bounded graph experiment to the lead researcher."""
    return {
        "target": (
            "Select 2 to 12 original map nodes on the read path to observe. Intervene "
            "on a proper ancestor of observe, not the observation itself. Automatic "
            "edges must stay at the same map level with zero dx/dy. Bind every other "
            "read as a boundary input using up to 12 aliases x/y/z/w/u/v/s/t/a/b/c/d "
            "and consumer node and "
            "zero-based port. Bind repeated uses of an identical spatial sample to "
            "the same alias. Boundaries are held fixed under intervention, including "
            "any spatial offsets, level changes, or coordinate ports bound this way."
        ),
        "change": (
            "Use fix with an integer value, replace with an integer expression over "
            "the boundary aliases, or mask with a nonnegative AND mask on a "
            "nonnegative node value. Declared formats must be respected in both runs."
        ),
        "model": (
            "Predict the baseline output and signed effect (after minus before) in "
            "observation-node integer units. Supply two bounded integer expressions "
            "over the boundary aliases, or request effect {fit: affine, variable: x} "
            "for a one-variable affine fit. Absolute tolerance applies to both errors. "
            "Zero predicted effect tests local invariance under the chosen intervention."
        ),
        "design": (
            "Two or more tuples are required. Up to 4096 are enumerated; larger "
            "domains receive up to 4096 deterministic samples covering both endpoints "
            "of each axis and a stratified interior. A deterministic disjoint challenge "
            "subset never participates in affine fitting. It comes from the same "
            "declared input domain, with no access to locked independent holdout. "
            "An isolated pass covers only the chosen original subgraph and checked "
            "boundary assignments, which need not be reachable in full frames."
        ),
    }


def _spec(spec):
    _require(type(spec) is dict and spec.keys() == _SPEC_FIELDS, "invalid_spec")
    names, target, intervention = spec["nodes"], spec["observe"], spec["intervene"]
    _require(
        type(names) is list
        and 2 <= len(names) <= _MAX_NODES
        and all(_name(name) for name in names)
        and len(set(names)) == len(names)
        and _name(target)
        and _name(intervention)
        and target in names
        and intervention in names
        and target != intervention,
        "invalid_subgraph",
    )
    ranges, bindings = spec["variables"], spec["bindings"]
    _require(
        type(ranges) is dict
        and type(bindings) is dict
        and ranges
        and ranges.keys() == bindings.keys()
        and ranges.keys() <= set(_ALIASES),
        "invalid_bindings",
    )
    axes, boundary = {}, {}
    for alias in _ALIASES:
        if alias not in ranges:
            continue
        bounds, ports = ranges[alias], bindings[alias]
        _require(
            type(bounds) is list
            and len(bounds) == 2
            and all(_integer(value, -32768, 32767) for value in bounds)
            and bounds[0] <= bounds[1]
            and type(ports) is list
            and 1 <= len(ports) <= _MAX_PORTS,
            "invalid_bindings",
        )
        axes[alias] = tuple(bounds)
        for port in ports:
            _require(
                type(port) is dict
                and port.keys() == {"node", "port"}
                and _name(port["node"])
                and port["node"] in names
                and _integer(port["port"], 0, _MAX_PORTS - 1),
                "invalid_bindings",
            )
            reference = (port["node"], port["port"])
            _require(reference not in boundary, "invalid_bindings")
            boundary[reference] = alias
    _require(
        prod(high - low + 1 for low, high in axes.values()) >= 2,
        "challenge_domain_too_small",
    )
    return axes, boundary


def _level(node):
    level = node.get("level", 0)
    _require(_integer(level, 0, 31), "unknown_node_mapping")
    return level


def _format(node):
    return (
        _int_range(node["bits"], node.get("signed", False)) if "bits" in node else _I32
    )


def _fits(bounds, limits):
    _require(limits[0] <= bounds[0] <= bounds[1] <= limits[1], "node_format_unproven")
    return bounds


@dataclass
class _Stage:
    tree: ast.expr
    reads: dict
    limits: tuple


def _edge(port, nodes, level):
    """Return the source and sample identity only for known source-edge declarations."""
    if type(port) is str:
        port = {"source": port}
    if type(port) is not dict or port.keys() - {"source", "dx", "dy"}:
        return None, None
    source, dx, dy = port.get("source"), port.get("dx", 0), port.get("dy", 0)
    if not _name(source) or not all(
        _integer(offset, -1024, 1024) for offset in (dx, dy)
    ):
        return None, None
    upstream = nodes.get(source)
    comparable = upstream is not None and upstream.get("kind", "map") == "map"
    same_level = comparable and _level(upstream) == level
    return (source if same_level and dx == dy == 0 else None), (source, level, dx, dy)


def _source_reads(node):
    tree = _source_tree(node.get("body"))
    ports = set()
    pending = [(tree, 1)]
    for _ in range(_NODE_LIMIT):
        if not pending:
            return tree, sorted(ports)
        item, depth = pending.pop()
        _require(depth <= _DEPTH_LIMIT, "reference_syntax_limit")
        if isinstance(item, ast.Subscript):
            index = _port_index(item)
            _require(index < len(node["inputs"]), "invalid_source_port")
            ports.add(index)
        elif isinstance(item, ast.Constant) and type(item.value) is int:
            continue
        elif isinstance(item, ast.UnaryOp) and type(item.op) in _UNARY_NAMES:
            pending.append((item.operand, depth + 1))
        elif isinstance(item, ast.BinOp) and type(item.op) in _SOURCE_BINARY:
            pending.extend(((item.left, depth + 1), (item.right, depth + 1)))
        else:
            raise _Unavailable("unsupported_reference_syntax")
    _require(not pending, "reference_syntax_limit")
    return tree, sorted(ports)


def _read_edges(name, node, indices, nodes):
    level = _level(node)
    for index in indices:
        port = node["inputs"][index]
        local, identity = _edge(port, nodes, level)
        source = port.get("source") if type(port) is dict else port
        yield source, local, identity or (name, index)


def _incoming(name, upstream, nodes, reads, edges):
    available, limited = "structurally_available", "limited"
    item = {
        "source": upstream,
        "independent_boundary_dimensions": None,
        "status": limited,
    }
    if reads[name] is None or reads[upstream] is None:
        return {**item, "reason": "reference_syntax_unsupported"}
    if any(nodes[key].get("kind", "map") != "map" for key in (name, upstream)):
        return {**item, "reason": "non_map_stage"}
    try:
        for key in (name, upstream):
            _format(nodes[key])
        before, after = edges[name], edges[upstream]
        if before is None or after is None:
            raise _Unavailable("unknown_node_mapping")
    except ValueError:
        return {**item, "reason": "unknown_node_mapping_or_format"}
    if not any(local == upstream for _, local, _ in before):
        return {**item, "reason": "cross_scale_or_offset_edge"}
    boundaries = {identity for _, _, identity in after}
    boundaries.update(identity for _, local, identity in before if local != upstream)
    dimensions = len(boundaries)
    item["independent_boundary_dimensions"] = dimensions
    if dimensions == 0:
        return {**item, "reason": "no_variable_boundaries"}
    if dimensions > len(_ALIASES):
        return {**item, "reason": "boundary_dimension_limit"}
    return {**item, "status": available, "reason": None}


def capabilities(graph, *, replay_sources=()):
    """Describe static pair structure over the declared output ancestry."""
    result = {
        "alias_limit": len(_ALIASES),
        "sample_limit": _POINT_LIMIT,
        "scope": "static_original_graph_only",
        "nodes": [],
    }
    if (
        type(graph) is not dict
        or type(graph.get("nodes")) is not list
        or not 1 <= len(graph["nodes"]) <= 128
        or any(
            type(node) is not dict
            or type(node.get("inputs", [])) is not list
            or len(node.get("inputs", [])) > _MAX_PORTS
            for node in graph["nodes"]
        )
    ):
        return result
    nodes, active = _ordered_nodes(
        {
            "version": 1,
            **graph,
            "nodes": [
                {
                    **node,
                    "inputs": [
                        {"source": port} if type(port) is str else port
                        for port in node.get("inputs", [])
                    ],
                }
                for node in graph["nodes"]
            ],
        }
    )
    reads, reasons, edges = {}, {}, {}
    for name in nodes:
        if name not in active:
            continue
        node = nodes[name]
        try:
            _, reads[name] = _source_reads(node)
        except _Unavailable as error:
            reads[name], reasons[name] = None, str(error)
        except ValueError:
            reads[name], reasons[name] = None, "unsupported_reference_syntax"
        try:
            edges[name] = list(_read_edges(name, node, reads[name] or (), nodes))
        except ValueError:
            edges[name] = None
    for name, indices in reads.items():
        node = nodes[name]
        candidates = sorted(
            {
                port["source"]
                for index, port in enumerate(node["inputs"])
                if (indices is None or index in indices)
                and type(port) is dict
                and type(port.get("source")) is str
                and port["source"] in active
            }
        )
        incoming = [
            _incoming(name, source, nodes, reads, edges) for source in candidates
        ]
        usable = any(pair["status"] == "structurally_available" for pair in incoming)
        reason = (
            reasons.get(name)
            or ("non_map_stage" if node.get("kind", "map") != "map" else None)
            or (incoming[0]["reason"] if incoming else "no_readable_internal_source")
        )
        next_evidence = "whole_graph"
        if (
            indices
            and len(indices) <= len(_STANDARD_ALIASES)
            and node.get("kind", "map") == "map"
        ):
            next_evidence = "node_reference"
        if name in replay_sources:
            next_evidence = "development_intervention"
        result["nodes"].append(
            {
                "node": name,
                "reference_syntax": "unsupported" if indices is None else "readable",
                "reference_reason": reasons.get(name),
                "local_intervention": "structurally_available" if usable else "limited",
                "reason": None if usable else reason,
                "incoming": incoming,
                "next_evidence": "local_intervention" if usable else next_evidence,
            }
        )
    return result


def _subgraph(graph, spec, axes, boundary):
    target, selected = spec["observe"], set(spec["nodes"])
    _active_node(graph, target)
    original = {row["id"]: row for row in graph["nodes"]}
    stages, seen, bindings = {}, set(), {}

    def visit(name):
        if name in stages:
            return
        node = original.get(name)
        _require(
            node is not None and node.get("kind", "map") == "map", "unsupported_node"
        )
        tree, indices = _source_reads(node)
        level, limits = _level(node), _format(node)
        inputs = node.get("inputs", [])
        reads = {}
        for index in indices:
            port = inputs[index]
            local, identity = _edge(port, original, level)
            reference = (name, index)
            if local in selected:
                _require(reference not in boundary, "boundary_masks_internal_edge")
                visit(local)
                reads[f"p{index}"] = "node", local
                continue
            _require(reference in boundary, "boundary_binding_required")
            alias = boundary[reference]
            if identity is not None:
                _require(
                    bindings.setdefault(identity, alias) == alias,
                    "conflicting_boundary_aliases",
                )
                source = original.get(identity[0])
                if source is not None:
                    _fits(axes[alias], _format(source))
            seen.add(reference)
            reads[f"p{index}"] = "boundary", alias
        stages[name] = _Stage(tree, reads, limits)

    visit(target)
    _require(stages.keys() == selected, "subgraph_not_on_observed_read_path")
    _require(seen == boundary.keys(), "unused_boundary_binding")
    return stages


def _change(change, axes):
    _require(type(change) is dict, "invalid_change")
    kind = change.get("kind")
    if kind == "fix" and change.keys() == {"kind", "value"}:
        value = change["value"]
        _require(_integer(value, *_I32), "invalid_change")
        return kind, value, (value, value)
    if kind == "replace" and change.keys() == {"kind", "expression"}:
        term = _parse(change["expression"], axes)
        return kind, term, _int32(term, axes)
    if kind == "mask" and change.keys() == {"kind", "mask"}:
        mask = change["mask"]
        _require(_integer(mask, 0, _I32[1]), "invalid_change")
        return kind, mask, None
    raise _Unavailable("invalid_change")


def _compile(stages, axes, modified=None):
    terms, ranges = {}, {}
    for name, stage in stages.items():
        inputs = {
            port: (ranges if kind == "node" else axes)[source]
            for port, (kind, source) in stage.reads.items()
        }
        indices = {int(port[1:]): port for port in inputs}
        term = _source_term(stage.tree, inputs, indices)
        bounds = _int32(term, inputs)
        if modified is not None and name == modified[0]:
            kind, mask, replacement = modified[1]
            if kind == "mask":
                _require(bounds[0] >= 0, "mask_requires_nonnegative_value")
                bounds = (0, min(bounds[1], mask))
            else:
                bounds = replacement
        ranges[name] = _fits(bounds, stage.limits)
        terms[name] = term
    return terms


def _simulate(stages, terms, sample, modified=None):
    values = {}
    for name, stage in stages.items():
        if modified is not None and name == modified[0]:
            kind, replacement, _ = modified[1]
            if kind != "mask":
                values[name] = (
                    replacement if kind == "fix" else _evaluate(replacement, sample)
                )
                continue
        inputs = {
            port: (values if kind == "node" else sample)[source]
            for port, (kind, source) in stage.reads.items()
        }
        value = _evaluate(terms[name], inputs)
        if modified is not None and name == modified[0]:
            value &= modified[1][1]
        values[name] = value
    return values


def _model(raw, axes):
    _require(
        type(raw) is dict
        and raw.keys() == {"baseline", "effect", "tolerance"}
        and _integer(raw["tolerance"], 0, _MAX_TOLERANCE),
        "invalid_model",
    )
    baseline = _parse(raw["baseline"], axes)
    _interval(baseline, axes)
    effect = raw["effect"]
    if type(effect) is str:
        term = _parse(effect, axes)
        _interval(term, axes)
        return baseline, term, None, raw["tolerance"]
    _require(
        type(effect) is dict
        and effect.keys() == {"fit", "variable"}
        and effect["fit"] == "affine"
        and type(effect["variable"]) is str
        and effect["variable"] in axes,
        "invalid_model",
    )
    return baseline, None, effect["variable"], raw["tolerance"]


@dataclass(frozen=True)
class _Point:
    inputs: dict
    original: int
    intervened: int

    @property
    def effect(self):
        return self.intervened - self.original


def _split(points):
    modeling, challenge = [], []
    for start in range(0, len(points), 4):
        block = points[start : start + 4]
        position = sha256(start.to_bytes(2, "big")).digest()[0] % len(block)
        # Always keep at least one modeling row; leave trailing singleton in modeling.
        challenge.extend(block[position : position + 1] if len(block) > 1 else ())
        modeling.extend(
            row
            for index, row in enumerate(block)
            if len(block) == 1 or index != position
        )
    return modeling, challenge


def _points(axes, size):
    if len(axes) <= 8 or size <= _POINT_LIMIT:
        from .lab_experiment import _grid

        yield from _grid(axes, size)
        return
    middle = tuple((low + high) // 2 for low, high in axes)
    anchors = (
        (*middle[:axis], endpoint, *middle[axis + 1 :])
        for axis, bounds in enumerate(axes)
        for endpoint in bounds
    )

    def stratified():
        for index in range(_POINT_LIMIT):
            stratum = index * 2531 % _POINT_LIMIT
            low = stratum * size // _POINT_LIMIT
            high = (stratum + 1) * size // _POINT_LIMIT
            seed = int.from_bytes(sha256(stratum.to_bytes(2, "big")).digest(), "big")
            yield _point_at(low + seed % (high - low), axes)

    seen = set()
    for point in chain((middle,), anchors, stratified()):
        if point not in seen:
            seen.add(point)
            yield point
            if len(seen) == _POINT_LIMIT:
                return


def _fit(points, variable):
    count = len(points)
    xs = [point.inputs[variable] for point in points]
    ys = [point.effect for point in points]
    total_x, total_y = sum(xs), sum(ys)
    denominator = count * sum(x * x for x in xs) - total_x**2
    _require(denominator > 0, "insufficient_modeling_variation")
    slope = Fraction(
        count * sum(x * y for x, y in zip(xs, ys)) - total_x * total_y, denominator
    )
    intercept = (total_y - slope * total_x) / count
    return slope, intercept


def _number(value):
    if isinstance(value, Fraction) and value.denominator != 1:
        return {"numerator": value.numerator, "denominator": value.denominator}
    return int(value)


def _measure(points, baseline, predict_effect, tolerance):
    direction = {"decreased": 0, "unchanged": 0, "increased": 0}
    effects = []
    witnesses = {"baseline": None, "effect": None}
    maxima = {"baseline": -1, "effect": -1}
    violations = 0
    for point in points:
        predicted_baseline = _evaluate(baseline, point.inputs)
        predicted_effect = predict_effect(point.inputs)
        delta = point.effect
        effects.append(delta)
        direction[
            "decreased" if delta < 0 else "increased" if delta > 0 else "unchanged"
        ] += 1
        baseline_residual, effect_residual = (
            point.original - predicted_baseline,
            delta - predicted_effect,
        )
        residuals = {"baseline": baseline_residual, "effect": effect_residual}
        violations += max(map(abs, residuals.values())) > tolerance
        for kind, residual in residuals.items():
            previous = witnesses[kind]
            if abs(residual) > maxima[kind] or (
                abs(residual) == maxima[kind]
                and abs(delta) > abs(previous["observed_effect"])
            ):
                maxima[kind] = abs(residual)
                witnesses[kind] = {
                    "inputs": point.inputs,
                    "original": point.original,
                    "intervened": point.intervened,
                    "observed_effect": delta,
                    "predicted_baseline": predicted_baseline,
                    "predicted_effect": _number(predicted_effect),
                    "residual": _number(residual),
                }
    return {
        "checked": len(points),
        "violations": violations,
        "effect_range": [min(effects), max(effects)],
        "direction": direction,
        "max_baseline_error": _number(maxima["baseline"]),
        "max_effect_error": _number(maxima["effect"]),
        "worst": witnesses,
    }


def run(graph, spec):
    """Measure a subgraph under a local intervention, with separate challenge evidence."""
    try:
        axes, boundary = _spec(spec)
        stages = _subgraph(graph, spec, axes, boundary)
        modified = (spec["intervene"], _change(spec["change"], axes))
        reference, intervention = (
            _compile(stages, axes),
            _compile(stages, axes, modified),
        )
        baseline, term, variable, tolerance = _model(spec["model"], axes)
        size = prod(high - low + 1 for low, high in axes.values())
        target = spec["observe"]
        points = []
        for values in _points(tuple(axes.values()), size):
            inputs = dict(zip(axes, values))
            original = _simulate(stages, reference, inputs)[target]
            intervened = _simulate(stages, intervention, inputs, modified)[target]
            points.append(_Point(inputs, original, intervened))
        modeling, challenge = _split(points)
        fit = None
        if variable is not None:
            slope, intercept = _fit(modeling, variable)
            fit = {
                "variable": variable,
                "slope": _number(slope),
                "intercept": _number(intercept),
            }

            def predict(inputs):
                return slope * inputs[variable] + intercept
        else:

            def predict(inputs):
                return _evaluate(term, inputs)

        model_result = _measure(modeling, baseline, predict, tolerance)
        challenge_result = _measure(challenge, baseline, predict, tolerance)
    except _Unavailable as error:
        return {
            "status": "unavailable",
            "checked": 0,
            "source": None,
            "reason": str(error),
        }
    except (ValueError, KeyError, OverflowError, RecursionError):
        return {
            "status": "unavailable",
            "checked": 0,
            "source": None,
            "reason": "unestablished_semantics",
        }

    violations = model_result["violations"] + challenge_result["violations"]
    return {
        "status": "counterexample" if violations else "supported",
        "checked": len(points),
        "source": "graph_exhaustive" if size <= _POINT_LIMIT else "graph_sampled",
        "domain_size": size,
        "units": _UNIT,
        "tolerance": tolerance,
        "violations": violations,
        "scope": list(_LIMITS),
        "fit": fit,
        "modeling": model_result,
        "challenge": challenge_result,
    }
