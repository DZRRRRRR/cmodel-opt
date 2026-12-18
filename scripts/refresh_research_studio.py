"""Refresh the repository Studio previews from public data and development ledgers only."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
import re

from ispopt.explore.engine import fingerprint
from ispopt.studio.__main__ import _write, html_document
from ispopt.studio.data import Names, _diff, _graph, _metrics, _rounds
from ispopt.studio.research import group_research


_ROOT = Path(__file__).resolve().parents[1]
_LEDGER_ROOT = Path("benchmark/results/explore_ab")
_INDEX = Path("docs/studio/index.html")
_WORKFLOW = Path("docs/studio/workflow-v2.html")
_PRESTUDY = Path("docs/studio/prestudy.html")
_SEALED = Path("examples/workflow/verified-delivery/studio.json")
_DATA = re.compile(
    r'<script type="application/json" id="studio-data">(.*?)</script>', re.DOTALL
)
_STAGE_STRATEGIES = {"A": "released", "B": "planner-b", "C": "planner-c"}
_GROUPS = {
    "direct1": ("direct", 1),
    "direct2": ("direct", 2),
    "system1": ("system", 1),
    "system2": ("system", 2),
}
_LIMITS = {"rounds": 3, "batch": 2}
_ARCHIVE_SOURCE = "MATF 独立验收归档（合成）"


def _require(condition, location, field):
    if not condition:
        raise ValueError(f"{location}: preview and development record differ ({field})")


def _json(data):
    def object_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("repeated JSON key")
            result[key] = value
        return result

    def stray_constant(_value):
        raise ValueError("non-finite JSON number")

    return json.loads(
        data, object_pairs_hook=object_pairs, parse_constant=stray_constant
    )


def embedded_preview(path):
    matches = _DATA.findall(path.read_text(encoding="utf-8"))
    if len(matches) != 1:
        raise ValueError(f"{path.name}: expected exactly one embedded Studio dataset")
    return _json(matches[0])


def _compare(public, development, location):
    for field, value in development.items():
        _require(field in public and public[field] == value, location, field)


def _graph_view(graph):
    if graph is None:
        return None
    # The original archive viewer omitted this default. Its ordered ports did
    # expose the names of the two external inputs.
    if graph.get("externalInputs") == ["current", "reference"]:
        return {key: value for key, value in graph.items() if key != "externalInputs"}
    return graph


def _verified_graph(row, objective, names, location):
    graph = row.get("graph")
    checksum = row.get("hash")
    _require(
        (graph is None and checksum is None)
        or (isinstance(graph, dict) and checksum == fingerprint(graph)),
        location,
        "graph digest",
    )
    return _graph(graph, row.get("evaluation"), names, objective=objective)


def _validate_group(case, group, ledger, baseline_hash):
    stage, group_id = case["id"], group["id"]
    location = f"{stage}/{group_id}"
    arm, repeat = _GROUPS[group_id]
    _require(
        (group["arm"], group["repeat"], group["strategy"])
        == (arm, repeat, "direct" if arm == "direct" else _STAGE_STRATEGIES[stage]),
        location,
        "group identity",
    )
    _require(
        ledger["task"] == "matf-arch"
        and ledger["version"] == 1
        and ledger["limits"] == case["budget"] == _LIMITS
        and ledger["objective"]["selection"] == case["selection"] == "cheapest",
        location,
        "development protocol",
    )
    names = Names(public=True)
    baseline = ledger["baseline"]
    _require(
        baseline["id"] == "original"
        and (baseline_hash is None or baseline["hash"] == baseline_hash),
        location,
        "common original graph",
    )
    original = _verified_graph(baseline, ledger["objective"], names, location)
    _compare(
        case["baseline"],
        {"graph": _graph_view(original[0]), **_metrics(baseline["evaluation"], names)},
        f"{location}/original",
    )
    graphs = {"original": original}
    rounds = {"original": 0}
    rows = ledger["attempts"]
    _require(
        len(group["attempts"]) == len(rows) == _LIMITS["batch"] * _LIMITS["rounds"],
        location,
        "attempt count",
    )
    for index, (public, row) in enumerate(zip(group["attempts"], rows, strict=True)):
        ident = f"c{index + 1:03}"
        attempt = f"{location}/{ident}"
        turn, slot = divmod(index, _LIMITS["batch"])
        _require(
            (row["id"], row["round"], row["slot"]) == (ident, turn + 1, slot + 1),
            attempt,
            "ordered attempt identity",
        )
        graph = _verified_graph(row, ledger["objective"], names, attempt)
        _require(graph[0] is not None or row.get("graph") is None, attempt, "graph")
        comparison = _diff(original, graph, annotate=True)
        parent = row.get("parent")
        usable = parent in graphs and graphs[parent][0] is not None
        _require(
            parent is None or (usable and rounds[parent] < row["round"]),
            attempt,
            "parent",
        )
        _compare(
            public,
            {
                **{key: row[key] for key in ("id", "round", "slot", "category")},
                **_metrics(row.get("evaluation"), names),
                "parent": parent,
                "graph": _graph_view(graph[0]),
                "changes": comparison,
                "parentChanges": _diff(graphs[parent], graph) if usable else None,
                "usableParent": usable,
            },
            attempt,
        )
        graphs[ident], rounds[ident] = graph, row["round"]
    _compare(group, {"rounds": _rounds(ledger, graphs, public=True)}, location)
    _require(
        len(ledger["rounds"]) == _LIMITS["rounds"],
        location,
        "completed development rounds",
    )
    return baseline["hash"]


def with_research(preview, ledgers):
    """Return a copy with added research for the matched public MATF archives."""
    if preview["version"] != 1:
        raise ValueError("unsupported Studio preview version")
    result = deepcopy(preview)
    stages = [
        case
        for case in result["cases"]
        if case.get("id") in _STAGE_STRATEGIES and case.get("source") == _ARCHIVE_SOURCE
    ]
    if sorted(case["id"] for case in stages) != sorted(_STAGE_STRATEGIES):
        raise ValueError("expected the public A, B, and C Studio archive previews")
    baseline_hash = None
    for case in stages:
        stage = case["id"]
        _require(
            case.get("stage") == stage
            and case.get("phase") == "audited"
            and sorted(group["id"] for group in case["groups"]) == sorted(_GROUPS),
            stage,
            "archive identity",
        )
        for group in case["groups"]:
            path = ledgers / stage / "ledgers" / f"{group['id']}.json"
            ledger = _json(path.read_text(encoding="utf-8"))
            baseline_hash = _validate_group(case, group, ledger, baseline_hash)
            group["research"] = group_research(ledger, Names(public=True))
    return result


def refresh(root, *, check=False, prestudy_only=False):
    prestudy = root / _PRESTUDY
    outputs = {prestudy: html_document(embedded_preview(prestudy))}
    if not prestudy_only:
        index, workflow = root / _INDEX, root / _WORKFLOW
        preview = with_research(embedded_preview(index), root / _LEDGER_ROOT)
        sealed = _json((root / _SEALED).read_text(encoding="utf-8"))
        outputs.update({index: html_document(preview), workflow: html_document(sealed)})
    stale = [
        path
        for path, content in outputs.items()
        if path.read_text(encoding="utf-8") != content
    ]
    if check and stale:
        raise ValueError(
            "out-of-date Studio preview: " + ", ".join(path.name for path in stale)
        )
    for path in stale:
        _write(path, outputs[path])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify without writing")
    parser.add_argument(
        "--prestudy-only",
        action="store_true",
        help="rebuild just the embedded public prestudy fixture",
    )
    args = parser.parse_args(argv)
    try:
        refresh(_ROOT, check=args.check, prestudy_only=args.prestudy_only)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Studio refresh failed: {error}\n")


if __name__ == "__main__":
    main()
