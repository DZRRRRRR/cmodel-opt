"""Reference-relative acceptance for linear integer Bayer demosaic outputs.

A raster starts at the top-left site of the supplied Bayer pattern. RGB inputs
use R,G,B channel order. Set policy mode to "green" for a standalone green
plane. All frame masks come from the original, with no padding or filtering at
the boundary. See assess() for the report contract.
"""

from collections import defaultdict
import math
from numbers import Real

import numpy as np


PATTERNS = ("RGGB", "GRBG", "GBRG", "BGGR")
RGB = ("R", "G", "B")
PSNR_LIMIT_DB = 50
METRIC_GROUPS = ("false_color", "zipper", "texture", "cfa_site", "border")
POLICY_FIELDS = {
    "schema_version",
    "threshold_note",
    "bit_depth",
    "mode",
    "psnr_gt_db",
    "require_channel_psnr",
    "min_support",
    "edge_min_10bit",
    "edge_direction_ratio",
    "diagonal_edges",
    "neutral_chroma_max_10bit",
    "texture_min_10bit",
    *METRIC_GROUPS,
}
LIMIT_FIELDS = {"p99_limit_10bit", "max_limit_10bit"}


def _require_number(value, name, *, minimum=0, positive=False):
    if (
        isinstance(value, bool)
        or not isinstance(value, Real)
        or not math.isfinite(value)
        or value < minimum
        or (positive and value <= minimum)
    ):
        raise ValueError(f"invalid policy value for {name}")


def _validate_policy(policy):
    if not isinstance(policy, dict):
        raise ValueError("quality policy must be an object")
    if policy.keys() - POLICY_FIELDS:
        raise ValueError(
            f"unknown quality policy fields: {sorted(policy.keys() - POLICY_FIELDS)}"
        )
    if type(policy.get("schema_version")) is not int or policy["schema_version"] != 1:
        raise ValueError("quality policy schema_version must be 1")
    if (
        type(policy.get("psnr_gt_db")) is not int
        or policy["psnr_gt_db"] != PSNR_LIMIT_DB
    ):
        raise ValueError(f"quality policy psnr_gt_db must be {PSNR_LIMIT_DB}")
    if "threshold_note" in policy and not isinstance(policy["threshold_note"], str):
        raise ValueError("quality policy threshold_note must be a string")
    bits = policy.get("bit_depth")
    if type(bits) is not int or not 8 <= bits <= 16:
        raise ValueError("quality policy bit_depth must be an integer in [8, 16]")
    if policy.get("mode") not in ("rgb", "green"):
        raise ValueError("quality policy mode must be rgb or green")
    if type(policy.get("require_channel_psnr")) is not bool:
        raise ValueError("quality policy require_channel_psnr must be boolean")
    if type(policy.get("diagonal_edges", False)) is not bool:
        raise ValueError("quality policy diagonal_edges must be boolean")
    if type(policy.get("min_support")) is not int or policy["min_support"] < 1:
        raise ValueError("quality policy min_support must be a positive integer")
    for name in ("edge_min_10bit", "texture_min_10bit"):
        _require_number(policy.get(name), name, positive=True)
    _require_number(
        policy.get("edge_direction_ratio"), "edge_direction_ratio", minimum=1
    )
    if policy["mode"] == "rgb" or "neutral_chroma_max_10bit" in policy:
        _require_number(
            policy.get("neutral_chroma_max_10bit"), "neutral_chroma_max_10bit"
        )
    for group in METRIC_GROUPS:
        if group == "false_color" and policy["mode"] == "green" and group not in policy:
            continue
        limits = policy.get(group)
        if not isinstance(limits, dict):
            raise ValueError(f"missing quality policy limits for {group}")
        if limits.keys() - LIMIT_FIELDS:
            raise ValueError(
                f"unknown quality policy limits for {group}: {sorted(limits.keys() - LIMIT_FIELDS)}"
            )
        for name in sorted(LIMIT_FIELDS):
            _require_number(limits.get(name), f"{group}.{name}")


def _validate_frame(frame, peak, mode):
    frame_id = frame.get("id")
    if not isinstance(frame_id, str) or not frame_id:
        raise ValueError("frame id must be a nonempty string")
    scene = frame.get("scene")
    if scene is not None and not isinstance(scene, str):
        raise ValueError(f"{frame_id}: scene must be a string or null")
    pattern = frame.get("pattern")
    if pattern not in PATTERNS:
        raise ValueError(f"{frame_id}: pattern must be one of {', '.join(PATTERNS)}")
    reference = frame.get("reference")
    candidate = frame.get("candidate")
    for array in (reference, candidate):
        if not isinstance(array, np.ndarray) or array.dtype.kind not in "iu":
            raise ValueError(f"{frame_id}: input must be an integer NumPy array")
        valid_shape = (
            array.ndim == 2
            if mode == "green"
            else array.ndim == 3 and array.shape[-1] == 3
        )
        if not valid_shape or min(array.shape[:2]) < 3:
            raise ValueError(
                f"{frame_id}: invalid {mode} shape or spatial dimension below 3"
            )
        if int(array.min()) < 0 or int(array.max()) > peak:
            raise ValueError(f"{frame_id}: input values must be in [0, {peak}]")
    if reference.shape != candidate.shape:
        raise ValueError(f"{frame_id}: reference and candidate shapes must match")
    if mode == "green":
        reference = reference[..., None]
        candidate = candidate[..., None]
    return reference.astype(np.int32, copy=False), np.subtract(
        candidate, reference, dtype=np.int32
    )


def _error_histogram(error, peak):
    absolute = np.abs(error)
    return np.bincount(absolute.ravel(), minlength=peak + 1)


def _error_summary(histogram):
    count = int(histogram.sum())
    if not count:
        return dict.fromkeys(("mae", "p99", "max"))
    # Nearest-rank p99 with no interpolation.
    rank = (99 * count + 99) // 100
    return {
        "mae": sum(i * int(n) for i, n in enumerate(histogram) if n) / count,
        "p99": int(np.searchsorted(np.cumsum(histogram), rank)),
        "max": int(np.flatnonzero(histogram)[-1]),
    }


def _psnr(histogram, peak, scope):
    count = int(histogram.sum())
    squared_error = sum(
        int(i) ** 2 * int(histogram[i]) for i in np.flatnonzero(histogram)
    )
    peak_energy = peak * peak * count
    return {
        "db": 10 * math.log10(peak_energy / squared_error) if squared_error else None,
        "exact": squared_error == 0,
        "passes": peak_energy > squared_error * 100_000,
        "scope": scope,
        "sse": squared_error,
        "samples": count,
    }


def _specialist(values, scale, policy, group):
    count = int(values.size)
    stats = dict.fromkeys(("p99_10bit", "max_10bit"))
    failures = []
    if count:
        index = (99 * count + 99) // 100 - 1
        stats = {
            "p99_10bit": float(np.partition(values, index, axis=None)[index] * scale),
            "max_10bit": float(values.max() * scale),
        }
        for name in ("p99", "max"):
            limit = policy[group][f"{name}_limit_10bit"]
            if stats[f"{name}_10bit"] > limit:
                failures.append(f"{name}_10bit exceeds {limit}")
    return {
        "support": count,
        "coverage": "covered" if count else "no_coverage",
        **stats,
        "passes": (not failures) if count else None,
        "failures": failures,
    }


def _second_difference(array, axis):
    if axis == "x":
        return array[1:-1, :-2] + array[1:-1, 2:] - 2 * array[1:-1, 1:-1]
    return array[:-2, 1:-1] + array[2:, 1:-1] - 2 * array[1:-1, 1:-1]


def _diagonal_difference(error, mask, same_sign):
    # Only gather supported centers. When G's gradient points down and right
    # (or up and left), its tangent points down and left (or up and right).
    row, col = np.nonzero(mask)
    tangent_col = np.where(same_sign[row, col], -1, 1)
    row += 1
    col += 1
    curvature = (
        error[row + 1, col + tangent_col]
        + error[row - 1, col - tangent_col]
        - 2 * error[row, col]
    )
    return np.max(np.abs(curvature), axis=1)


def _specialists(reference, error, pattern, channels, peak, policy):
    scale = 1023 / peak
    # Two-pixel centered differences of original G select edge-normal axes.
    green = reference[..., channels.index("G")]
    grad_x = green[1:-1, 2:] - green[1:-1, :-2]
    grad_y = green[2:, 1:-1] - green[:-2, 1:-1]
    diagonal_edges = policy.get("diagonal_edges", False)
    same_sign = np.signbit(grad_x) == np.signbit(grad_y) if diagonal_edges else None
    np.abs(grad_x, out=grad_x)
    np.abs(grad_y, out=grad_y)
    edge_min = policy["edge_min_10bit"] / scale
    direction_ratio = policy["edge_direction_ratio"]
    normal_x = (grad_x >= edge_min) & (grad_x >= direction_ratio * grad_y)
    normal_y = (grad_y >= edge_min) & (grad_y >= direction_ratio * grad_x)
    edge_mask = normal_x | normal_y
    metrics = {}
    if diagonal_edges:
        diagonal = (grad_x >= edge_min) & (grad_y >= edge_min) & ~edge_mask
        values = _diagonal_difference(error, diagonal, same_sign)
        metrics["zipper.diagonal"] = _specialist(values, scale / 2, policy, "zipper")
        edge_mask |= diagonal
    if channels == RGB:
        # Every sample in the cross must be neutral for a neutral-edge center.
        # This excludes real color edges in the original from the denominator.
        neutral = (
            np.ptp(reference, axis=2) <= policy["neutral_chroma_max_10bit"] / scale
        )
        neutral_cross = (
            neutral[1:-1, 1:-1]
            & neutral[:-2, 1:-1]
            & neutral[2:, 1:-1]
            & neutral[1:-1, :-2]
            & neutral[1:-1, 2:]
        )
        residual = error[1:-1, 1:-1]
        metrics["false_color"] = _specialist(
            np.ptp(residual, axis=2)[neutral_cross & edge_mask],
            scale,
            policy,
            "false_color",
        )
    for tangent, mask in (("x", normal_y), ("y", normal_x)):
        # Half the magnitude of the second difference of C-R along the edge.
        # Taking the channel maximum avoids cancellation between colors.
        curvature = _second_difference(error, tangent)
        metrics[f"zipper.{tangent}"] = _specialist(
            np.max(np.abs(curvature), axis=2)[mask], scale / 2, policy, "zipper"
        )
    # Four-neighbor Laplacian, divided by four, on active original details.
    reference_laplacian = _second_difference(reference, "x") + _second_difference(
        reference, "y"
    )
    detail = (
        np.max(np.abs(reference_laplacian), axis=2)
        >= 4 * policy["texture_min_10bit"] / scale
    )
    error_laplacian = _second_difference(error, "x") + _second_difference(error, "y")
    metrics["texture"] = _specialist(
        np.max(np.abs(error_laplacian), axis=2)[detail], scale / 4, policy, "texture"
    )
    for channel_index, channel in enumerate(channels):
        for site_index, site_channel in enumerate(pattern):
            if site_channel != channel:
                continue
            row, col = divmod(site_index, 2)
            metrics[f"cfa_site.{channel}.{row}{col}"] = _specialist(
                np.abs(error[row::2, col::2, channel_index]), scale, policy, "cfa_site"
            )
    border = np.concatenate(
        (
            error[0],
            error[-1],
            error[1:-1, 0],
            error[1:-1, -1],
        )
    )
    metrics["border"] = _specialist(
        np.max(np.abs(border), axis=1), scale, policy, "border"
    )
    return metrics


def _frame_report(frame, peak, policy, channels, total_histogram):
    reference, difference = _validate_frame(frame, peak, policy["mode"])
    histogram = _error_histogram(difference, peak)
    total_histogram += histogram
    scope = "rgb_joint" if channels == RGB else "green"
    psnr = _psnr(histogram, peak, scope)
    metrics = {"psnr": {**psnr, "required": True}}
    failures = {}
    if not psnr["passes"]:
        failures["psnr"] = [f"{scope} PSNR must be > {PSNR_LIMIT_DB} dB"]
    if channels == RGB:
        for index, channel in enumerate(channels):
            name = f"psnr.{channel}"
            channel_psnr = _psnr(
                _error_histogram(difference[..., index], peak), peak, channel
            )
            metrics[name] = {**channel_psnr, "required": policy["require_channel_psnr"]}
            if policy["require_channel_psnr"] and not channel_psnr["passes"]:
                failures[name] = [f"{channel} PSNR must be > {PSNR_LIMIT_DB} dB"]
    specialists = _specialists(
        reference, difference, frame["pattern"], channels, peak, policy
    )
    metrics.update(specialists)
    if channels != RGB:
        metrics["false_color"] = {"status": "not_applicable"}
    failures.update(
        {
            name: result["failures"]
            for name, result in specialists.items()
            if result["failures"]
        }
    )
    return {
        "id": frame["id"],
        "scene": frame.get("scene"),
        "pattern": frame["pattern"],
        "channels": list(channels),
        "passes": not failures,
        "exact": psnr["exact"],
        "error": _error_summary(histogram),
        "metrics": metrics,
        "failures": failures,
    }


def _aggregate(reports, channels, policy):
    psnr = defaultdict(list)
    specialists = defaultdict(list)
    for name in ("zipper.x", "zipper.y", "texture", "border"):
        specialists[name] = []
    if policy.get("diagonal_edges", False):
        specialists["zipper.diagonal"] = []
    if channels == RGB:
        specialists["false_color"] = []
    for report in reports:
        for name, metric in report["metrics"].items():
            if name == "psnr" or name.startswith("psnr."):
                psnr[name].append((report["id"], metric))
            elif "support" in metric:
                specialists[name].append((report["id"], metric))
    result = {}
    scope = "rgb_joint" if channels == RGB else "green"
    psnr_names = (
        ("psnr", "psnr.R", "psnr.G", "psnr.B") if channels == RGB else ("psnr",)
    )
    for name in psnr_names:
        metrics = psnr[name]
        finite = (
            (metric["db"], frame_id)
            for frame_id, metric in metrics
            if metric["db"] is not None
        )
        db, worst_frame = min(finite, default=(None, None))
        result[name] = {
            "db": db,
            "worst_frame": worst_frame,
            "scope": scope if name == "psnr" else name.split(".")[1],
            "exact": bool(metrics) and all(metric["exact"] for _, metric in metrics),
            "passes": bool(metrics) and all(metric["passes"] for _, metric in metrics),
            "required": name == "psnr" or policy["require_channel_psnr"],
        }
    coverage_failures = {}
    for name, metrics in specialists.items():
        support = sum(metric["support"] for _, metric in metrics)
        enough = support >= policy["min_support"]
        if not enough:
            coverage_failures[name] = [
                f"insufficient support ({support} < {policy['min_support']})"
            ]
        stats = {}
        for stat in ("p99", "max"):
            field = f"{stat}_10bit"
            observed = (
                (metric[field], frame_id)
                for frame_id, metric in metrics
                if metric["support"]
            )
            stats[field], stats[f"{stat}_frame"] = max(observed, default=(None, None))
        result[name] = {
            "support": support,
            "coverage": "covered" if enough else "insufficient",
            **stats,
            "passes": enough
            and all(metric["passes"] for _, metric in metrics if metric["support"]),
        }
    if channels != RGB:
        result["false_color"] = {"status": "not_applicable"}
    return result, coverage_failures


def assess(frames, policy):
    """Accept a one-pass frame iterable and policy loaded from quality.json.

    Raises ValueError for malformed inputs. An empty iterable or insufficient
    metric support across the entire set fails acceptance. Supported pixels
    are thresholded within each frame. An unsupported frame reports no coverage
    for that metric. The returned dict is finite JSON. Exact
    PSNR is encoded as db=null and exact=true. Aggregate PSNR is the worst
    finite frame. Aggregate specialist values are worst-case per-frame (and
    per-CFA-phase) statistics, while error pools native-code absolute errors
    across frames and component samples.
    """
    _validate_policy(policy)
    peak = (1 << policy["bit_depth"]) - 1
    channels = RGB if policy["mode"] == "rgb" else ("G",)
    histogram = np.zeros(peak + 1, dtype=np.int64)
    reports = []
    seen_ids = set()
    frame_failures = {}
    for frame in frames:
        if not isinstance(frame, dict):
            raise ValueError("frame must be an object")
        frame_id = frame.get("id")
        if isinstance(frame_id, str) and frame_id in seen_ids:
            raise ValueError(f"duplicate frame id: {frame_id}")
        report = _frame_report(frame, peak, policy, channels, histogram)
        seen_ids.add(frame_id)
        reports.append(report)
        if report["failures"]:
            frame_failures[frame_id] = report["failures"]
    metrics, coverage_failures = _aggregate(reports, channels, policy)
    failures = {}
    if frame_failures:
        failures["frames"] = frame_failures
    if coverage_failures:
        failures["coverage"] = coverage_failures
    if not reports:
        failures["input"] = ["no frames supplied"]
    return {
        "mode": policy["mode"],
        "bit_depth": policy["bit_depth"],
        "passes": not failures,
        "exact": bool(reports) and all(report["exact"] for report in reports),
        "error": _error_summary(histogram),
        "count": len(reports),
        "metrics": metrics,
        "frames": reports,
        "failures": failures,
    }
