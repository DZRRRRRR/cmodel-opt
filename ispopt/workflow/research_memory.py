"""Content-addressed numerical findings, rechecked on the destination project's source."""

import ast
from hashlib import sha256
from pathlib import Path
import re

from ispopt.explore.decode import parse
from ispopt.explore.engine import fingerprint

from . import lab_experiment, oracle
from .lead_evidence import require
from .project import owner_file

_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_MAX_BYTES = 1_500_000
_MAX_ENTRIES = 128
_MAX_OBSERVATIONS = 8
_DEFINITION = {"engine", "aliases", "variables", "tolerance", "code"}
_OBSERVATION = {
    "delivery",
    "group",
    "step",
    "status",
    "checked",
    "max_error",
    "violating_rows",
    "witness",
    "diagnoses",
}


def validate_reference(ref):
    require(type(ref) is dict and ref.keys() == {"path", "sha256"})
    path = ref["path"]
    require(
        type(path) is str
        and path
        and not Path(path).is_absolute()
        and ".." not in Path(path).parts
        and "\0" not in path
    )
    require(type(ref["sha256"]) is str and _DIGEST.fullmatch(ref["sha256"]))


def _canonical(code):
    # Only executable numerical syntax crosses projects. Discard comments,
    # formatting and free-form strings including possible prompt instructions.
    require(type(code) is str and code.isascii() and 1 <= len(code) <= 4096)
    tree = ast.parse(code)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and type(node.value) is str:
            require(node.value in ("same", "full", "valid"))
    normalized = ast.unparse(tree)
    require(normalized.isascii() and 1 <= len(normalized) <= 4096)
    require(ast.dump(ast.parse(normalized)) == ast.dump(tree))
    return normalized


def _check_entry(row):
    require(type(row) is dict and row.keys() == _DEFINITION | {"id", "observations"})
    require(row["id"] == fingerprint({k: row[k] for k in _DEFINITION}))
    require(
        row["engine"] in ("program", "science")
        and row["code"] == _canonical(row["code"])
    )
    variables = row["variables"]
    require(
        type(variables) is dict
        and 1 <= len(variables) <= 8
        and variables.keys() <= set("xyzwuvst")
        and row["aliases"] == sorted(variables)
    )
    for limits in variables.values():
        require(
            type(limits) is list
            and len(limits) == 2
            and all(type(x) is int for x in limits)
            and -32768 <= limits[0] <= limits[1] <= 32767
        )
    require(type(row["tolerance"]) is int and 0 <= row["tolerance"] < 2**64)
    require(
        type(row["observations"]) is list
        and 1 <= len(row["observations"]) <= _MAX_OBSERVATIONS
    )
    for observation in row["observations"]:
        require(type(observation) is dict and observation.keys() == _OBSERVATION)
        require(
            type(observation["delivery"]) is str
            and _DIGEST.fullmatch(observation["delivery"])
        )
        require(re.fullmatch(r"(?:system|single)-(?:0[1-9]|10)", observation["group"]))
        require(re.fullmatch(r"r[1-9][0-9]?a[1-9][0-9]?", observation["step"]))
        require(observation["status"] in ("supported", "counterexample"))
        require(
            type(observation["checked"]) is int and 1 <= observation["checked"] <= 4096
        )
        require(
            type(observation["violating_rows"]) is int
            and 0 <= observation["violating_rows"] <= observation["checked"]
        )
        require(
            type(observation["max_error"]) in (int, float)
            and observation["max_error"] >= 0
        )
        require(
            (observation["status"] == "supported")
            == (observation["violating_rows"] == 0)
            == (observation["witness"] is None)
        )
        witness = observation["witness"]
        if witness is not None:
            require(type(witness) is dict and witness.keys() == variables.keys())
            require(
                all(
                    type(v) is int and variables[k][0] <= v <= variables[k][1]
                    for k, v in witness.items()
                )
            )
        require(
            type(observation["diagnoses"]) is list
            and len(observation["diagnoses"]) <= 16
        )
        require(
            all(
                type(d) is str and re.fullmatch("[a-z_]{1,40}", d)
                for d in observation["diagnoses"]
            )
        )


def load(directory, ref):
    validate_reference(ref)
    file = owner_file(directory, ref["path"])
    with file.open("rb") as handle:
        raw = handle.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES or sha256(raw).hexdigest() != ref["sha256"]:
        raise ValueError("research library size or digest mismatch")
    data = parse(raw)
    require(
        type(data) is dict
        and data.keys() == {"version", "entries"}
        and type(data["version"]) is int
        and data["version"] == 1
    )
    require(type(data["entries"]) is list and len(data["entries"]) <= _MAX_ENTRIES)
    try:
        for row in data["entries"]:
            _check_entry(row)
    except (TypeError, SyntaxError, OverflowError, RecursionError):
        raise ValueError("invalid research library") from None
    require(len({r["id"] for r in data["entries"]}) == len(data["entries"]))
    return data


def collect(histories, previous=None):
    """Extract only measured node algorithms. Never copy a trace or a source body."""
    bank = {entry["id"]: entry for entry in (previous or {}).get("entries", [])}
    skipped = 0
    for digest, key, rounds in histories:
        outcomes = {}
        for turn in rounds:
            for reading in turn["engineering"]:
                for identifier in reading["selected"]:
                    if "attribution" in reading and not reading["attribution"].get(
                        "controls_for"
                    ):
                        outcomes.setdefault(identifier, set()).add(
                            reading["attribution"]["diagnosis"]
                        )
        for turn in rounds:
            for record in turn["records"]:
                p, e = record["proposal"], record["evidence"]
                if (
                    p["action"] not in ("program", "science", "transfer")
                    or e["status"] not in ("supported", "counterexample")
                    or p["target"]["kind"] != "node"
                ):
                    continue
                item = e["reused"] if p["action"] == "transfer" else p
                try:
                    code = _canonical(item["code"])
                except (ValueError, SyntaxError, RecursionError, OverflowError):
                    skipped += 1
                    continue
                variables = p["target"]["variables"]
                definition = dict(
                    engine=item["action"],
                    aliases=sorted(variables),
                    variables=variables,
                    tolerance=item["tolerance"],
                    code=code,
                )
                entry_id = fingerprint(definition)
                entry = bank.setdefault(
                    entry_id, {**definition, "id": entry_id, "observations": []}
                )
                observation = {
                    "delivery": digest,
                    "group": key,
                    "step": record["id"],
                    **{
                        k: e[k]
                        for k in ("status", "checked", "max_error", "violating_rows")
                    },
                    "witness": (e.get("witness") or {}).get("inputs"),
                    "diagnoses": sorted(outcomes.get(record["id"], set()))[:16],
                }
                if observation not in entry["observations"]:
                    entry["observations"] = [observation, *entry["observations"]][
                        :_MAX_OBSERVATIONS
                    ]
    # Distinct counterexamples remain available even in a large positive bank.
    entries = sorted(
        bank.values(),
        key=lambda r: (r["observations"][0]["status"] != "supported", r["id"]),
    )
    if len(entries) > _MAX_ENTRIES:
        positives = [
            e for e in entries if e["observations"][0]["status"] == "supported"
        ]
        negatives = entries[len(positives) :]
        keep = min(
            len(positives), max(_MAX_ENTRIES // 2, _MAX_ENTRIES - len(negatives))
        )
        skipped += len(entries) - _MAX_ENTRIES
        entries = positives[:keep] + negatives[: _MAX_ENTRIES - keep]
    return {"version": 1, "entries": entries}, skipped


def catalog(library, graph):
    """Filter by locally active port arity. Each actual binding gets checked again."""
    compatible = {}
    nodes = graph.get("nodes") if type(graph) is dict else None
    for node in nodes[:128] if type(nodes) is list else ():
        if type(node) is not dict:
            continue
        try:
            name = node.get("id")
            tree = oracle._source_tree(oracle._active_node(graph, name).get("body"))
            ports = {
                oracle._port_index(n)
                for n in ast.walk(tree)
                if isinstance(n, ast.Subscript)
            }
        except (TypeError, ValueError, RecursionError):
            continue
        compatible.setdefault(len(ports), []).append(name)
    choices = []
    for entry in library["entries"]:
        if targets := compatible.get(len(entry["aliases"])):
            choices.append(
                {
                    **entry,
                    "observations": [
                        {
                            k: v
                            for k, v in observation.items()
                            if k not in ("group", "delivery", "step")
                        }
                        for observation in entry["observations"][:2]
                    ],
                    "candidateNodes": targets[:12],
                }
            )
    # Preserve both working examples and known failures in the bounded packet.
    supported = [r for r in choices if r["observations"][0]["status"] == "supported"]
    negative = [
        r for r in choices if r["observations"][0]["status"] == "counterexample"
    ]
    keep = min(len(supported), max(8, 16 - len(negative)))
    return dict(
        scope="prior_only_requires_fresh_local_transfer",
        entries=supported[:keep] + negative[: 16 - keep],
        incompatible=len(library["entries"]) - len(choices),
        omitted=max(0, len(choices) - 16),
    )


def transfer(graph, library, proposal):
    target = proposal.get("target")
    entry = next(
        (row for row in library["entries"] if row["id"] == proposal.get("entry")), None
    )
    if (
        not entry
        or type(target) is not dict
        or target.get("kind") != "node"
        or type(target.get("bindings")) is not dict
        or sorted(target["bindings"]) != entry["aliases"]
    ):
        return dict(
            status="unavailable",
            checked=0,
            source=None,
            reason="unknown entry or incompatible node bindings",
        )
    prototype = dict(
        action=entry["engine"], code=entry["code"], tolerance=entry["tolerance"]
    )
    evidence = lab_experiment.run(
        graph, {}, dict(**prototype, parents=[], target=target), []
    )
    return {
        **evidence,
        "entry": entry["id"],
        "reused": prototype,
        "scope": "fresh_target_panel_only",
    }
