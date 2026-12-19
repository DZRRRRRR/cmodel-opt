"""Replay research priorities on strict development prefixes, never estimate imaginary gains."""

from collections import Counter

from .lead_evidence import POLICIES

_INSTRUCTIONS = {
    "mechanism_first": "Trace the signal or state the proposed mechanism removes. Test its necessity and design an implementation check or an isolated control before broadening the search.",
    "counterexample_first": "Stress the weakest assumption on boundaries and directional changes. Revise the model using the smallest failure before optimizing implementation cost.",
    "cost_first": "Account for removed and introduced operations, storage lifetime and traffic relative to one parent. Predict the bottleneck and test a competing resource tradeoff.",
    "adaptive": "Identify the largest unanswered question and choose a discriminating experiment.",
}
_MECHANISM = {
    "implementation_mismatch",
    "implementation_unknown",
    "invalid",
    "duplicate",
    "evaluation_failed",
    "gain_unisolated",
    "quality_confounded",
}
_QUALITY = {"quality_failed", "counterexample", "challenged"}
_COST = {"forecast_missed", "cost_transfer", "no_net_gain", "control_not_beaten"}


def _signals(engineering, records):
    signals = []
    for reading in engineering:
        attribution = reading.get("attribution") or {}
        diagnosis = attribution.get("diagnosis")
        if attribution.get("controls_for") and diagnosis == "implementation_mismatch":
            # The omission is deliberate. A measured quality failure still matters.
            if attribution.get("passes") is False:
                signals.append("quality_failed")
            continue
        if diagnosis:
            signals.append(diagnosis)
        elif reading.get("verdict") == "missed":
            signals.append("forecast_missed")
    for r in records:
        status = r["evidence"]["status"]
        if status in ("counterexample", "challenged"):
            signals.append(status)
    return signals


def _focus(signal):
    for group, name in (
        (_QUALITY, "counterexample_first"),
        (_MECHANISM, "mechanism_first"),
        (_COST, "cost_first"),
    ):
        if signal in group:
            return name
    return "adaptive"


def _choose(policy, signals):
    counts = Counter(_focus(s) for s in signals)
    counts.pop("adaptive", None)
    # An explicit strategy supplies an initial preference. Repeated contrary
    # evidence must still be able to redirect the next investigation.
    if policy != "adaptive":
        counts[policy] += 1
    return max(counts, key=counts.get) if counts else "adaptive"


def decision(policy, engineering, records):
    signals = _signals(engineering[-8:], records[-12:])
    priority = _choose(policy, signals)
    return dict(
        policy=policy,
        priority=priority,
        reason=signals[-8:],
        instruction=_INSTRUCTIONS[priority],
        preferredTools={
            "mechanism_first": ["intervene", "test", "review"],
            "counterexample_first": ["test", "science", "program", "transfer"],
            "cost_first": ["probe", "hypothesis", "intervene"],
            "adaptive": [],
        }[priority],
    )


def replay(histories, current="adaptive"):
    """Score ability to anticipate measured failure types, never counterfactual quality."""
    scores = {policy: 0 for policy in POLICIES}
    rows = []
    for history in histories:
        engineering, records = [], []
        for turn in history:
            choices = {
                p: decision(p, engineering, records)["priority"] for p in POLICIES
            }
            observed = sorted(
                set(_focus(s) for s in _signals(turn["engineering"], turn["records"]))
                - {"adaptive"}
            )
            for p, choice in choices.items():
                scores[p] += int(choice in observed)
            rows.append(
                dict(
                    sequence=len(rows) + 1,
                    prefixRounds=turn["round"] - 1,
                    choices=choices,
                    observed=observed,
                )
            )
            records.extend(turn["records"])
            engineering.extend(turn["engineering"])
    best = max(scores.values())
    winners = [p for p in POLICIES if scores[p] == best]
    return dict(
        policy=current if current in winners else winners[0],
        scores=scores,
        rounds=rows,
        informativeRounds=sum(bool(r["observed"]) for r in rows),
        metric="prioritized_an_observed_failure_class",
        scope="prefix_replay_no_counterfactual_gain",
    )
