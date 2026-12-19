"""Compare an analyst's integer program with locally derived reference outputs."""

from hashlib import sha256
from itertools import product
from math import prod, sqrt
from statistics import fmean

from ispopt.explore.engine import fingerprint

from . import lab_probe, lab_program, oracle, science
from .theory_check import _evaluate, _MAX_ERROR, _POINT_LIMIT, _point_at, _points


def describe():
    return {
        "language": lab_program.describe(),
        "target": (
            "Choose node to compare directly against an active original C single-return "
            "integer expression. Bind ALL referenced ports once (e.g. x to p[0]) and "
            "give inclusive signed 16-bit [min,max] per alias. Up to 4096 input tuples "
            "are exhaustively enumerated, larger domains use 4096 deterministic samples. "
            "Declared port and return formats must accommodate the domain. A sum node "
            "panel compares individual signed 32-bit contributions. "
            "Choose trace only when probe.available, binding aliases to distinct allowed "
            "input columns. Every supplied row is checked against original_output. "
            "The reference and the row number are never program inputs. Rows are independent."
        ),
        "revision": (
            "Set a nonnegative local absolute error tolerance, normally 0. To assess a "
            "repair, cite the previous program in parents and keep target and tolerance "
            "identical. The latest program parent is compared point by point. An unavailable "
            "program has no measured outcome: correct the program or change the question. "
            "A failed program does not disprove a different program it was compared to. "
            "Passing here covers only the tested inputs, never whole-IP quality or cost."
        ),
    }


def fields():
    bindings = {
        "type": "object",
        "minProperties": 1,
        "properties": {
            alias: {"type": "string", "maxLength": 64} for alias in lab_probe._ALIASES
        },
        "additionalProperties": False,
    }
    axes = {
        "type": "object",
        "minProperties": 1,
        "properties": {
            alias: {
                "type": "array",
                "minItems": 2,
                "maxItems": 2,
                "items": {"type": "integer", "minimum": -32768, "maximum": 32767},
            }
            for alias in lab_probe._ALIASES
        },
        "additionalProperties": False,
    }
    return {
        "code": {"type": "string", "minLength": 1, "maxLength": lab_program.MAX_SOURCE},
        "tolerance": {"type": "integer", "minimum": 0, "maximum": _MAX_ERROR},
        "target": {
            "oneOf": [
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["kind", "node", "bindings", "variables"],
                    "properties": {
                        "kind": {"const": "node"},
                        "node": {"type": "string"},
                        "bindings": bindings,
                        "variables": axes,
                    },
                },
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["kind", "bindings"],
                    "properties": {"kind": {"const": "trace"}, "bindings": bindings},
                },
            ]
        },
    }


def _grid(axes, size):
    if len(axes) <= 4 or size <= _POINT_LIMIT:
        yield from _points(axes, size)
        return
    # In eight dimensions even five anchors per axis would crowd out the interior.
    # Keep all corners and the centre, then sample disjoint flattened strata.
    middle = tuple((lo + hi) // 2 for lo, hi in axes)
    seen = {middle}
    yield middle
    for point in product(*axes):
        if point not in seen:
            seen.add(point)
            yield point
    for i in range(_POINT_LIMIT):
        stratum = i * 2531 % _POINT_LIMIT
        start = stratum * size // _POINT_LIMIT
        stop = (stratum + 1) * size // _POINT_LIMIT
        random_bits = sha256(stratum.to_bytes(2, "big")).digest()
        point = _point_at(
            start + int.from_bytes(random_bits, "big") % (stop - start), axes
        )
        if point not in seen:
            seen.add(point)
            yield point
            if len(seen) == _POINT_LIMIT:
                return


def _cases(graph, local, target):
    if type(target) is not dict:
        raise ValueError("provide a node or trace target")
    bindings = target.get("bindings")
    if (
        type(bindings) is not dict
        or not bindings
        or not bindings.keys() <= set(lab_probe._ALIASES)
        or not all(
            type(value) is str and 1 <= len(value) <= 64 for value in bindings.values()
        )
        or len(set(bindings.values())) != len(bindings)
    ):
        raise ValueError("bind one to eight aliases to distinct inputs")
    if target.get("kind") == "trace" and target.keys() == {"kind", "bindings"}:
        names, rows = lab_probe._trace(local)
        if any(column not in names[:-1] for column in bindings.values()):
            raise ValueError("bind only declared input columns, never original_output")
        columns = {name: names.index(value) for name, value in bindings.items()}
        samples = [{name: row[i] for name, i in columns.items()} for row in rows]
        return "development_trace", len(rows), samples, [row[-1] for row in rows]
    if target.get("kind") != "node" or target.keys() != {
        "kind",
        "node",
        "bindings",
        "variables",
    }:
        raise ValueError("specify only the required fields for a node or trace")
    ranges = target["variables"]
    if type(ranges) is not dict or ranges.keys() != bindings.keys():
        raise ValueError("declare one range per bound port")
    variables = {}
    for name in lab_probe._ALIASES:
        if name not in ranges:
            continue
        value = ranges[name]
        if (
            type(value) is not list
            or len(value) != 2
            or any(type(v) is not int for v in value)
            or not -32768 <= value[0] <= value[1] <= 32767
        ):
            raise ValueError("each variable needs an inclusive signed 16-bit range")
        variables[name] = tuple(value)
    term = oracle.local_reference(graph, target["node"], bindings, variables)
    axes = tuple(variables.values())
    size = prod(hi - lo + 1 for lo, hi in axes)
    samples = [dict(zip(variables, point, strict=True)) for point in _grid(axes, size)]
    source = "source_sampled" if size > _POINT_LIMIT else "source_exhaustive"
    return source, size, samples, [_evaluate(term, row) for row in samples]


def _predictions(proposal, samples):
    if proposal.get("action") != "science":
        return lab_program.evaluate(proposal["code"], samples)
    columns = {name: [row[name] for row in samples] for name in samples[0]}
    actual = science.evaluate(proposal["code"], columns)
    # An exactly integral vector has the same identity across both engines.
    return [
        int(value) if type(value) is float and value.is_integer() else value
        for value in actual
    ]


def _violations(actual, expected, tolerance):
    failed = set()
    for i, (value, reference) in enumerate(zip(actual, expected, strict=True)):
        if type(value) is float:
            # Subtracting first in binary64 can erase a small residual above
            # an integer gate (for example abs(-1e-20 - 1) rounds to 1).
            numerator, denominator = value.as_integer_ratio()
            exceeds = abs(numerator - reference * denominator) > tolerance * denominator
        else:
            exceeds = abs(value - reference) > tolerance
        if exceeds:
            failed.add(i)
    return failed


def _compare(parent, panel, samples, expected, now, tolerance):
    previous = parent["evidence"]
    base = {"parent": parent["id"]}
    if previous["status"] == "unavailable":
        return {**base, "status": "no_previous_reading"}
    if previous["panel"] != panel:
        return {**base, "status": "different_target_or_tolerance"}
    # Re-evaluate one bounded local control. No model, compilation or adapter calls.
    control = (
        previous["reused"]
        if parent["proposal"]["action"] == "transfer"
        else parent["proposal"]
    )
    before = _predictions(control, samples)
    if fingerprint(before) != previous["outputDigest"]:
        raise ValueError("cannot reproduce the parent program")
    failed = _violations(before, expected, tolerance)
    return {
        **base,
        "status": "paired",
        "fixed": len(failed - now),
        "regressed": len(now - failed),
        "still_failing": len(now & failed),
        "both_pass": len(samples) - len(now | failed),
        "previous_max_error": previous["max_error"],
    }


def run(graph, local, proposal, records):
    """An invalid program returns a repairable diagnostic, never a partial pass."""
    tolerance = proposal["tolerance"]
    try:
        if type(tolerance) is not int or not 0 <= tolerance <= _MAX_ERROR:
            raise ValueError("tolerance must be a nonnegative integer up to 2^64-1")
        source, size, samples, expected = _cases(graph, local, proposal["target"])
        actual = _predictions(proposal, samples)
        residuals = [a - b for a, b in zip(actual, expected, strict=True)]
        errors = list(map(abs, residuals))
        failed = _violations(actual, expected, tolerance)
        worst = max(range(len(errors)), key=lambda i: (errors[i], i in failed))
        panel = fingerprint([proposal["target"], tolerance, samples, expected])
        result = {
            "status": "counterexample" if failed else "supported",
            "checked": len(samples),
            "domain_size": size,
            "source": source,
            "max_error": errors[worst],
            "sum_absolute_error": sum(errors),
            "violating_rows": len(failed),
            "panel": panel,
            "outputDigest": fingerprint(actual),
            "witness": None
            if not failed
            else {
                "row": worst,
                "inputs": samples[worst],
                "reference": expected[worst],
                "alternative": actual[worst],
                "error": errors[worst],
            },
            "scope": "tested_local_inputs_only_no_engineering_measurement",
        }
        if proposal.get("action") == "science":
            result["residuals"] = {
                "mean_error": fmean(residuals),
                "mae": fmean(errors),
                "rmse": sqrt(fmean(error * error for error in errors)),
            }
            result["panel_type"] = {
                "development_trace": "ordered_development_observations",
                "source_exhaustive": "exhaustive_node_grid",
                "source_sampled": "sampled_node_grid",
            }[source]
        for parent in reversed(records):
            if parent["id"] in proposal["parents"] and parent["proposal"]["action"] in (
                "program",
                "science",
                "transfer",
            ):
                result["comparison"] = _compare(
                    parent, panel, samples, expected, failed, tolerance
                )
                break
        return result
    except ValueError as error:
        return {
            "status": "unavailable",
            "reason": str(error),
            "checked": 0,
            "source": None,
        }
