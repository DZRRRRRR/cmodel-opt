"""External quality gates and reference/motion/multiscale interventions."""

import numpy as np

from benchmark.matf.evaluate import failures, metrics
from benchmark.matf.pipeline import BODY, make_kernel, run


PROBE_LIMITS = {
    "output_max_delta": 12,
    "static_reference_min_response": 0.50,
    "moving_patch_min_low_response": 0.50,
    "moving_patch_max_retention": 0.80,
    "flash_max_response": 2.00,
    "coarse_intervention_min_changed_pixels": 8,
}


def pairs():
    y, x = np.indices((29, 35))
    plane = np.full_like(x, 420)
    ramp = 180 + 6 * x + 4 * y
    edge = 170 + (x > 17) * 460
    texture = (430 + 40 * np.sin(0.8 * x + 0.9 * y)).astype(np.int64)
    area = (x >= 12) & (x <= 22) & (y >= 9) & (y <= 19)
    area_core = (x >= 15) & (x <= 19) & (y >= 12) & (y <= 16)
    fixtures = {
        "flat_same": (plane, plane),
        "flat_mild_reference": (plane, plane + 6),
        "motion_low": (plane, plane + 6 * area),
        "motion_high": (plane, plane + 220 * area),
        "flash": (plane, plane + 220),
        "edge_static": (edge, edge),
        "edge_shifted": (edge, 170 + (x > 15) * 460),
        "ramp_opposite": (ramp, ramp[:, ::-1]),
        "texture_static": (texture, texture),
        "texture_mild_reference": (texture, texture + 5),
        "border_and_impulse": (
            np.where(x < 2, 1023, np.where((x == 31) & (y == 25), 800, 60)),
            np.where(x < 2, 1023, np.where((x == 30) & (y == 25), 800, 60)),
        ),
    }
    return fixtures, area_core


def old_results(frames):
    kernel, _ = make_kernel(BODY.read_text())
    fixtures, _ = pairs()
    with kernel:
        result = [run(kernel, f.current, f.reference) for f in frames]
        probes = {name: run(kernel, *pair)[0] for name, pair in fixtures.items()}
    return result, probes


def coherent_coarse_nodes(executable):
    nodes = executable.nodes
    stack = [executable.graph["output"]]
    seen = set()
    while stack:
        name = stack.pop()
        if name not in nodes or name in seen or nodes[name]["kind"] != "map":
            continue
        seen.add(name)
        stack.extend(
            port["source"] for port in nodes[name]["inputs"] if "source" in port
        )
    return tuple(name for name in nodes if name in seen and nodes[name]["level"] > 0)


def fixed_probes(executable, gold):
    fixtures, region = pairs()
    outputs = {}
    deltas = {}
    records = []
    for name, pair in fixtures.items():
        image, _ = executable(*pair)
        outputs[name] = image
        error = np.abs(image - gold[name])
        deltas[name] = {"mae": float(error.mean()), "max": int(error.max())}
        iy, ix = np.unravel_index(error.argmax(), error.shape)
        records.append(
            {
                "probe": name,
                "position_yx": [int(iy), int(ix)],
                "abs_error": int(error[iy, ix]),
                "candidate": int(image[iy, ix]),
                "original": int(gold[name][iy, ix]),
            }
        )

    base = outputs["flat_same"]
    low_frame = np.abs(outputs["flat_mild_reference"] - base).mean()
    low_patch = np.abs(outputs["motion_low"] - base)[region].mean()
    high_patch = np.abs(outputs["motion_high"] - base)[region].mean()
    flash = np.abs(outputs["flash"] - base).mean()
    coarse = coherent_coarse_nodes(executable)
    coarse_pixels = 0
    active_intervention = None
    for anchor, stimulus in (
        ("flat_same", "flat_mild_reference"),
        ("flat_same", "motion_high"),
        ("texture_static", "texture_mild_reference"),
        ("edge_static", "edge_shifted"),
    ):
        _, coarse_baseline = executable(*fixtures[anchor], observe=coarse)
        actual = outputs[stimulus]
        for name in reversed(coarse):
            with_null, _ = executable(
                *fixtures[stimulus], replace={name: coarse_baseline[name]}
            )
            changed = int(np.count_nonzero(actual != with_null))
            if changed > coarse_pixels:
                coarse_pixels = changed
                active_intervention = {
                    "node": name,
                    "anchor": anchor,
                    "stimulus": stimulus,
                }
            if coarse_pixels >= PROBE_LIMITS["coarse_intervention_min_changed_pixels"]:
                break
        if coarse_pixels >= PROBE_LIMITS["coarse_intervention_min_changed_pixels"]:
            break
    ratios = {
        "static_reference_min_response": float(low_frame),
        "moving_patch_min_low_response": float(low_patch),
        "moving_patch_max_retention": float(high_patch / max(0.25, low_patch)),
        "flash_max_response": float(flash),
        "coarse_intervention_min_changed_pixels": coarse_pixels,
    }
    rejected = []
    for name, result in deltas.items():
        if result["max"] > PROBE_LIMITS["output_max_delta"]:
            rejected.append(
                {
                    "measure": f"probe.{name}.output_max_delta",
                    "observed": result["max"],
                    "limit": PROBE_LIMITS["output_max_delta"],
                }
            )
    for key, value in ratios.items():
        bound = PROBE_LIMITS[key]
        bad = value < bound if "_min_" in key else value > bound
        if bad:
            rejected.append(
                {"measure": f"probe.{key}", "observed": value, "limit": bound}
            )
    detail = {
        "image_probe_summary": deltas,
        "interventions": ratios,
        "coarse_pixel_ancestry": coarse,
        "active_intervention_node": active_intervention,
        "motion_low_mae": float(low_patch),
        "motion_high_mae": float(high_patch),
        "max_error_positions": sorted(records, key=lambda r: -r["abs_error"])[:3],
    }
    return rejected, detail


def compare(frames, images, gold):
    results = [(image, None, None) for image in images]
    s = metrics(frames, results, gold)
    return s, failures(s)


def feedback(frames, images, gold):
    rows = []
    for index, (frame, image, (reference, _, _)) in enumerate(
        zip(frames, images, gold, strict=True)
    ):
        e = np.abs(image - reference)
        y, x = np.unravel_index(e.argmax(), e.shape)
        rows.append(
            {
                "scene": frame.scene,
                "sequence": frame.sequence,
                "pair_index": index,
                "position_yx": [int(y), int(x)],
                "error": int(e[y, x]),
                "candidate": int(image[y, x]),
                "original": int(reference[y, x]),
                "clean": int(frame.clean[y, x]),
                "moving": bool(frame.moving[y, x]),
                "current": int(frame.current[y, x]),
                "reference": int(frame.reference[y, x]),
            }
        )
    return sorted(rows, key=lambda r: -r["error"])[:3]
