"""Synthetic ISP decision replacement experiment. Run with Python 3 and NumPy."""
import argparse
import json
from collections import deque
from math import isqrt

import numpy as np

ROW, COL = np.mgrid[-2:3, -2:3]
T = 12  # fixed RMS threshold in 10-bit output units
# For a reference smooth decision: (9*abs(center-mean) - 4)^2 <= 1800*T^2
# when the rounded gap is positive. This bound is conservative.
MAX_SMOOTH_GAP = (isqrt(1800 * T**2) + 4) // 9
SCENES = ("flat", "noise", "step_x", "step_y", "diag", "line", "checker",
          "impulse", "ramp", "outer_x", "outer_y")


def scenes(seed, n):
    rng = np.random.default_rng(seed)
    patches = []
    for kind in SCENES:
        base = rng.integers(160, 864, (n, 1, 1))
        amp = rng.integers(8, 129, (n, 1, 1)) * rng.choice([-1, 1], (n, 1, 1))
        sigma = rng.integers(1, 9, (n, 1, 1))
        offset = rng.integers(0, 2, (n, 1, 1))
        mask = {
            "flat": 0, "noise": 0, "step_x": COL >= offset,
            "step_y": ROW >= offset, "diag": COL + ROW >= offset,
            "line": COL == 0, "checker": (COL + ROW) % 2,
            "impulse": (ROW == 0) & (COL == 0), "ramp": (COL + ROW) / 5,
            "outer_x": COL == 2, "outer_y": ROW == 2,
        }[kind]
        if kind == "noise":
            sigma = rng.integers(9, 28, (n, 1, 1))
        noise = rng.normal(size=(n, 5, 5)) * sigma
        patches.append(np.clip(np.rint(base + amp * mask + noise), 0, 1023).astype(np.int64))
    return np.concatenate(patches)


def actions(p):
    center = p[:, 2, 2]
    mean = (p[:, 1:4, 1:4].sum(axis=(1, 2)) + 4) // 9
    return center, mean


def reference(p):
    total = p.sum(axis=(1, 2))
    return 25 * (p * p).sum(axis=(1, 2)) - total**2 <= 625 * T**2


def edge_flag(delta, rule):
    """One bit per output column, evaluated before the extra one-line delay."""
    changed = delta > 2 * T
    if rule == "one":
        return changed[:, 2]
    if rule == "any":
        return changed.any(axis=1)
    majority = changed.sum(axis=1) >= 3
    if rule == "vote":
        return majority
    if rule == "mixed":
        return majority | (delta > 5 * T).any(axis=1)
    raise ValueError(rule)


def features(p):
    """Name, logical line bits per image column, score, forced bypass mask."""
    center, mean = actions(p)
    off = np.zeros(len(p), dtype=bool)
    cross = abs(p[:, 2, 1] - p[:, 2, 3]) + abs(p[:, 1, 2] - p[:, 3, 2])
    yield "opposite3", 20, cross, off
    d = abs(p - mean[:, None, None])
    yield "inner3", 20, d[:, 1:4, 1:4].sum(axis=(1, 2)), off
    wide = d[:, 1:4, :].sum(axis=(1, 2))
    yield "wide", 20, wide, off
    # Full-window alternatives separate the effect of support from the statistic.
    yield "full_sad", 40, d.sum(axis=(1, 2)), off
    yield "range5", 40, p.max(axis=(1, 2)) - p.min(axis=(1, 2)), off
    yield "excess5", 40, np.maximum(d - T, 0).sum(axis=(1, 2)), off
    top, bottom = abs(p[:, 0, :] - p[:, 1, :]), abs(p[:, 4, :] - p[:, 3, :])
    for rule in ("one", "any", "vote", "mixed"):
        yield rule, 31, wide, edge_flag(top, rule) | edge_flag(bottom, rule)
    veto = edge_flag(top, "vote") | edge_flag(bottom, "vote")
    yield "guard", 31, wide, veto | (abs(center - mean) > MAX_SMOOTH_GAP)


def fit(score, veto, cost, target):
    # Gated pixels always pass through. Their contribution is constant in the cutoff.
    # Minimize pixel MAE over nonnegative integer cutoffs. Ties use the smallest.
    delta = np.where(veto, 0, np.where(target, -cost, cost))
    return int(np.argmin(np.cumsum(np.bincount(score, weights=delta))))


def probes():
    # Identical middle 3x5 and center. Only the outer context changes.
    p = np.full((4, 5, 5), 512, dtype=np.int64)
    p[:, 2, 2] = 560
    p[1, 4, :] += 96
    p[2, 0, 0] += 96
    p[3, 0, 0] += 51
    assert np.all(p[:, 1:4, :] == p[0, 1:4, :])
    return p


def train_thresholds(train):
    center, mean = actions(train)
    target = reference(train)
    values = {name: fit(score, veto, abs(center - mean), target)
              for name, _, score, veto in features(train) if name != "guard"}
    values["guard"] = values["vote"]  # isolate the effect of the new proof-based guard
    return values


def evaluate(p, thresholds):
    center, mean = actions(p)
    target = reference(p)
    truth = np.where(target, mean, center)
    gap = abs(center - mean)
    assert np.all(gap[target] <= MAX_SMOOTH_GAP)
    rows = {}
    for name, bits, score, veto in features(p):
        decision = (score <= thresholds[name]) & ~veto
        output = np.where(decision, mean, center)
        flips = decision != target
        error = abs(output - truth)
        assert np.array_equal(error, gap * flips)
        if name == "vote":
            unguarded = error
        if name == "guard":
            assert np.all(error <= unguarded) and error.max() <= MAX_SMOOTH_GAP
        i = int(error.argmax())
        groups = error.reshape(len(SCENES), -1).mean(axis=1)
        rows[name] = {
            "cutoff": thresholds[name], "line_bits_per_column": bits,
            "flip_pct": float(100 * flips.mean()), "mae": float(error.mean()),
            "p99": float(np.percentile(error, 99, method="higher")),
            "max": int(error[i]), "scene_mae": dict(zip(SCENES, groups.tolist())),
            "witness": {
                "scene": SCENES[i // (len(p) // len(SCENES))], "patch": p[i].tolist(),
                "center": int(center[i]), "mean": int(mean[i]),
                "score": int(score[i]), "veto": bool(veto[i]),
                "teacher_smooth": bool(target[i]), "candidate_smooth": bool(decision[i]),
            },
        }
    baseline = {"always_center": float(abs(center - truth).mean()),
                "always_mean": float(abs(mean - truth).mean())}
    return {"patches": len(p), "ablation_mae": baseline, "candidates": rows}


def check_streaming(cutoff):
    """Verify guard's row-level schedule against direct patches, valid pixels only."""
    frame = np.random.default_rng(83).integers(480, 529, (51, 97), dtype=np.int64)
    window = np.lib.stride_tricks.sliding_window_view
    history = deque(maxlen=3)
    delayed = None
    outputs = []
    for row in frame:
        if len(history) == 3:
            oldest, middle, latest = history
            if delayed is not None:
                bottom = edge_flag(window(abs(row - latest), 5), "vote")
                box = np.stack([window(line, 5) for line in history], axis=1)
                mean = (box[:, :, 1:4].sum(axis=(1, 2)) + 4) // 9
                center = middle[2:-2]
                score = abs(box - mean[:, None, None]).sum(axis=(1, 2))
                keep = delayed | bottom | (abs(center - mean) > MAX_SMOOTH_GAP)
                outputs.append(np.where(keep | (score > cutoff), center, mean))
            delayed = edge_flag(window(abs(oldest - middle), 5), "vote")
        history.append(row)
    p = window(frame, (5, 5)).reshape(-1, 5, 5)
    center, mean = actions(p)
    _, _, score, veto = next(f for f in features(p) if f[0] == "guard")
    direct = np.where((score <= cutoff) & ~veto, mean, center)
    assert np.array_equal(np.ravel(outputs), direct)
    assert np.any((direct != center) & (mean != center)) and np.any(direct != mean)
    return len(direct)


def experiment():
    thresholds = train_thresholds(scenes(21, 1024))
    p = probes()
    c, m = actions(p)
    response = {"reference": np.where(reference(p), m, c).tolist()}
    assert response["reference"] == [517, 560, 560, 560]
    for name, _, score, veto in features(p):
        response[name] = np.where((score <= thresholds[name]) & ~veto, m, c).tolist()
    return {"train_patches": 1024 * len(SCENES), "T": T, "probes": response,
            "streaming_checked_pixels": check_streaming(thresholds["guard"]),
            "guard_bound": MAX_SMOOTH_GAP,
            "development": evaluate(scenes(53, 512), thresholds),
            "replication": evaluate(scenes(463, 1024), thresholds),
            "fresh": evaluate(scenes(907, 1024), thresholds)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Include scene scores and failure patches")
    args = parser.parse_args()
    result = experiment()
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print("Synthetic 10-bit patches. Reference probes:", result["probes"]["reference"])
        for split in ("development", "replication", "fresh"):
            report = result[split]
            print(split, report["patches"], "patches; ablation MAE", report["ablation_mae"])
            print("candidate  bits/W  cut  flip%    MAE  p99  max  outer_x  outer_y  probes")
            for name, r in report["candidates"].items():
                g = r["scene_mae"]
                print(f"{name:10} {r['line_bits_per_column']:5} {r['cutoff']:4} "
                      f"{r['flip_pct']:6.2f} {r['mae']:6.3f} {r['p99']:4.0f} {r['max']:4} "
                      f"{g['outer_x']:8.3f} {g['outer_y']:8.3f}  {result['probes'][name]}")
