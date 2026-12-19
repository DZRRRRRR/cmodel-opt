"""Content-addressed numerical findings, rechecked on the destination project's source."""

import ast
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re

from ispopt.explore.decode import parse
from ispopt.explore.engine import fingerprint

from . import lab_experiment, oracle, research_lineage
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
_OBSERVATION_CONTEXT = {"diagnosis_scope", "prototype_checks", "review_challenged"}
_PROTOTYPE_CHECKS = {"matched", "different", "unavailable"}
_REVISION_STATES = {"paired", "no_previous_reading", "different_target_or_tolerance"}
_REVISION_COUNTS = {"fixed", "regressed", "still_failing", "both_pass"}
_STEP = re.compile(r"r[1-9][0-9]?a[1-9][0-9]?\Z")


def validate_reference(ref):
    require(
        type(ref) is dict
        and {"path", "sha256"} <= ref.keys() <= {"path", "sha256", "lineage"}
    )
    if "lineage" in ref:
        research_lineage.validate(ref["lineage"])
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
        require(
            type(observation) is dict
            and observation.keys()
            in (
                _OBSERVATION,
                _OBSERVATION | _OBSERVATION_CONTEXT,
                _OBSERVATION | _OBSERVATION_CONTEXT | {"revision"},
            )
        )
        require(
            type(observation["delivery"]) is str
            and _DIGEST.fullmatch(observation["delivery"])
        )
        if "diagnosis_scope" in observation:
            require(observation["diagnosis_scope"] == "handoff")
            require(type(observation["review_challenged"]) is bool)
            checks = observation["prototype_checks"]
            require(
                type(checks) is list
                and all(
                    type(check) is str and check in _PROTOTYPE_CHECKS
                    for check in checks
                )
                and checks == sorted(set(checks))
            )
        require(re.fullmatch(r"(?:system|single)-(?:0[1-9]|10)", observation["group"]))
        require(
            type(observation["step"]) is str and _STEP.fullmatch(observation["step"])
        )
        require(observation["status"] in ("supported", "counterexample"))
        require(
            type(observation["checked"]) is int and 1 <= observation["checked"] <= 4096
        )
        if "revision" in observation:
            _check_revision(observation["revision"], observation["checked"])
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
        and {"version", "entries"} <= data.keys() <= {"version", "entries", "lineage"}
        and type(data["version"]) is int
        and data["version"] in (1, 2)
        and (data["version"] == 2) == ("lineage" in data)
        and ("lineage" in ref) == ("lineage" in data)
        and ref.get("lineage") == data.get("lineage")
    )
    if data["version"] == 2:
        research_lineage.validate(data["lineage"])
    require(type(data["entries"]) is list and len(data["entries"]) <= _MAX_ENTRIES)
    try:
        for row in data["entries"]:
            _check_entry(row)
    except (TypeError, SyntaxError, OverflowError, RecursionError):
        raise ValueError("invalid research library") from None
    require(len({r["id"] for r in data["entries"]}) == len(data["entries"]))
    return data


def _check_revision(revision, checked):
    require(type(revision) is dict)
    status, parent = revision.get("status"), revision.get("parent")
    require(type(status) is str and status in _REVISION_STATES)
    require(type(parent) is str and _STEP.fullmatch(parent))
    counts = _REVISION_COUNTS if status == "paired" else set()
    require(revision.keys() == {"parent", "status"} | counts)
    if counts:
        require(all(type(revision[k]) is int and revision[k] >= 0 for k in counts))
        require(sum(revision[k] for k in counts) == checked)


def _revision(proposal, evidence):
    comparison = evidence.get("comparison") or {}
    parent, status = comparison.get("parent"), comparison.get("status")
    if parent not in proposal.get("parents", ()) or status not in _REVISION_STATES:
        return None
    fields = {"parent", "status"} | (_REVISION_COUNTS if status == "paired" else set())
    return {field: comparison[field] for field in fields}


def _context(rounds):
    prior = {
        record["id"]: record["proposal"]
        for turn in rounds
        for record in turn["records"]
    }
    challenged = set()
    for turn in rounds:
        for record in turn["records"]:
            if record["evidence"]["status"] != "challenged":
                continue
            for identifier in record["proposal"].get("parents", ()):
                review = prior.get(identifier, {})
                if review.get("action") == "review":
                    challenged.update(review["parents"])
    outcomes, prototypes = {}, {}
    for turn in rounds:
        for reading in turn["engineering"]:
            attribution = reading.get("attribution")
            if not attribution or attribution.get("controls_for"):
                continue
            selected = reading["selected"]
            for identifier in selected:
                outcomes.setdefault(identifier, set()).add(attribution["diagnosis"])
            handoff = prior.get(reading.get("handoff"), {})
            prototype = handoff.get("contract", {}).get("prototype")
            check = attribution.get("prototype")
            if (
                handoff.get("action") == "handoff"
                and prototype in selected
                and prototype in handoff["parents"]
                and check in _PROTOTYPE_CHECKS
            ):
                prototypes.setdefault(prototype, set()).add(check)
    return challenged, outcomes, prototypes


def _preferred(entry):
    last = entry["observations"][0]
    return last["status"] == "supported" and last.get("review_challenged") is False


def collect(histories, previous=None):
    """Extract only measured node algorithms. Never copy a trace or a source body."""
    bank = {
        entry["id"]: deepcopy(entry) for entry in (previous or {}).get("entries", [])
    }
    skipped = 0
    for digest, key, rounds in histories:
        challenged, outcomes, prototypes = _context(rounds)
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
                    "diagnosis_scope": "handoff",
                    "prototype_checks": sorted(prototypes.get(record["id"], set())),
                    "review_challenged": record["id"] in challenged,
                }
                if revision := _revision(p, e):
                    observation["revision"] = revision
                identity = ("delivery", "group", "step")
                observations = entry["observations"]
                for index, known in enumerate(observations):
                    if all(known[key] == observation[key] for key in identity):
                        observations[index] = observation
                        break
                else:
                    entry["observations"] = [observation, *observations][
                        :_MAX_OBSERVATIONS
                    ]
    # Distinct counterexamples remain available even in a large positive bank.
    entries = sorted(
        bank.values(),
        key=lambda r: (not _preferred(r), r["id"]),
    )
    if len(entries) > _MAX_ENTRIES:
        positives = [e for e in entries if _preferred(e)]
        negatives = entries[len(positives) :]
        keep = min(
            len(positives), max(_MAX_ENTRIES // 2, _MAX_ENTRIES - len(negatives))
        )
        skipped += len(entries) - _MAX_ENTRIES
        entries = positives[:keep] + negatives[: _MAX_ENTRIES - keep]
    return {"version": 1, "entries": entries}, skipped


def _catalog_observation(observation):
    result = {
        k: v for k, v in observation.items() if k not in ("group", "delivery", "step")
    }
    if "diagnosis_scope" not in result:
        result.update(
            diagnosis_scope="legacy_unlinked",
            prototype_checks=[],
            review_challenged=None,
        )
    if revision := result.get("revision"):
        result["revision"] = {k: v for k, v in revision.items() if k != "parent"}
    return result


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
                        _catalog_observation(observation)
                        for observation in entry["observations"][:2]
                    ],
                    "candidateNodes": targets[:12],
                }
            )
    # Preserve both working examples and known failures in the bounded packet.
    supported = [r for r in choices if _preferred(r)]
    negative = [r for r in choices if not _preferred(r)]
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
