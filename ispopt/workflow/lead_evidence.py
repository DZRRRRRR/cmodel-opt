"""Validate causal research references and the public boundary independently of the lab."""

import re

from . import research_depth, research_lineage
from .study_evidence import _count, _digest, _keys, _time, _USAGE_FIELDS

ACTIONS = {
    "hypothesis": ("recorded",),
    "test": ("supported", "counterexample"),
    "probe": ("supported", "counterexample", "unavailable"),
    "program": ("supported", "counterexample", "unavailable"),
    "science": ("supported", "counterexample", "unavailable"),
    "intervene": ("supported", "counterexample", "unavailable"),
    "transfer": ("supported", "counterexample", "unavailable"),
    "review": ("review_requested",),
    "critique": ("challenged", "endorsed"),
    "handoff": ("handed_off",),
    "abstain": ("abstained",),
    "unknown": ("interrupted", "invalid_response", "transport_error"),
}
SOURCES = (
    "source_exhaustive",
    "source_sampled",
    "declared_subproblem",
    "reference_mismatch",
)
_FIELDS = (
    "index",
    "id",
    "role",
    "action",
    "parents",
    "status",
    "checked",
    "source",
    "startedAt",
    "endedAt",
    "durationMs",
    "usage",
    "requestHash",
    "responseHash",
)


def require(value):
    if not value:
        raise ValueError("inconsistent lead research evidence")


def group_id(key):
    require(type(key) is str and re.fullmatch(r"(?:single|system)-(?:0[1-9]|10)", key))


def research_group_ids(groups):
    keys = set()
    research = []
    for group in groups:
        key = group["id"]
        require(type(key) is str and key not in keys)
        keys.add(key)
        if group["strategy"] == "direct":
            require(re.fullmatch(r"direct-(?:0[1-9]|10)", key))
        else:
            require(group["strategy"] == "research")
            group_id(key)
            research.append(key)
    require(research)
    return research


POLICIES = ("adaptive", "mechanism_first", "counterexample_first", "cost_first")


def validate_policy(policy):
    require(type(policy) is dict)
    v2 = policy.get("version") == 2
    _keys(
        policy,
        (
            "version",
            "briefHash",
            "maxActionsPerRound",
            "providers",
            "developmentProbes",
            *(("policy",) if v2 else ()),
            *(("depth",) if v2 and "depth" in policy else ()),
            *(
                ("developmentInterventions",)
                if v2 and "developmentInterventions" in policy
                else ()
            ),
            *(("libraryHash",) if v2 and "libraryHash" in policy else ()),
            *(("libraryLineage",) if v2 and "libraryLineage" in policy else ()),
        ),
    )
    require(
        _count(policy["version"])
        and policy["version"] in (1, 2)
        and _digest(policy["briefHash"])
    )
    require(
        _count(policy["maxActionsPerRound"]) and 2 <= policy["maxActionsPerRound"] <= 40
    )
    require(type(policy["developmentProbes"]) is bool)
    if v2:
        require(
            "developmentInterventions" not in policy
            or policy["developmentInterventions"] is True
        )
        require(policy["policy"] in POLICIES)
        if "depth" in policy:
            require(
                policy["depth"] == "deep"
                and policy["maxActionsPerRound"] >= research_depth.MIN_ACTIONS
            )
        require("libraryHash" not in policy or _digest(policy["libraryHash"]))
        if "libraryLineage" in policy:
            require("libraryHash" in policy)
            research_lineage.validate(policy["libraryLineage"])
    roles = policy["providers"]
    require(type(roles) is dict and set(roles) in ({"lead"}, {"lead", "reviewer"}))
    for identity in roles.values():
        _keys(
            identity,
            (
                "kind",
                "fingerprint",
                *(
                    {"strategyFingerprint"}
                    if "strategyFingerprint" in identity
                    else set()
                ),
            ),
        )
        require(
            identity["kind"] in ("local", "openai-compatible")
            and _digest(identity["fingerprint"])
            and (
                "strategyFingerprint" not in identity
                or _digest(identity["strategyFingerprint"])
            )
        )
    require(
        len({"strategyFingerprint" in identity for identity in roles.values()}) == 1
    )


def final_state(steps, limit):
    return {
        "handoff": "handoff",
        "abstain": "abstained",
        "unknown": "failed",
    }.get(steps[-1]["action"], "step_limit" if len(steps) == limit else "in_progress")


def _metadata(step, previous):
    start = _time(step["startedAt"])
    require(previous is None or previous <= start)
    require(_digest(step["requestHash"]))
    require(
        _digest(step["responseHash"])
        if step["action"] != "unknown"
        else step["responseHash"] is None
    )
    usage = step["usage"]
    require(
        type(usage) is dict
        and all(k in _USAGE_FIELDS and _count(v) for k, v in usage.items())
    )
    if step["status"] == "interrupted":
        require(step["endedAt"] is None and step["durationMs"] is None and not usage)
        return None
    end = _time(step["endedAt"])
    require(start <= end and _count(step["durationMs"]))
    return end


def eligible(history):
    """A negative measurement or review against a parent requires a new revision."""
    ready = set()
    for identifier, step in history.items():
        if step["status"] in ("recorded", "supported"):
            ready.add(identifier)
        elif step["status"] == "counterexample":
            # A failed new program may cite a working control or an earlier repair.
            # It can refute its explicit hypothesis, not invalidate those measurements.
            ready.difference_update(
                parent
                for parent in step["parents"]
                if step["action"] not in ("program", "science", "transfer")
                or history[parent]["action"] == "hypothesis"
            )
        elif step["status"] == "challenged":
            review = history[step["parents"][0]]
            ready.difference_update(review["parents"])
    return ready


def validate_rounds(rounds, policy, *, complete=False):
    validate_policy(policy)
    limit = policy["maxActionsPerRound"]
    deep = policy.get("depth") == "deep"
    require(type(rounds) is list and len(rounds) <= 20 and (not complete or rounds))
    history = {}
    previous = None
    for turn, report in enumerate(rounds, 1):
        _keys(report, ("round", "steps", "selected", "stop"))
        steps = report["steps"]
        require(_count(report["round"]) and report["round"] == turn)
        require(type(steps) is list and 1 <= len(steps) <= limit)
        pending = None
        for index, step in enumerate(steps, 1):
            _keys(step, (*_FIELDS, "depth") if deep and "depth" in step else _FIELDS)
            require(
                _count(step["index"])
                and step["index"] == index
                and step["id"] == f"r{turn}a{index}"
            )
            action, status, parents = step["action"], step["status"], step["parents"]
            require(
                type(action) is str and action in ACTIONS and status in ACTIONS[action]
            )
            require(
                type(parents) is list
                and len(parents) <= 16
                and all(type(p) is str and p in history for p in parents)
            )
            require(len(set(parents)) == len(parents))
            require(step["role"] == ("reviewer" if pending else "lead"))
            if action == "unknown":
                require(not parents)
            elif pending:
                require(action == "critique" and parents == [pending])
            else:
                require(action != "critique")
            if action == "review":
                require(
                    "reviewer" in policy["providers"] and parents and index + 1 < limit
                )
            if index == limit:
                require(action in ("unknown", "handoff", "abstain"))
            if action == "handoff":
                require(parents and set(parents) <= eligible(history))
            if action in ("handoff", "abstain", "unknown"):
                require(index == len(steps))
            count, source = step["checked"], step["source"]
            if action == "test":
                require(source in SOURCES and _count(count) and 1 <= count <= 4096)
                require(source != "reference_mismatch" or status == "counterexample")
                require(source != "source_sampled" or count == 4096)
            elif action == "intervene":
                require(policy["version"] == 2 and _count(count))
                if status == "unavailable":
                    require(count == 0 and source is None)
                elif source == "graph_sampled":
                    require(count == 4096)
                elif source == "development_intervention":
                    require(
                        policy.get("developmentInterventions") is True
                        and 4 <= count <= 256
                    )
                else:
                    require(source == "graph_exhaustive" and 1 <= count <= 4096)
            elif action in ("program", "science", "transfer"):
                require(action == "program" or policy["version"] == 2)
                require(
                    action != "transfer"
                    or ("libraryHash" in policy and source != "development_trace")
                )
                require(_count(count))
                if status == "unavailable":
                    require(count == 0 and source is None)
                elif source == "development_trace":
                    require(policy["developmentProbes"] and 1 <= count <= 512)
                elif source == "source_sampled":
                    require(count == 4096)
                else:
                    require(source == "source_exhaustive" and 1 <= count <= 4096)
            elif action == "probe":
                require(
                    _count(count)
                    and 0 <= count <= 512
                    and source in (None, "development_trace")
                )
                if status != "unavailable":
                    require(
                        policy["developmentProbes"]
                        and count > 0
                        and source == "development_trace"
                    )
                else:
                    require(
                        source is None and (count == 0 or policy["developmentProbes"])
                    )
            else:
                require(count is None and source is None)
            if deep:
                require(research_depth.valid_projection(step))
                if action == "handoff":
                    require(
                        research_depth.selected(
                            step["depth"], parents, history, turn, eligible(history)
                        )
                    )
            pending = step["id"] if action == "review" else None
            previous = _metadata(step, previous)
            history[step["id"]] = step
        stop = final_state(steps, limit)
        require(
            report["stop"] == stop
            and (stop == "handoff" or (not complete and turn == len(rounds)))
        )
        require(
            report["selected"] == (steps[-1]["parents"] if stop == "handoff" else [])
        )
