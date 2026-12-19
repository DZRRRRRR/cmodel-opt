"""Qualify competing source models against current-round numerical evidence."""

import ast
from math import isfinite
import re

from ispopt.explore.engine import fingerprint

MIN_ACTIONS = 5
MEASUREMENT_ACTIONS = ("test", "program", "science", "transfer", "intervene")
_MIN_ROWS = 4
_IDS = ("winner", "rival", "support", "challenge")
_SOURCES = {
    "source_exhaustive",
    "source_sampled",
    "graph_exhaustive",
    "graph_sampled",
    "development_intervention",
}
_ID = re.compile(r"r([1-9][0-9]?)a([1-9][0-9]?)\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
INSTRUCTIONS = """
Deep research handoff requires two genuinely competing models of the same original
node. State an observation from its source, mechanism, quantitative model and
assumption for each. Register each exact experiment in its hypothesis before the
first reading on the comparison panel. Copy its numerical fields unchanged when
running it. The future measurement has its own hypothesis parent and purpose. Use
a common panel with identical target, domain, bindings, reference and tolerance. A source
test or numerical program must use a panel of at least four points. Interventions
compare model predictions on a common untouched challenge panel. A preferred model
must pass its own local attempt at falsification and beat a concrete counterexample
or a strictly larger measured worst residual at the same tolerance. Distinct prose,
a repeated reading, declared abstractions and unavailable tools do not qualify.
Register both competing hypotheses and measure them in the current round. A new
hypothesis may cite earlier research. Use a fresh comparison panel or prediction.
Explain the choice in handoff.selection.reason
and cite its four causal IDs. Cite the winner and supporting measurement in parents.
Include an actual change to the winning focus node in contract.expect. For a
replacement architecture, explicitly remove or change that node. If a node
prototype is specified, it must be the winning measurement, not another experiment.
Where the question requires whole-graph evidence, describe that gap and abstain if it
cannot be resolved locally. Local selection does not establish whole-graph behavior.
"""


def hypothesis_fields(text):
    return {
        key: text
        for key in ("focus", "observation", "mechanism", "model", "assumption")
    }


def selection_fields(text):
    return {
        **dict.fromkeys(
            _IDS, {"type": "string", "pattern": _ID.pattern.removesuffix(r"\Z") + "$"}
        ),
        "reason": text,
    }


def validate_handoff(proposal, records):
    """Connect the engineering edit to the selected causal experiment."""
    selection = proposal["selection"]
    contract = proposal["contract"]
    ideas = {record["id"]: record["proposal"] for record in records}
    focus = ideas[selection["winner"]]["focus"]
    if not any(
        item["node"] == focus and item["change"] not in ("added", "output")
        for item in contract["expect"]
    ):
        raise ValueError(
            "the engineering edit must change or remove the winning focus node"
        )
    if "prototype" in contract and contract["prototype"] != selection["support"]:
        raise ValueError("the engineering prototype must be the winning measurement")


def _plan(proposal):
    return fingerprint(
        {k: v for k, v in proposal.items() if k not in ("parents", "purpose")}
    )


def _expression(text):
    return ast.dump(ast.parse(text.strip(), mode="eval"), include_attributes=False)


def _port_domain(focus, bindings, variables):
    return [focus, sorted((port, variables[alias]) for alias, port in bindings.items())]


def projection(proposal, evidence):
    """Generate only public causal identifiers and quantitative summaries."""
    action = proposal["action"]
    if action == "hypothesis":
        return {
            "kind": "idea",
            "focus": fingerprint(proposal["focus"]),
            "plan": _plan(proposal["experiment"]),
            "mechanism": fingerprint(
                " ".join(proposal["mechanism"].casefold().split())
            ),
        }
    if action == "handoff":
        return {
            "kind": "selection",
            **{name: proposal["selection"][name] for name in _IDS},
        }
    if evidence["status"] not in ("supported", "counterexample"):
        return None
    target = proposal.get("target", {})
    if action in ("program", "science", "transfer") and target.get("kind") == "node":
        if evidence["source"] not in _SOURCES:
            return None
        focus = target["node"]
        panel = fingerprint(["node_reference", evidence["panel"]])
        domain = fingerprint(
            [
                "node_reference",
                _port_domain(focus, target["bindings"], target["variables"]),
            ]
        )
        treatment = evidence["outputDigest"]
        rows = evidence["checked"]
        violations = evidence["violating_rows"]
        error = evidence["max_error"]
        tolerance = (
            evidence["reused"]["tolerance"]
            if action == "transfer"
            else proposal["tolerance"]
        )
    elif action == "test" and evidence["source"]["status"] in _SOURCES:
        claim = proposal["claim"]
        result = evidence["arithmetic"]
        focus = proposal["node"]
        tolerance = claim["tolerance"]
        domain = fingerprint(
            [
                "source_formula",
                _port_domain(focus, proposal["bindings"], claim["variables"]),
            ]
        )
        panel = fingerprint(
            [
                "source_formula",
                focus,
                proposal["bindings"],
                claim["variables"],
                _expression(claim["reference"]),
                tolerance,
            ]
        )
        treatment = fingerprint([result["max_error"], result["witness"]])
        rows = min(4096, result["domain_size"])
        violations = int(result["witness"] is not None)
        error = result["max_error"]
    elif action == "intervene" and evidence["source"] == "development_intervention":
        challenge = evidence["splits"]["challenge"]
        focus = evidence["source_node"]
        tolerance = evidence["tolerance"]
        panel = fingerprint(["development_intervention", evidence["panel"]])
        domain = evidence["domain"]
        treatment = fingerprint(
            [challenge[k] for k in ("sum_residual", "sum_absolute_error", "max_error")]
        )
        rows = challenge["rows"]
        violations = challenge["violating_rows"]
        error = challenge["max_error"]
    elif action == "intervene" and evidence["source"] in _SOURCES:
        spec = proposal["spec"]
        challenge = evidence["challenge"]
        focus = spec["intervene"]
        tolerance = evidence["tolerance"]
        domain = fingerprint(
            ["source_intervention", {k: v for k, v in spec.items() if k != "model"}]
        )
        panel = fingerprint([domain, tolerance])
        treatment = fingerprint(
            [challenge["max_baseline_error"], challenge["max_effect_error"]]
        )
        rows = challenge["checked"]
        violations = challenge["violations"]
        error = max(challenge["max_baseline_error"], challenge["max_effect_error"])
    else:
        return None
    if rows < _MIN_ROWS:
        return None
    return {
        "kind": "measurement",
        "focus": fingerprint(focus),
        "panel": panel,
        "domain": domain,
        "plan": _plan(proposal),
        "treatment": treatment,
        "rows": rows,
        "violations": violations,
        "maxError": error,
        "tolerance": tolerance,
    }


def _hash(value):
    return type(value) is str and _DIGEST.fullmatch(value) is not None


def _id(value):
    return type(value) is str and _ID.fullmatch(value) is not None


def _number(value):
    return type(value) in (int, float) and 0 <= value <= 2**65 and isfinite(value)


def valid_projection(step):
    """Reject false measurement categories and malformed or extra public data."""
    action = step["action"]
    depth = step.get("depth")
    if action == "hypothesis":
        return (
            type(depth) is dict
            and depth.keys() == {"kind", "focus", "mechanism", "plan"}
            and depth["kind"] == "idea"
            and _hash(depth["focus"])
            and _hash(depth["mechanism"])
            and _hash(depth["plan"])
        )
    if action == "handoff":
        return (
            type(depth) is dict
            and depth.keys() == {"kind", *_IDS}
            and depth["kind"] == "selection"
            and all(_id(depth[key]) for key in _IDS)
        )
    if depth is None:
        return "depth" not in step
    if (
        action not in MEASUREMENT_ACTIONS
        or step["source"] not in _SOURCES
        or step["status"] not in ("supported", "counterexample")
        or type(depth) is not dict
        or depth.keys()
        != {
            "kind",
            "focus",
            "panel",
            "domain",
            "plan",
            "treatment",
            "rows",
            "violations",
            "maxError",
            "tolerance",
        }
        or depth["kind"] != "measurement"
        or not all(
            _hash(depth[key])
            for key in ("focus", "panel", "domain", "treatment", "plan")
        )
        or type(depth["rows"]) is not int
        or not _MIN_ROWS <= depth["rows"] <= 4096
        or type(depth["violations"]) is not int
        or not 0 <= depth["violations"] <= min(depth["rows"], step["checked"])
        or not _number(depth["maxError"])
        or not _number(depth["tolerance"])
    ):
        return False
    checked = step["checked"]
    if action == "intervene" and depth["rows"] >= checked:
        return False
    if action not in ("test", "intervene") and depth["rows"] != checked:
        return False
    if action == "test" and (
        depth["violations"] > 1
        or checked > depth["rows"]
        or (step["status"] == "supported" and checked != depth["rows"])
    ):
        return False
    if step["status"] == "supported":
        return depth["violations"] == 0 and depth["maxError"] <= depth["tolerance"]
    if depth["violations"] == 0:
        # A representational check or modeling split can fail independently
        # of the numerical challenge. The challenge was still disclosed.
        return (
            action in ("test", "intervene")
            and depth["maxError"] <= depth["tolerance"]
            and (action != "test" or checked == depth["rows"])
        )
    # A rounded residual can equal its threshold even when the local checker
    # counted an exact floating-point violation.
    return depth["maxError"] >= depth["tolerance"]


def _turn(identifier):
    return int(_ID.fullmatch(identifier)[1])


def _signature(depth):
    return depth["domain"], depth["treatment"]


def _round_ideas(history, turn):
    return {
        identifier: step["depth"]
        for identifier, step in history.items()
        if step["action"] == "hypothesis" and _turn(identifier) == turn
    }


def comparisons(history, turn, eligible):
    """Yield admissible selections using only causally preceding local receipts."""
    indexed = list(history.items())
    position = {identifier: index for index, (identifier, _) in enumerate(indexed)}
    ideas = _round_ideas(history, turn)
    known_ideas = {
        identifier for identifier, step in indexed if step["action"] == "hypothesis"
    }
    earlier = set()
    first_readings = {}
    measured = []
    disputed = {
        target
        for _, step in indexed
        if step["status"] == "challenged"
        for target in history[step["parents"][0]]["parents"]
    }
    for identifier, step in indexed:
        depth = step.get("depth") or {}
        if depth.get("kind") != "measurement":
            continue
        signature = _signature(depth)
        if _turn(identifier) != turn:
            earlier.add(signature)
            continue
        first = first_readings.setdefault(depth["domain"], position[identifier])
        parents = [parent for parent in step["parents"] if parent in known_ideas]
        if (
            identifier not in disputed
            and signature not in earlier
            and len(parents) == 1
            and parents[0] in ideas
            and ideas[parents[0]]["focus"] == depth["focus"]
            and ideas[parents[0]]["plan"] == depth["plan"]
            and position[parents[0]] < first
            and (step["status"] == "supported" or depth["violations"] > 0)
        ):
            measured.append((identifier, step["status"], parents[0], depth))
    for support, status, winner, passed in measured:
        if status != "supported" or winner not in eligible or support not in eligible:
            continue
        for challenge, _, rival, challenged in measured:
            if (
                winner != rival
                and ideas[winner]["mechanism"] != ideas[rival]["mechanism"]
                and passed["panel"] == challenged["panel"]
                and passed["domain"] == challenged["domain"]
                and passed["focus"] == challenged["focus"]
                and passed["rows"] == challenged["rows"]
                and passed["tolerance"] == challenged["tolerance"]
                and passed["treatment"] != challenged["treatment"]
                and (
                    challenged["violations"] > 0
                    or passed["maxError"] < challenged["maxError"]
                )
            ):
                yield dict(
                    winner=winner, rival=rival, support=support, challenge=challenge
                )


def selected(projection, parents, history, turn, eligible):
    choice = {key: projection[key] for key in _IDS}
    return (
        choice["winner"] in parents
        and choice["support"] in parents
        and choice in comparisons(history, turn, eligible)
    )


def progress(history, turn, eligible):
    choices = list(comparisons(history, turn, eligible))
    ideas = _round_ideas(history, turn).values()
    ready = len({(idea["focus"], idea["mechanism"]) for idea in ideas}) > len(
        {idea["focus"] for idea in ideas}
    )
    return {
        "mode": "deep",
        "eligibleSelections": choices[:32],
        "gap": None
        if choices
        else (
            "fresh_source_comparison_with_discriminating_measurement"
            if ready
            else "competing_mechanisms_on_shared_source_node"
        ),
        "wholeGraph": "pending_engineering_measurement",
    }
