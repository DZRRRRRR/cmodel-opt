"""Validate and read trusted, paired development intervention measurements."""

import re

from ispopt.explore.engine import fingerprint

from .lab_probe import _ALIASES
from .theory_check import _MAX_ERROR, _TEXT_LIMIT, _evaluate, _parse


DIAGNOSTIC = "development_interventions"
_SCOPE = "paired_development_replay_only"
_SPLITS = ("development", "challenge")
_NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,31}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_OPAQUE = re.compile(r"[a-f0-9]{24}")
_I32 = (-(2**31), 2**31 - 1)
_RAW_KEYS = {"version", "graph_digest", "panels"}
_PANEL_KEYS = {
    "id",
    "source_node",
    "observation_node",
    "change",
    "columns",
    "output_range",
    "rows",
}
_ROW_KEYS = {
    "sequence",
    "frame",
    "block",
    "point",
    "split",
    "inputs",
    "original",
    "changed",
}
_PROVENANCE = ("sequence", "frame", "block", "point")


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _keys(value, keys):
    return type(value) is dict and value.keys() == keys


def _matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _integer(value, bounds=_I32):
    return type(value) is int and bounds[0] <= value <= bounds[1]


def _column(column):
    _require(
        _keys(column, {"name", "min", "max"}) and _matches(_NAME, column["name"]),
        "invalid replay column",
    )
    normalized = column["name"].lower().replace("_", "")
    _require(
        normalized != "reference"
        and all(
            marker not in normalized
            for marker in (
                "output",
                "oracle",
                "truth",
                "clean",
                "target",
                "changed",
                "original",
                "prediction",
                "intervention",
                "residual",
                "effect",
                "holdout",
            )
        ),
        "replay column cannot expose measured outputs or reserved signals",
    )
    _require(
        _integer(column["min"])
        and _integer(column["max"])
        and column["min"] <= column["max"],
        "invalid replay column range",
    )


def _panel_metadata(panel):
    _require(
        _keys(panel, _PANEL_KEYS)
        and all(
            _matches(_NAME, panel[key])
            for key in ("id", "source_node", "observation_node")
        )
        and panel["source_node"] != panel["observation_node"],
        "invalid replay panel",
    )
    change = panel["change"]
    _require(
        _keys(change, {"kind", "value"})
        and change["kind"] in ("fix", "mask")
        and _integer(change["value"])
        and (change["kind"] == "fix" or change["value"] >= 0),
        "invalid replay intervention",
    )
    bounds = panel["output_range"]
    _require(
        type(bounds) is list
        and len(bounds) == 2
        and all(_integer(end) for end in bounds)
        and bounds[0] <= bounds[1],
        "invalid replay output range",
    )
    columns = panel["columns"]
    _require(
        type(columns) is list and 1 <= len(columns) <= len(_ALIASES),
        "invalid replay columns",
    )
    for column in columns:
        _column(column)
    _require(
        len({column["name"].lower().replace("_", "") for column in columns})
        == len(columns),
        "duplicate replay columns",
    )


def _check_rows(panel, all_sequences, frames, blocks):
    rows = panel["rows"]
    _require(type(rows) is list and 4 <= len(rows) <= 256, "invalid replay row count")
    ranges = [(column["min"], column["max"]) for column in panel["columns"]]
    locations = {}
    sequences = {split: set() for split in _SPLITS}
    for row in rows:
        _require(
            _keys(row, _ROW_KEYS)
            and all(_matches(_OPAQUE, row[key]) for key in _PROVENANCE)
            and row["split"] in _SPLITS,
            "invalid replay row provenance",
        )
        _require(
            type(row["inputs"]) is list
            and len(row["inputs"]) == len(ranges)
            and all(
                _integer(value, bounds) for value, bounds in zip(row["inputs"], ranges)
            )
            and _integer(row["original"], panel["output_range"])
            and _integer(row["changed"], panel["output_range"]),
            "replay row disagrees with declared signal ranges",
        )
        sequence, frame, block, point = (row[key] for key in _PROVENANCE)
        split = row["split"]
        _require(
            all_sequences.setdefault(sequence, split) == split
            and frames.setdefault(frame, sequence) == sequence
            and blocks.setdefault(block, frame) == frame
            and point not in locations,
            "overlapping, inconsistent, or duplicate replay provenance",
        )
        locations[point] = (sequence, frame, block, split, row["original"])
        sequences[split].add(sequence)
    _require(
        all(len(groups) >= 2 for groups in sequences.values()),
        "replay needs at least two independent sequences per development split",
    )
    return locations


def _validate_raw(raw):
    _require(
        _keys(raw, _RAW_KEYS)
        and type(raw["version"]) is int
        and raw["version"] == 1
        and _matches(_DIGEST, raw["graph_digest"])
        and type(raw["panels"]) is list
        and 1 <= len(raw["panels"]) <= 8,
        "invalid development replay contract",
    )
    ids, sequences, frames, blocks = set(), {}, {}, {}
    anchor = None
    total = 0
    for panel in raw["panels"]:
        _panel_metadata(panel)
        _require(panel["id"] not in ids, "duplicate replay identifier")
        ids.add(panel["id"])
        locations = _check_rows(panel, sequences, frames, blocks)
        current = (panel["observation_node"], panel["output_range"], locations)
        if anchor is None:
            anchor = current
        _require(
            current == anchor, "replay panels must share paired original coordinates"
        )
        total += len(locations)
    _require(total <= 1024, "development replay telemetry exceeds the total row limit")


def seal(raw):
    """Validate trusted adapter measurements and seal their exact serialized contents."""
    _validate_raw(raw)
    return {**raw, "digest": fingerprint(raw)}


def validate(sealed, *, graph=None):
    """Check a sealed contract, optionally binding its provenance to the original graph."""
    _require(
        _keys(sealed, _RAW_KEYS | {"digest"}), "missing development replay contract"
    )
    raw = {key: sealed[key] for key in _RAW_KEYS}
    _validate_raw(raw)
    _require(sealed["digest"] == fingerprint(raw), "development replay digest mismatch")
    if graph is not None:
        _require(
            type(graph) is dict
            and type(graph.get("nodes")) is list
            and 1 <= len(graph["nodes"]) <= 128
            and all(
                type(node) is dict and _matches(_NAME, node.get("id"))
                for node in graph["nodes"]
            )
            and fingerprint(graph) == raw["graph_digest"],
            "development replay graph mismatch",
        )
        nodes = {node["id"] for node in graph["nodes"]}
        _require(
            all(
                panel["source_node"] in nodes
                and panel["observation_node"] == graph.get("output")
                for panel in raw["panels"]
            ),
            "development replay does not target the original graph",
        )
    return sealed


def _panel_set(context, graph):
    _require(type(context) is dict, "missing development replay context")
    baseline = context.get("baseline", {})
    _require(
        isinstance(baseline, dict)
        and baseline.get("passes") is True
        and baseline.get("exact") is True,
        "missing exact development baseline",
    )
    diagnostics = baseline.get("diagnostics", {})
    _require(isinstance(diagnostics, dict), "missing development replay diagnostics")
    local_graph = baseline.get("graph")
    if graph is None:
        graph = local_graph
    elif local_graph is not None:
        _require(graph == local_graph, "local and requested development graphs differ")
    _require(graph is not None, "missing frozen development graph")
    return validate(diagnostics.get(DIAGNOSTIC), graph=graph)


def _metadata(panel):
    return {
        "replay": panel["id"],
        "source_node": panel["source_node"],
        "observation_node": panel["observation_node"],
        "change": dict(panel["change"]),
    }


def describe(context, *, graph=None):
    """Describe replay options without disclosing input samples or measurements."""
    try:
        sealed = _panel_set(context, graph)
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
        "panels": [
            {
                **_metadata(panel),
                "bindable_columns": [column["name"] for column in panel["columns"]],
                "splits": {split: _counts(_rows(panel, split)) for split in _SPLITS},
            }
            for panel in sealed["panels"]
        ],
        "semantics": (
            "Choose a replay and bind aliases x,y,z,w,u,v,s,t to its distinct input columns. "
            "Predict changed minus original final output with a bounded signed 64-bit "
            "integer expression. Both development sequence splits are checked with equal "
            "absolute-error tolerance. Samples are independent points, without raster "
            "or temporal ordering. The challenge is inside development data."
        ),
    }


def fields():
    return {
        "replay": {"type": "string", "minLength": 1, "maxLength": 32},
        "bindings": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                name: {"type": "string", "maxLength": 32} for name in _ALIASES
            },
        },
        "prediction": {"type": "string", "minLength": 1, "maxLength": _TEXT_LIMIT},
        "tolerance": {"type": "integer", "minimum": 0, "maximum": _MAX_ERROR},
    }


def _rows(panel, split):
    return [row for row in panel["rows"] if row["split"] == split]


def _counts(rows):
    return {
        "rows": len(rows),
        "sequences": len({row["sequence"] for row in rows}),
        "frames": len({row["frame"] for row in rows}),
        "blocks": len({row["block"] for row in rows}),
    }


def _readings(panel, spec):
    _require(
        type(spec) is dict
        and {"replay", "bindings", "prediction"} <= spec.keys() <= fields().keys(),
        "invalid replay prediction request",
    )
    tolerance = spec.get("tolerance", 0)
    _require(_integer(tolerance, (0, _MAX_ERROR)), "invalid replay error tolerance")
    columns = {column["name"]: i for i, column in enumerate(panel["columns"])}
    bindings = spec["bindings"]
    _require(
        type(bindings) is dict
        and bindings.keys() <= set(_ALIASES)
        and all(type(name) is str and name in columns for name in bindings.values())
        and len(set(bindings.values())) == len(bindings),
        "bind aliases only to the replay's distinct observable input columns",
    )
    term = _parse(spec["prediction"], bindings)
    readings = []
    for row in panel["rows"]:
        inputs = {
            alias: row["inputs"][columns[name]] for alias, name in bindings.items()
        }
        predicted = _evaluate(term, inputs)
        observed = row["changed"] - row["original"]
        readings.append((row, inputs, predicted, observed, predicted - observed))
    return readings, tolerance


def _summary(readings, tolerance):
    effects = [item[3] for item in readings]
    residuals = [item[4] for item in readings]
    row, inputs, predicted, observed, residual = max(
        readings, key=lambda item: abs(item[4])
    )
    point = {
        **{key: row[key] for key in _PROVENANCE},
        "split": row["split"],
        "inputs": inputs,
        "predicted_effect": predicted,
        "observed_effect": observed,
        "residual": residual,
    }
    return {
        **_counts([item[0] for item in readings]),
        "changed_rows": sum(effect != 0 for effect in effects),
        "observed_effect_range": [min(effects), max(effects)],
        "sum_observed_effect": sum(effects),
        "sum_residual": sum(residuals),
        "sum_absolute_error": sum(map(abs, residuals)),
        "max_error": abs(residual),
        "violating_rows": sum(abs(item) > tolerance for item in residuals),
        "worst": {**point, "original": row["original"], "changed": row["changed"]},
        "witness": point if abs(residual) > tolerance else None,
    }


def run(context, spec, *, graph=None):
    """Check an analytical prediction against trusted paired samples without execution."""
    base = {"status": "unavailable", "checked": 0, "scope": _SCOPE, "source": None}
    try:
        sealed = _panel_set(context, graph)
        replay = spec.get("replay") if type(spec) is dict else None
        panel = next((item for item in sealed["panels"] if item["id"] == replay), None)
        _require(panel is not None, "choose one available development replay")
        readings, tolerance = _readings(panel, spec)
    except ValueError as error:
        return {**base, "reason": str(error)}
    overall = _summary(readings, tolerance)
    data = {key: value for key, value in panel.items() if key != "id"}
    data["rows"] = sorted(data["rows"], key=lambda row: row["point"])
    domain = fingerprint(
        [sealed["graph_digest"], data, sorted(spec["bindings"].values())]
    )
    return {
        **base,
        **_metadata(panel),
        "status": "counterexample" if overall["violating_rows"] else "supported",
        "source": "development_intervention",
        "checked": len(readings),
        "domain": domain,
        "panel": fingerprint([domain, panel["id"], spec["bindings"], tolerance]),
        "tolerance": tolerance,
        "max_error": overall["max_error"],
        "violations": overall["violating_rows"],
        "overall": overall,
        "splits": {
            split: _summary(
                [item for item in readings if item[0]["split"] == split], tolerance
            )
            for split in _SPLITS
        },
    }
