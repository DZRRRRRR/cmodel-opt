"""IP-independent research contracts. The adapter owns the graph and the evaluator."""

from copy import deepcopy
from hashlib import sha256
import re
from unicodedata import normalize

from .oracle import assess_source
from .theory import _object_schema, _rows_schema, _text, _text_schema
from .theory_check import check_claim, expression_contract

PHASES = ("understand", "model", "challenge", "invent")
COMPLETED = ("understood", "modeled", "challenged", "invented")
IDEA_FIELDS = ("principle", "assumption", "eliminated_work", "counterexample")
_ARGUMENTS = {
    "understand": (
        "Reconstruct the function of the IP from the original program and its observable "
        "contract. Work backwards from outputs, including across time if stateful. For each "
        "load-bearing mechanism cite a real node and source operation, what observable would "
        "break if removed, and which facts remain unknown. Separate structural reachability "
        "from measured influence and implementation choices from required behavior. Explain "
        "which resources scale with support, rate, precision or lifetime. If this is a later "
        "round, reconcile the previous predictions with measured outcomes before choosing a focus."
    ),
    "model": (
        "Convert critical mechanisms into explicit mathematical laws. State input and state "
        "semantics, transitions, invariants, quantization, borders, overflow and legal domains "
        "as relevant. Use a tractable local subproblem to test one high-impact assumption. "
        "Bind every variable to an original port such as p[0] when that is the actual meaning. "
        "Otherwise describe the abstract quantity and the reduction assumptions explicitly. "
        "Do not substitute a fitted target for the reference. Preserve the law even if the "
        "implementation changes. The domain must include at least two inputs.\n"
    ),
    "challenge": (
        "Try to falsify the original design rationale. Which information is truly required "
        "by a downstream consumer? For each law identify a load-bearing design assumption "
        "and a rival explanation. Specify a discriminating input pair or intervention and "
        "a concrete falsifying output, including rare boundary cases. If a reference mismatches "
        "the source, prioritize the mismatch. Do not rationalize contradictory evidence."
    ),
    "invent": (
        "Invent at least two genuinely different algorithmic principles addressing the "
        "challenges. Work from what must remain distinguishable, without an operator menu. "
        "For each, derive a new representation, decision rule, state evolution or execution "
        "structure. Name the actual eliminated work, new overhead and a case that could "
        "break it. Include an exact path where plausible. Parameter changes alone do not "
        "count as a new principle. No implementation code."
    ),
}


def _require(value):
    if not value:
        raise ValueError("invalid research contract")


def policy_card(config):
    _require(
        isinstance(config, dict)
        and set(config) == {"version", "brief", "maxStepsPerRound"}
        and type(config["version"]) is int
        and config["version"] == 1
        and type(config["maxStepsPerRound"]) is int
        and 3 <= config["maxStepsPerRound"] <= 12
    )
    brief = config["brief"]
    _text(brief, maximum=2000)
    return {
        "version": 1,
        "maxStepsPerRound": config["maxStepsPerRound"],
        "briefHash": sha256(brief.encode()).hexdigest(),
    }


def _texts():
    return {"type": "array", "items": _text_schema(), "minItems": 1, "maxItems": 8}


def _fields(*names):
    return {name: _text_schema() for name in names}


def _options(prefix, count):
    return {"enum": [f"{prefix}{i + 1}" for i in range(count)]}


def schema(phase, foundation):
    if phase == "understand":
        return _object_schema(
            {
                "purpose": _text_schema(),
                "mechanisms": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 12,
                    "items": _object_schema(
                        _fields("node", "role", "necessity", "evidence")
                    ),
                },
                "unknowns": _texts(),
            }
        )
    if phase == "model":
        return _rows_schema(
            "models",
            {
                "id": _options("m", 6),
                "node": {
                    "enum": [r["node"] for r in foundation["understand"]["mechanisms"]]
                },
                "law": _text_schema(),
                "bindings": {"type": "object", "additionalProperties": _text_schema()},
                "domain": {
                    "type": "object",
                    "additionalProperties": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 2,
                        "maxItems": 2,
                    },
                },
                "reference": {"type": "string", "maxLength": 512},
                "invariants": _texts(),
            },
            1,
            6,
        )
    if phase == "challenge":
        return _rows_schema(
            "challenges",
            {
                "id": _options("q", 8),
                "model": {"enum": [r["id"] for r in foundation["model"]["models"]]},
                **_fields("assumption", "rival", "distinguishing_input", "falsifier"),
            },
            1,
            8,
        )
    _require(phase == "invent")
    return _rows_schema(
        "ideas",
        {
            "id": _options("d", 8),
            "challenge": {
                "enum": [r["id"] for r in foundation["challenge"]["challenges"]]
            },
            **_fields(*IDEA_FIELDS),
        },
        2,
        8,
    )


def instructions(phase):
    return _ARGUMENTS[phase] + (expression_contract() if phase == "model" else "")


def _strings(values):
    _require(isinstance(values, list) and 1 <= len(values) <= 8)
    return [_text(v) for v in values]


def _validate_row(row, properties):
    _require(isinstance(row, dict) and set(row) == set(properties))
    for name, spec in properties.items():
        if "enum" in spec:
            _require(row[name] in spec["enum"])
        elif spec.get("type") == "string" and name != "reference":
            _text(row[name])


def accept(phase, response, graph, foundation):
    """Bind each stage to its predecessor before sending anything to the next one."""
    properties = schema(phase, foundation)["properties"]
    _require(isinstance(response, dict) and set(response) == set(properties))
    if phase == "understand":
        _text(response["purpose"])
        _strings(response["unknowns"])
        field = "mechanisms"
    else:
        field = next(iter(properties))
    spec, rows = properties[field], response[field]
    _require(
        isinstance(rows, list) and spec["minItems"] <= len(rows) <= spec["maxItems"]
    )
    seen = set()
    distinct = set()
    sources = {}
    for row in rows:
        _validate_row(row, spec["items"]["properties"])
        identifier = row["node"] if phase == "understand" else row["id"]
        _require(identifier not in seen)
        seen.add(identifier)
        if phase == "understand":
            _require(any(n.get("id") == identifier for n in graph["nodes"]))
        elif phase == "model":
            _strings(row["invariants"])
            bindings = row["bindings"]
            _require(
                isinstance(bindings, dict)
                and isinstance(row["domain"], dict)
                and bindings.keys() == row["domain"].keys()
            )
            for value in bindings.values():
                _text(value)
            claim = dict(
                variables=row["domain"],
                reference=row["reference"],
                alternative=row["reference"],
                tolerance=0,
            )
            _require(check_claim(claim)["domain_size"] >= 2)
            sources[identifier] = assess_source(graph, row["node"], bindings, claim)
        elif phase == "invent":
            name = re.sub(r"[\W_]+", "", normalize("NFKC", row["principle"]).casefold())
            _require(name and name not in distinct)
            distinct.add(name)
    if phase == "challenge":
        _require(
            {r["model"] for r in rows}
            == {r["id"] for r in foundation["model"]["models"]}
        )
    return {**deepcopy(response), **({"source_checks": sources} if sources else {})}


def model_for(foundation, identifier):
    idea = next(
        (r for r in foundation["invent"]["ideas"] if r["id"] == identifier), None
    )
    _require(idea)
    question = next(
        (
            q
            for q in foundation["challenge"]["challenges"]
            if q["id"] == idea["challenge"]
        ),
        None,
    )
    _require(question)
    model = next(
        (m for m in foundation["model"]["models"] if m["id"] == question["model"]), None
    )
    _require(model)
    return model
