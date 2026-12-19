"""Validate causal research references and the public boundary independently of the lab."""

import re

from .study_evidence import _count, _digest, _keys, _time, _USAGE_FIELDS

ACTIONS = {
    "hypothesis": ("recorded",),
    "test": ("supported", "counterexample"),
    "probe": ("supported", "counterexample", "unavailable"),
    "program": ("supported", "counterexample", "unavailable"),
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
    require(type(key) is str and re.fullmatch(r"single-(?:0[1-9]|10)", key))


def validate_policy(policy):
    _keys(
        policy,
        (
            "version",
            "briefHash",
            "maxActionsPerRound",
            "providers",
            "developmentProbes",
        ),
    )
    require(
        _count(policy["version"])
        and policy["version"] == 1
        and _digest(policy["briefHash"])
    )
    require(
        _count(policy["maxActionsPerRound"]) and 2 <= policy["maxActionsPerRound"] <= 40
    )
    require(type(policy["developmentProbes"]) is bool)
    roles = policy["providers"]
    require(type(roles) is dict and set(roles) in ({"lead"}, {"lead", "reviewer"}))
    for identity in roles.values():
        _keys(identity, ("kind", "fingerprint"))
        require(
            identity["kind"] in ("local", "openai-compatible")
            and _digest(identity["fingerprint"])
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
                if step["action"] != "program"
                or history[parent]["action"] == "hypothesis"
            )
        elif step["status"] == "challenged":
            review = history[step["parents"][0]]
            ready.difference_update(review["parents"])
    return ready


def validate_rounds(rounds, policy, *, complete=False):
    validate_policy(policy)
    limit = policy["maxActionsPerRound"]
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
            _keys(step, _FIELDS)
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
            elif action == "program":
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
