"""Reference checks and development diagnostics. This module never loads holdout."""

import argparse
from pathlib import Path

import numpy as np

from benchmark.matf.evaluate import failures, fixed_probes, metrics, predict
from benchmark.matf.pipeline import BODY, expand, make_kernel, pyramid, resource, run
from benchmark.matf.scenes import SCENES, samples


def verify():
    kernel, header = make_kernel(BODY.read_text())
    frames = samples("dev")
    with kernel:
        constant = np.full((7, 11), 512, dtype=np.int64)
        result, levels, cut = run(kernel, constant, constant)
        assert not cut and np.array_equal(result, constant)
        assert [level.current.shape for level in levels] == [(7, 11), (4, 6), (2, 3)]
        assert all(np.all(level.confidence == 128) and np.all(level.temporal_delta == 0) for level in levels)
        edge = np.where(np.indices((9, 13))[1] < 6, 0, 1023)
        assert np.array_equal(run(kernel, edge, edge)[0], edge)
        assert np.array_equal(run(kernel, np.zeros((1, 1), dtype=int), np.zeros((1, 1), dtype=int))[0], [[0]])
        assert np.array_equal(expand(np.array([[-2, 1], [1, 0]]), (3, 3)),
                              [[-2, -1, 1], [-1, 0, 1], [1, 1, 0]])
        a = np.arange(9*13).reshape(9, 13).astype(np.int64)
        fine, middle, coarse = pyramid(a)
        weights = np.array([1, 4, 6, 4, 1])
        padded = np.pad(fine, 2, mode="edge")
        assert middle[0, 0] == (np.sum(padded[:5, :5] * np.outer(weights, weights))+128)//256
        assert coarse.shape == (3, 4) and middle.shape == (5, 7)
        expected = predict(kernel, frames)
        stats = metrics(frames, expected, expected)
        assert not failures(stats), failures(stats)
        assert stats["read_noise"]["original"]["all_mae"] < stats["read_noise"]["input"]["all_mae"] * 0.5
        confidence = {
            scene: {str(depth): {"static": [], "motion": []} for depth in range(3)}
            for scene in SCENES
        }
        for f, (_, layers, cut) in zip(frames, expected, strict=True):
            for depth, layer in enumerate(layers):
                mask = f.moving[::2**depth, ::2**depth]
                assert mask.shape == layer.confidence.shape
                if cut:
                    assert not layer.confidence.any() and not layer.temporal_delta.any()
                if f.scene == "flash":
                    assert cut
                if f.scene == "scene_cut" and mask.mean() > 0.65:
                    assert cut
                for region, use in (("static", ~mask), ("motion", mask)):
                    if use.any():
                        confidence[f.scene][str(depth)][region].extend(layer.confidence[use].tolist())
        for depth in range(3):
            for scene in ("translation", "local_motion", "reveal"):
                regions = confidence[scene][str(depth)]
                assert regions["motion"] and np.mean(regions["motion"]) < np.mean(regions["static"])
        stage_stats = {}
        for depth in range(3):
            differences = []
            for f, (image, _, cut) in zip(frames, expected, strict=True):
                if not cut:
                    ablated, _, _ = run(kernel, f.current, f.reference, disable=(depth,))
                    differences.append(np.abs(ablated-image).ravel())
            values = np.concatenate(differences)
            assert np.count_nonzero(values) > 0
            stage_stats[str(depth)] = {
                "changed_pixels": int(np.count_nonzero(values)), "mean_delta_codes": float(values.mean()),
                "max_delta_codes": int(values.max()),
            }
        probes = {t: rows.tolist() for t, rows in fixed_probes(kernel).items()}
    confidence_summary = {
        scene: {depth: {region: float(np.mean(values)) if values else None for region, values in regions.items()}
                for depth, regions in by_depth.items()}
        for scene, by_depth in confidence.items()
    }
    workload = dict.fromkeys(("downsample_horizontal_5tap_outputs", "downsample_vertical_5tap_outputs",
                              "paired_3x3_windows", "cut_check_coarse_pixels",
                              "bilinear_expand_outputs", "reconstruction_outputs", "saturated_pixels"), 0)
    for f in frames:
        shapes = [image.shape for image in pyramid(f.current)]
        for (h, w), (next_h, next_w) in zip(shapes, shapes[1:]):
            workload["downsample_horizontal_5tap_outputs"] += 2*h*w
            workload["downsample_vertical_5tap_outputs"] += 2*next_h*next_w
            workload["bilinear_expand_outputs"] += 3*h*w
        pixels = sum(h*w for h, w in shapes)
        workload["paired_3x3_windows"] += pixels
        workload["reconstruction_outputs"] += pixels
        workload["cut_check_coarse_pixels"] += shapes[2][0]*shapes[2][1]
        workload["saturated_pixels"] += f.current.size
    return {
        "reference_dev_metrics": stats, "level_ablation": stage_stats,
        "confidence_by_scene_and_level": confidence_summary,
        "fixed_probe_outputs": probes, "resource": resource(header),
        "fixed_chain_dev_workload": workload, "fixed_chain_operations": [
            "two 5-tap separable downsampling passes per frame",
            "replicate edges, gather paired 3x3 windows, detect shot changes from coarsest images",
            "three packed kernel batches, bilinear expand of filtered frames and temporal correction",
            "detail subtraction, inherited confidence gate, rounding and 10-bit saturation",
        ],
    }


def main():
    from benchmark.matf.cli import json_text

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = json_text(verify())
    if args.output:
        args.output.write_text(output)
    else:
        print(output, end="")


if __name__ == "__main__":
    main()
