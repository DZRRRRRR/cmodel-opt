"""Frozen end-to-end quality gate for MATF."""

import numpy as np

from benchmark.matf.pipeline import run, patches
from benchmark.matf.scenes import SCENES


LIMITS = {
    "all_vs_original_mae": 1.65,
    "scene_vs_original_mae": 3.25,
    "pixel_vs_original_p99": 11,
    "pixel_vs_original_max": 36,
    "clean_scene_mae_regression": 0.80,
    "static_region_mae_regression": 0.65,
    "motion_region_mae_regression": 1.25,
    "motion_ghost_regression": 1.00,
    "read_noise_rmse_vs_input_ratio": 0.55,
}


def predict(kernel, frames):
    return [run(kernel, f.current, f.reference) for f in frames]


def metrics(frames, predictions, original):
    buckets = {scene: [] for scene in SCENES}
    for f, (image, _, _), (gold, _, _) in zip(frames, predictions, original, strict=True):
        buckets[f.scene].append((f, image, gold))

    def mean(values):
        return float(np.mean(np.concatenate(values))) if values else None

    def summarize(rows):
        original_errors = []
        input_clean, ref_clean, cand_clean = {}, {}, {}
        ghosts = [[], [], []]
        rounds = [input_clean, ref_clean, cand_clean]
        for f, image, original_image in rows:
            original_errors.append(np.abs(image-original_image).ravel())
            masks = {
                "all": np.ones_like(f.moving), "static": ~f.moving, "motion": f.moving,
            }
            for source, groups, trails in zip((f.current, original_image, image), rounds, ghosts):
                error = source-f.clean
                for name, mask in masks.items():
                    if mask.any():
                        groups.setdefault(name, []).append(np.abs(error[mask]))
                        if name == "motion":
                            sign = np.sign(f.previous_clean[mask]-f.clean[mask])
                            trails.append(np.maximum(error[mask]*sign, 0))
                groups.setdefault("squared", []).append(error.ravel()**2)
        diff = np.concatenate(original_errors)
        data = {"vs_original_mae": float(diff.mean()), "vs_original_max": int(diff.max()),
                "vs_original_p99": int(np.quantile(diff, 0.99, method="higher"))}
        for name, groups, trails in zip(("input", "original", "candidate"), rounds, ghosts):
            data[name] = {f"{mask}_mae": mean(groups.get(mask)) for mask in ("all", "static", "motion")}
            data[name]["motion_ghost"] = mean(trails)
            data[name]["all_rmse"] = mean(groups["squared"])**0.5
        return data

    scenes = {name: summarize(rows) for name, rows in buckets.items()}
    scenes["overall"] = summarize([row for rows in buckets.values() for row in rows])
    return scenes


def failures(stats):
    errors = []

    def limit(name, observed, bound):
        if observed > bound + 1e-9:
            errors.append({"measure": name, "observed": round(observed, 5), "limit": bound})

    s = stats["overall"]
    limit("all_vs_original_mae", s["vs_original_mae"], LIMITS["all_vs_original_mae"])
    limit("pixel_vs_original_p99", s["vs_original_p99"], LIMITS["pixel_vs_original_p99"])
    limit("pixel_vs_original_max", s["vs_original_max"], LIMITS["pixel_vs_original_max"])
    for scene in SCENES:
        s = stats[scene]
        limit(f"{scene}.vs_original_mae", s["vs_original_mae"], LIMITS["scene_vs_original_mae"])
        for key, name in (("all_mae", "clean_scene_mae_regression"),
                          ("static_mae", "static_region_mae_regression"),
                          ("motion_mae", "motion_region_mae_regression"),
                          ("motion_ghost", "motion_ghost_regression")):
            if s["original"][key] is not None:
                difference = s["candidate"][key]-s["original"][key]
                limit(f"{scene}.{name}", difference, LIMITS[name])
    s = stats["read_noise"]
    ratio = s["candidate"]["all_rmse"] / s["input"]["all_rmse"]
    limit("read_noise.rmse_vs_input_ratio", ratio, LIMITS["read_noise_rmse_vs_input_ratio"])
    return errors


def diagnostics(frames, predictions, original):
    """A few reproducible full-chain errors, with actual local operands."""
    cases = []
    for f, actual, target in zip(frames, predictions, original, strict=True):
        error = np.abs(actual[0]-target[0])
        iy, ix = np.unravel_index(error.argmax(), error.shape)
        if error[iy, ix] == 0:
            continue
        levels = []
        for depth, (a, b) in enumerate(zip(actual[1], target[1])):
            ly, lx = iy >> depth, ix >> depth
            levels.append({
                "level": depth, "position": [int(ly), int(lx)],
                "candidate": [int(getattr(a, name)[ly, lx]) for name in
                              ("current", "reference", "confidence", "temporal_delta")],
                "original": [int(getattr(b, name)[ly, lx]) for name in
                             ("current", "reference", "confidence", "temporal_delta")],
            })
        cases.append((int(error[iy, ix]), f, actual, target, int(iy), int(ix), levels))
    examples = []
    shown = set()
    for error, f, actual, target, y, x, levels in sorted(cases, key=lambda item: -item[0]):
        if f.scene in shown:
            continue
        shown.add(f.scene)
        examples.append({
            "scene": f.scene, "sequence": f.sequence, "position_yx": [y, x], "abs_error": error,
            "current": int(f.current[y, x]), "previous": int(f.reference[y, x]),
            "clean": int(f.clean[y, x]), "moving": bool(f.moving[y, x]),
            "candidate_output": int(actual[0][y, x]), "original_output": int(target[0][y, x]),
            "fine_kernel_input": patches(f.current, f.reference, actual[2])[y*f.current.shape[1]+x, :19].tolist(),
            "level_fields": ["filtered_current", "filtered_reference", "reference_confidence", "temporal_delta"],
            "levels": levels,
        })
        if len(examples) == 3:
            break
    layer_mae = {}
    for depth in range(3):
        a = [p[1][depth] for p in predictions]
        b = [p[1][depth] for p in original]
        layer_mae[depth] = {
            name: float(np.mean(np.concatenate([np.abs(getattr(x, name)-getattr(y, name)).ravel()
                                                for x, y in zip(a, b)])))
            for name in ("current", "reference", "confidence", "temporal_delta")
        }
    return {"level_mae": layer_mae, "counterexamples": examples}


PROBE_LIMITS = {"current": 12, "reference": 12, "confidence": 20}
PROBE_CASES = ("black", "white", "gray", "edge", "impulse", "checker",
               "step_away", "impulse_revealed", "mild_luma_change", "large_luma_change", "cut")


def fixed_probes(kernel):
    from ispopt.source_task import probes
    from benchmark.matf.pipeline import LEVEL_NOISE, MAX_PACKED

    patterns = probes((3, 3), 1023).reshape(6, 9)
    cases = np.zeros((len(PROBE_CASES), 25), dtype=np.int32)
    cases[:6, :9] = patterns
    cases[:6, 9:18] = patterns
    cases[6:, :9] = patterns[[3, 2, 2, 2, 3]]
    cases[6:, 9:18] = patterns[[2, 4, 2, 2, 2]]
    cases[8, 9:18] += 14
    cases[9, 9:18] += 66
    cases[10, 18] = 1
    result = {}
    for t in LEVEL_NOISE:
        packed = kernel(cases, t)
        if np.any((packed < 0) | (packed > MAX_PACKED)):
            raise ValueError("fixed probe returned an invalid packed result")
        result[str(t)] = np.stack((packed & 1023, (packed >> 10) & 1023, packed >> 20), axis=1)
    return result


def probe_differences(actual, expected):
    rows = []
    for t, baseline in expected.items():
        error = np.abs(actual[t]-baseline)
        for index, case in enumerate(PROBE_CASES):
            for column, (name, limit) in enumerate(PROBE_LIMITS.items()):
                if error[index, column] > limit:
                    rows.append({
                        "measure": f"probe.t={t}.{case}.{name}", "limit": limit,
                        "observed": int(error[index, column]),
                        "original": int(baseline[index, column]), "candidate": int(actual[t][index, column]),
                    })
    return rows
