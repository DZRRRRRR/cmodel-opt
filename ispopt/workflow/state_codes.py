"""Bounds on a branch interface h(X) when downstream can also observe Y.

Use only integer development rows. No state values, fitted codebook, conflict
graph, source data, or proposed implementation leaves this module.
"""

from collections import defaultdict
from fractions import Fraction
from itertools import combinations

from .information import _MAX_ERROR, _validated


def _group(rows, encoded, retained):
    """Group observed X states by Y, reducing repeated (X,Y) to extrema."""
    by_context = defaultdict(dict)
    states = set()
    for row in rows:
        x = tuple(row[i] for i in encoded)
        y = tuple(row[i] for i in retained)
        states.add(x)
        low, high = by_context[y].get(x, (row[-1], row[-1]))
        by_context[y][x] = min(low, row[-1]), max(high, row[-1])
    # Ordered state IDs make the scalar interval test and tie breaks reproducible.
    ids = {value: index for index, value in enumerate(sorted(states))}
    return [
        {ids[x]: interval for x, interval in group.items()}
        for group in by_context.values()
    ], len(ids)


def _coverage(groups, n):
    seen = repeated = 0
    tested = [0] * n
    for group in groups:
        mask = sum(1 << index for index in group)
        repeated |= seen & mask
        seen |= mask
        for index in group:
            tested[index] |= mask ^ (1 << index)
    return repeated.bit_count(), sum(mask.bit_count() for mask in tested) // 2


def _bounds(adjacency):
    # A constructed clique is a lower bound. A complete proper coloring is
    # an upper bound. Neither greedy construction needs an optimality claim.
    order = sorted(range(len(adjacency)), key=lambda i: (-adjacency[i].bit_count(), i))
    clique = 0
    colors = []
    for i in order:
        neighbors = adjacency[i]
        if neighbors & clique == clique:
            clique |= 1 << i
        for color, members in enumerate(colors):
            if not neighbors & members:
                colors[color] |= 1 << i
                break
        else:
            colors.append(1 << i)
    return clique.bit_count(), len(colors)


def _intervals(adjacency):
    # An incompatible ordered pair i < j requires a cut in [i+1, j].
    # Taking the earliest right endpoint hits the maximum compatible prefix.
    segments, active = 1, 0
    for i, incompatible in enumerate(adjacency):
        if incompatible & active:
            segments += 1
            active = 0
        active |= 1 << i
    return segments


def _analyze(groups, n, encoded, retained, max_error):
    adjacency = [0] * n
    span = 2 * max_error
    for group in groups:
        if any(high - low > span for low, high in group.values()):
            # Even a unique code per X cannot undo this lost distinction.
            return None
        for (i, (low, high)), (j, (other_low, other_high)) in combinations(
            group.items(), 2
        ):
            if high - other_low > span or other_high - low > span:
                adjacency[i] |= 1 << j
                adjacency[j] |= 1 << i
    lower, upper = _bounds(adjacency)
    reused, tested = _coverage(groups, n)
    return {
        "encoded": list(encoded),
        "retained": list(retained),
        "max_error": max_error,
        "distinct_states": n,
        "contexts": len(groups),
        "reused_states": reused,
        "tested_pairs": tested,
        "incompatible_pairs": sum(row.bit_count() for row in adjacency) // 2,
        "clique_lower_bound": lower,
        "coloring_upper_bound": upper,
        "interval_state_minimum": _intervals(adjacency) if len(encoded) == 1 else None,
    }


def analyze_cut(rows, encoded, retained, max_error):
    """Bound the state count for integer g(h(X), Y) on these rows alone.

    Columns outside X and Y are unavailable to this hypothetical implementation.
    An empty Y is allowed. A conflicting repeat of (X,Y) makes the partition
    infeasible, even with an arbitrarily large code. Return None in that case
    or when the input contract is invalid.
    """
    data = _validated(rows)
    if (
        data is None
        or type(max_error) is not int
        or not 0 <= max_error <= _MAX_ERROR
        or not isinstance(encoded, (tuple, list))
        or not encoded
        or not isinstance(retained, (tuple, list))
    ):
        return None
    columns = (*encoded, *retained)
    if any(type(i) is not int or not 0 <= i < len(data[0]) - 1 for i in columns):
        return None
    if len(set(columns)) != len(columns):
        return None
    groups, n = _group(data, encoded, retained)
    return _analyze(groups, n, encoded, retained, max_error)


def _partitions(track):
    # Probe interfaces around a single column on either side, for at most
    # eight previously established inclusion-minimal viable subsets.
    for subset in track["minimal"]:
        selected = subset["columns"]
        if len(selected) > 1:
            for i in selected:
                rest = tuple(j for j in selected if i != j)
                yield (i,), rest
                yield rest, (i,)


def _options(rows, track):
    ranked = []
    for encoded, retained in sorted(set(_partitions(track))):
        groups, n = _group(rows, encoded, retained)
        reused, tested = _coverage(groups, n)
        # A unique identifier in place of X or Y provides no comparison of
        # a reusable encoding across contexts. Never promote those as designs.
        if reused < 2 or not tested:
            continue
        support = min(Fraction(reused, n), Fraction(2 * tested, n * (n - 1)))
        ranked.append((-support, -tested, encoded, retained))
    results = []
    for support, pairs, encoded, retained in sorted(ranked)[:4]:
        groups, n = _group(rows, encoded, retained)
        cut = _analyze(groups, n, encoded, retained, track["max_error"])
        if cut and cut["incompatible_pairs"]:
            ordered = cut["interval_state_minimum"]
            upper = cut["coloring_upper_bound"]
            # Prefer a demonstrable distinction between a non-monotone
            # encoding and ordered bins, then any feasible state contraction.
            key = (not (ordered and ordered > upper), upper >= n, support, pairs)
            results.append((key, cut))
    return [item for _, item in sorted(results, key=lambda row: row[0])[:2]]


def state_interfaces(rows, study):
    """Return small, aggregate-only questions, never a learned lookup table."""
    exact = _options(rows, study["exact"])
    bounded = study["bounded"]
    return {
        "exact": exact,
        "bounded": (
            _options(rows, bounded) if bounded and bounded["max_error"] > 0 else []
        ),
    }
