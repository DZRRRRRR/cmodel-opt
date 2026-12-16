"""Sample-only lower bounds for deterministic integer outputs from selected signals."""

from dataclasses import dataclass
from math import floor, isfinite


_MAX_ROWS = 512
_MAX_SIGNALS = 8
_MAX_MINIMAL = 8
_MIN_VALUE = -(2**31)
_MAX_VALUE = 2**31 - 1
_MAX_ERROR = 2**31
_LIMITATIONS = (
    "supplied_development_trace_only",
    "singleton_buckets_do_not_test_conflicts",
    "population_quality_and_equivalence_unverified",
    "realization_and_cost_unmeasured",
)


@dataclass
class _Bucket:
    """Transient extrema, used only to compute aggregate support and conflicts."""

    low: tuple
    high: tuple
    size: int = 1

    def include(self, row):
        # Compare output first and use the signal tuple as a stable tie-break.
        if (row[-1], row) < (self.low[-1], self.low):
            self.low = row
        if (row[-1], row) > (self.high[-1], self.high):
            self.high = row
        self.size += 1


@dataclass(frozen=True)
class _Summary:
    mask: int
    columns: tuple
    bucket_count: int
    largest_bucket: int
    output_gap: int
    distinguishing_mask: int

    @property
    def lower_bound(self):
        return (self.output_gap + 1) // 2


def _validated(trace):
    if type(trace) is not list or not 1 <= len(trace) <= _MAX_ROWS:
        return None
    first = trace[0]
    if type(first) is not list or not 2 <= len(first) <= _MAX_SIGNALS + 1:
        return None
    width = len(first)
    if any(
        type(row) is not list
        or len(row) != width
        or any(
            type(value) is not int or not _MIN_VALUE <= value <= _MAX_VALUE
            for value in row
        )
        for row in trace
    ):
        return None
    return [tuple(row) for row in trace]


def _limit(max_error):
    if type(max_error) is int and max_error >= 0:
        return min(max_error, _MAX_ERROR)
    if type(max_error) is float and isfinite(max_error) and max_error >= 0:
        return floor(min(max_error, _MAX_ERROR))
    return None


def _columns(mask, size):
    return tuple(i for i in range(size) if mask & (1 << i))


def _summarize(rows, mask, size):
    columns = _columns(mask, size)
    buckets = {}
    for row in rows:
        key = tuple(row[i] for i in columns)
        bucket = buckets.get(key)
        if bucket is None:
            buckets[key] = _Bucket(row, row)
        else:
            bucket.include(row)

    maximum_gap, largest, distinguishing = 0, 0, 0
    for bucket in buckets.values():
        largest = max(largest, bucket.size)
        gap = bucket.high[-1] - bucket.low[-1]
        if gap == 0 or gap < maximum_gap:
            continue
        other = sum(1 << i for i in range(size) if bucket.high[i] != bucket.low[i])
        if gap > maximum_gap or (other.bit_count(), other) < (
            distinguishing.bit_count(),
            distinguishing,
        ):
            maximum_gap, distinguishing = gap, other
    return _Summary(mask, columns, len(buckets), largest, maximum_gap, distinguishing)


def _track(summaries, threshold, width):
    viable = {s.mask for s in summaries if s.lower_bound <= threshold}
    minimal = [
        s
        for s in summaries
        if s.mask in viable
        and all((s.mask ^ (1 << i)) not in viable for i in s.columns)
    ]
    minimal.sort(key=lambda s: (len(s.columns), s.lower_bound, s.columns))
    failures = [s for s in summaries if s.mask not in viable]
    example = min(
        failures,
        key=lambda s: (-len(s.columns), -s.lower_bound, s.columns),
        default=None,
    )
    return {
        "max_error": threshold,
        "minimal_count": len(minimal),
        "minimal": [
            {
                "columns": list(s.columns),
                "minimum_worst_case_error": s.lower_bound,
                "bucket_count": s.bucket_count,
                "largest_bucket": s.largest_bucket,
            }
            for s in minimal[:_MAX_MINIMAL]
        ],
        "conflict": (
            {
                "columns": list(example.columns),
                "output_gap": example.output_gap,
                "minimum_worst_case_error": example.lower_bound,
                "distinguishing_columns": list(
                    _columns(example.distinguishing_mask, width)
                ),
            }
            if example is not None
            else None
        ),
    }


def information_study(trace, max_error=None):
    """Analyze 1–8 signal columns followed by one signed 32-bit integer output.

    Every subset is checked, including the empty subset (a constant prediction).
    The interval midpoint of a bucket's smallest and largest outputs minimizes
    worst-case integer error in that bucket. Only the resulting lower bounds,
    aggregate counts and column indexes leave this routine. The bounded track
    uses the effective integer threshold, rounded down and capped at the
    maximum possible bound for signed 32-bit values.
    """
    result = {
        "version": 1,
        "status": "unavailable",
        "scope": "supplied_development_trace_only",
        "coverage": None,
        "exact": None,
        "bounded": None,
        "limitations": list(_LIMITATIONS),
    }
    rows = _validated(trace)
    if rows is None:
        return {**result, "reason": "invalid_trace"}
    width = len(rows[0]) - 1
    summaries = [_summarize(rows, mask, width) for mask in range(1 << width)]
    effective_limit = _limit(max_error)
    num_rows = len(rows)
    return {
        **result,
        "status": "observed",
        "coverage": {
            "rows": num_rows,
            "signal_columns": width,
            "subsets_examined": len(summaries),
            "full_signal_buckets": summaries[-1].bucket_count,
            "one_to_one_columns": [
                i for i in range(width) if summaries[1 << i].bucket_count == num_rows
            ],
        },
        "exact": _track(summaries, 0, width),
        "bounded": (
            _track(summaries, effective_limit, width)
            if effective_limit is not None
            else None
        ),
    }
