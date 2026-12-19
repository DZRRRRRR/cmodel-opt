"""Bounded, sample-only probes over an approved original development trace."""

from collections import Counter
from dataclasses import dataclass
import operator

from .information import _validated
from .model_context import _obj, _public_name, _token
from .theory_check import _MAX_ERROR, _TEXT_LIMIT, _evaluate, _parse


_ALIASES = ("x", "y", "z", "w", "u", "v", "s", "t")
_KINDS = ("collisions", "prediction", "extremes", "coverage")
_COMPARISONS = {
    "eq": operator.eq,
    "ne": operator.ne,
    "lt": operator.lt,
    "le": operator.le,
    "gt": operator.gt,
    "ge": operator.ge,
}
_MAX_KEYS = 4
_MAX_FILTERS = 4
_MAX_EXAMPLES = 4
_MAX_GROUPS = 8
_OUTPUT = "original_output"
_SCOPE = "original_development_trace_only"
_LIMITATIONS = (
    "observations_do_not_establish_population_quality_or_equivalence",
    "realization_and_cost_unmeasured",
)


def schema():
    """Return the probe parameters accepted by the research action."""
    expression = {"type": "string", "minLength": 1, "maxLength": _TEXT_LIMIT}
    return {
        "type": "object",
        "required": ["kind", "bindings", "expressions"],
        "additionalProperties": False,
        "properties": {
            "kind": {"enum": list(_KINDS)},
            "bindings": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    name: {"type": "string", "maxLength": 64} for name in _ALIASES
                },
            },
            "expressions": {
                "type": "array",
                "maxItems": _MAX_KEYS,
                "items": expression,
            },
            "tolerance": {"type": "integer", "minimum": 0, "maximum": _MAX_ERROR},
            "where": {
                "type": "array",
                "maxItems": _MAX_FILTERS,
                "items": {
                    "type": "object",
                    "required": ["left", "operator", "right"],
                    "additionalProperties": False,
                    "properties": {
                        "left": expression,
                        "operator": {"enum": list(_COMPARISONS)},
                        "right": expression,
                    },
                },
            },
            "group_by": expression,
        },
    }


def _trace(context):
    baseline = _obj(_obj(context).get("baseline"))
    raw = _obj(_obj(baseline.get("diagnostics")).get("information_trace"))
    if not raw:
        raise ValueError("missing_original_development_trace")
    names = _obj(context.get("objective")).get("information_columns")
    if (
        baseline.get("passes") is not True
        or baseline.get("exact") is not True
        or not isinstance(names, list)
        or not 2 <= len(names) <= 9
        or any(not _token(name) or not _public_name(name) for name in names)
        or len(set(names)) != len(names)
        or names[-1] != _OUTPUT
        or type(raw.get("version")) is not int
        or raw["version"] != 1
        or raw.get("columns") != names
    ):
        raise ValueError("trace_contract_mismatch")
    rows = _validated(raw.get("rows"))
    if rows is None or len(rows[0]) != len(names):
        raise ValueError("invalid_trace_rows")
    return names, rows


def describe(context):
    """Expose the available columns and probe contract without passing trace rows."""
    try:
        names, rows = _trace(context)
    except ValueError as error:
        return {
            "available": False,
            "status": "unavailable",
            "scope": _SCOPE,
            "reason": str(error),
        }
    return {
        "available": True,
        "status": "available",
        "scope": _SCOPE,
        "rows": len(rows),
        "columns": list(names),
        "bindable_columns": list(names[:-1]),
        "observed_ranges": {
            name: [min(values), max(values)]
            for name, values in zip(names, zip(*rows), strict=True)
        },
        "semantics": (
            "Bind up to eight aliases x,y,z,w,u,v,s,t to distinct declared signal "
            "columns. original_output is the fixed reference and cannot be bound. "
            "Expressions allow signed 64-bit integers, parentheses, Python integer "
            "precedence, + - * // % << >> & | ^, unary + -, abs, min/max with 2 to "
            "4 arguments, and trunc_div. // rounds down, % takes the divisor's sign "
            "when nonzero, >> is arithmetic, and trunc_div rounds toward zero. "
            "Observed inputs are signed 32-bit. Each intermediate must fit signed "
            "64 bits without wraparound, divisors "
            "must be nonzero and shift counts must be in 0..63. Expressions are "
            "checked on every supplied row, including rows outside the slice. "
            "where is a conjunction of integer comparisons. group_by stratifies the "
            "selected rows and does not change the overall probe. Prediction and "
            "extremes take one expression. Collisions and coverage use zero to "
            "four expressions as a joint key. A collision fails when the smallest "
            "possible worst-case integer error for a deterministic predictor from "
            "that key exceeds tolerance. Prediction fails when absolute error "
            "exceeds tolerance. Tolerance defaults to zero. Full and excluded "
            "summaries expose outcomes a slice can conceal. An empty selected "
            "slice is unavailable. Extremes and coverage are descriptive probes."
        ),
    }


@dataclass(frozen=True)
class _Probe:
    kind: str
    bindings: dict
    expressions: tuple
    tolerance: int
    filters: tuple
    group_by: object


def _parse_probe(spec, columns):
    fields = {"kind", "bindings", "expressions", "tolerance", "where", "group_by"}
    if (
        type(spec) is not dict
        or not {"kind", "bindings", "expressions"} <= spec.keys() <= fields
        or spec.get("kind") not in _KINDS
    ):
        raise ValueError("invalid probe parameters")
    bindings = spec["bindings"]
    if (
        type(bindings) is not dict
        or not bindings.keys() <= set(_ALIASES)
        or any(column not in columns for column in bindings.values())
        or len(set(bindings.values())) != len(bindings)
    ):
        raise ValueError("bind aliases to distinct input columns from the trace")
    bindings = {alias: columns.index(column) for alias, column in bindings.items()}
    kind = spec["kind"]
    formulas = spec["expressions"]
    if type(formulas) is not list or not (
        len(formulas) == 1
        if kind in ("prediction", "extremes")
        else len(formulas) <= _MAX_KEYS
    ):
        raise ValueError("invalid expression count for this probe kind")
    tolerance = spec.get("tolerance", 0)
    if type(tolerance) is not int or not 0 <= tolerance <= _MAX_ERROR:
        raise ValueError("invalid nonnegative integer tolerance")
    if kind in ("extremes", "coverage") and "tolerance" in spec:
        raise ValueError("tolerance applies only to collisions and prediction")
    where = spec.get("where", [])
    if type(where) is not list or len(where) > _MAX_FILTERS:
        raise ValueError("invalid slice filters")
    filters = []
    for item in where:
        if (
            type(item) is not dict
            or item.keys() != {"left", "operator", "right"}
            or type(item["operator"]) is not str
            or item["operator"] not in _COMPARISONS
        ):
            raise ValueError("invalid slice comparison")
        filters.append(
            (
                _parse(item["left"], bindings),
                _COMPARISONS[item["operator"]],
                _parse(item["right"], bindings),
            )
        )
    return _Probe(
        kind,
        bindings,
        tuple(_parse(formula, bindings) for formula in formulas),
        tolerance,
        tuple(filters),
        _parse(spec["group_by"], bindings) if "group_by" in spec else None,
    )


@dataclass(frozen=True)
class _Observation:
    index: int
    values: tuple
    original: int
    selected: bool
    group: int | None


def _observe(probe, rows):
    for index, row in enumerate(rows):
        inputs = {alias: row[col] for alias, col in probe.bindings.items()}
        values = tuple(
            _evaluate(expression, inputs) for expression in probe.expressions
        )
        comparisons = [
            compare(_evaluate(left, inputs), _evaluate(right, inputs))
            for left, compare, right in probe.filters
        ]
        group = (
            _evaluate(probe.group_by, inputs) if probe.group_by is not None else None
        )
        yield _Observation(index, values, row[-1], all(comparisons), group)


def _buckets(rows):
    buckets = {}
    for row in rows:
        buckets.setdefault(row.values, []).append(row)
    return buckets


def _coverage(buckets):
    counts = Counter(map(len, buckets.values()))
    return {
        "distinct_keys": len(buckets),
        "singleton_keys": counts[1],
        "repeated_keys": len(buckets) - counts[1],
        "largest_bucket": max(counts, default=0),
    }


def _sample(row):
    return {"row": row.index, "value": row.values[0]}


def _value(row):
    return row.values[0]


def _collisions(buckets, tolerance):
    witness = None
    max_gap = 0
    failures = 0
    for key, rows in buckets.items():
        low = min(rows, key=lambda row: row.original)
        high = max(rows, key=lambda row: row.original)
        gap = high.original - low.original
        bound = (gap + 1) // 2
        failures += bound > tolerance
        if gap > max_gap:
            max_gap = gap
            witness = {
                "key": list(key),
                "low": {"row": low.index, "original": low.original},
                "high": {"row": high.index, "original": high.original},
                "rows": len(rows),
            }
    return {
        "max_output_gap": max_gap,
        "min_worst_case_error": (max_gap + 1) // 2,
        "violating_keys": failures,
        "widest_collision": witness,
    }


def _prediction(rows, tolerance):
    errors = [abs(row.values[0] - row.original) for row in rows]
    worst = max(range(len(rows)), key=errors.__getitem__, default=None)
    sample = rows[worst] if worst is not None else None
    return {
        "max_error": errors[worst] if worst is not None else None,
        "sum_absolute_error": sum(errors),
        "violating_rows": sum(error > tolerance for error in errors),
        "worst": (
            {**_sample(sample), "original": sample.original, "error": errors[worst]}
            if sample is not None
            else None
        ),
    }


def _summary(probe, rows):
    result = {"rows": len(rows)}
    if probe.kind in ("collisions", "coverage"):
        buckets = _buckets(rows)
        result.update(_coverage(buckets))
        if probe.kind == "collisions":
            result.update(_collisions(buckets, probe.tolerance))
    elif probe.kind == "prediction":
        result.update(_prediction(rows, probe.tolerance))
    else:
        result.update(
            min=_sample(min(rows, key=_value)) if rows else None,
            max=_sample(max(rows, key=_value)) if rows else None,
        )
    return result


def _blind_keys(selected, excluded):
    missing = _buckets(excluded)
    for key in set(row.values for row in selected):
        missing.pop(key, None)
    examples = sorted(missing.items(), key=lambda item: (-len(item[1]), item[0]))
    return {
        "unseen_keys": len(missing),
        "rows_with_unseen_keys": sum(map(len, missing.values())),
        "examples": [
            {"key": list(key), "rows": len(rows), "row": rows[0].index}
            for key, rows in examples[:_MAX_EXAMPLES]
        ],
    }


def _groups(probe, rows):
    groups = {}
    for row in rows:
        groups.setdefault(row.group, []).append(row)
    summaries = [
        {"group": group, **_summary(probe, members)}
        for group, members in groups.items()
    ]
    summaries.sort(
        key=lambda item: (
            -item.get("violating_rows", item.get("violating_keys", 0)),
            -item["rows"],
            item["group"],
        )
    )
    return {
        "total": len(summaries),
        "omitted": max(0, len(summaries) - _MAX_GROUPS),
        "examples": summaries[:_MAX_GROUPS],
    }


def run(context, spec):
    """Run one declarative probe with no access beyond the provided context."""
    result = {
        "status": "unavailable",
        "checked": 0,
        "scope": _SCOPE,
        "limitations": list(_LIMITATIONS),
    }
    try:
        names, rows = _trace(context)
        probe = _parse_probe(spec, names[:-1])
    except ValueError as error:
        return {**result, "reason": str(error)}
    observations = []
    try:
        observations.extend(_observe(probe, rows))
    except ValueError as error:
        return {
            **result,
            "kind": probe.kind,
            "checked": len(observations),
            "invalid_expression_row": len(observations),
            "reason": str(error),
        }

    selected = [row for row in observations if row.selected]
    excluded = [row for row in observations if not row.selected]
    chosen = _summary(probe, selected)
    full = _summary(probe, observations)
    result.update(
        kind=probe.kind,
        checked=len(observations),
        selected=chosen,
        full=full,
        excluded=_summary(probe, excluded),
    )
    if probe.kind in ("collisions", "coverage"):
        result["blind_keys"] = _blind_keys(selected, excluded)
    if probe.kind == "collisions":
        result["limitations"].append("singleton_keys_do_not_test_collisions")
    if probe.group_by is not None:
        result["groups"] = _groups(probe, selected)
    if probe.kind in ("collisions", "prediction"):
        result["tolerance"] = probe.tolerance
        failures = "violating_keys" if probe.kind == "collisions" else "violating_rows"
        result["slice_hides_violations"] = not chosen[failures] and bool(full[failures])
    if not selected:
        return {**result, "reason": "empty_selected_slice"}
    failed = chosen.get("violating_keys", 0) or chosen.get("violating_rows", 0)
    return {**result, "status": "counterexample" if failed else "supported"}
