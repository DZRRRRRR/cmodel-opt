"""Check which reference values the proposed visible signals can distinguish."""

from dataclasses import dataclass
from math import prod

from .theory_check import (
    _POINT_LIMIT,
    _claim_fields,
    _evaluate,
    _interval,
    _parse,
    _points,
)


@dataclass(frozen=True)
class _Observation:
    inputs: dict
    reference: int
    alternative: int


def _resolves(groups, variable, bits):
    mask = (1 << bits) - 1
    for group in groups:
        references = {}
        for observation in group:
            low_bits = observation.inputs[variable] & mask
            if (
                references.setdefault(low_bits, observation.reference)
                != observation.reference
            ):
                return False
    return True


def _repairs(ambiguous, variables):
    if not ambiguous:
        return []
    repairs = []
    for variable in variables:
        if not _resolves(ambiguous, variable, 16):
            continue
        # Adding a bit only splits buckets, so exact distinguishability is monotone.
        low, high = 1, 16
        while low < high:
            middle = (low + high) // 2
            if _resolves(ambiguous, variable, middle):
                high = middle
            else:
                low = middle + 1
        repairs.append({"variable": variable, "low_bits": low})
    return sorted(repairs, key=lambda repair: repair["low_bits"])


def _pair(left, right, visible, field):
    return {
        "left": {"inputs": left.inputs, field: getattr(left, field)},
        "right": {"inputs": right.inputs, field: getattr(right, field)},
        "signals": list(visible),
    }


def analyze_representation(claim, signals: list[str]) -> dict:
    """Measure the reference ambiguity of one to four visible integer signals.

    The lower bound is exact for unconstrained integer decoders on the checked
    points. Repairs consider only adding one input variable's low bits to all
    original signals and must resolve every observed reference collision.
    """
    variables, tolerance = _claim_fields(claim)
    if type(signals) is not list or not 1 <= len(signals) <= 4:
        raise ValueError("provide one to four visible signal expressions")
    reference = _parse(claim["reference"], variables)
    alternative = _parse(claim["alternative"], variables)
    terms = [_parse(signal, variables) for signal in signals]
    axes = tuple(variables.values())
    domain_size = prod(high - low + 1 for low, high in axes)
    scope = "exhaustive_domain"
    if domain_size > _POINT_LIMIT:
        for term in (reference, alternative, *terms):
            _interval(term, variables)
        scope = "sampled_domain"

    groups = {}
    checked = 0
    for point in _points(axes, domain_size):
        inputs = dict(zip(variables, point))
        visible = tuple(_evaluate(term, inputs) for term in terms)
        observation = _Observation(
            inputs, _evaluate(reference, inputs), _evaluate(alternative, inputs)
        )
        groups.setdefault(visible, []).append(observation)
        checked += 1

    ambiguous = []
    largest_span = 0
    witness = None
    decoder_violation = None
    for visible, group in groups.items():
        left = min(group, key=lambda observation: observation.reference)
        right = max(group, key=lambda observation: observation.reference)
        span = right.reference - left.reference
        if span:
            ambiguous.append(group)
        if span > largest_span:
            largest_span = span
            witness = _pair(left, right, visible, "reference")
        if decoder_violation is None:
            first = group[0]
            for observation in group[1:]:
                if first.alternative != observation.alternative:
                    decoder_violation = _pair(
                        first, observation, visible, "alternative"
                    )
                    break

    minimum_worst_error = (largest_span + 1) // 2
    return {
        "status": (
            "information_loss"
            if minimum_worst_error > tolerance
            else "no_conflict_observed"
        ),
        "scope": scope,
        "checked": checked,
        "domain_size": domain_size,
        "buckets": len(groups),
        "ambiguous_buckets": len(ambiguous),
        "minimum_worst_error": minimum_worst_error,
        "witness": witness,
        "decoder_violation": decoder_violation,
        "repairs": _repairs(ambiguous, variables),
    }
