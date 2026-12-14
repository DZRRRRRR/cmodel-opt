"""Independent public-fixture reproduction. This command never loads holdout."""

import argparse
from hashlib import sha256
import importlib
import json
from pathlib import Path

import numpy as np

from benchmark.matf import evaluate, pipeline, scenes

BENCHMARK = Path(__file__).resolve().parents[2]
PREVIOUS_FREEZE = BENCHMARK / "matf" / "frozen.json"
PREVIOUS_VERIFICATION = BENCHMARK / "results" / "matf" / "verification.json"


def fixtures():
    rng = np.random.default_rng(120918)
    for h, w in ((1, 1), (1, 9), (8, 1), (3, 5), (8, 12), (9, 13), (33, 29)):
        current = rng.integers(70, 940, (h, w), dtype=np.int64)
        yield f"shape.{h}.{w}.local", current, (current + rng.integers(-30, 31, (h, w))).clip(0, 1023)
        yield f"shape.{h}.{w}.contrast", current, 1023 - current
    base = np.full((29, 37), 400, dtype=np.int64)
    ref = base.copy()
    ref[8:14, 11:16] += 300
    yield "temporal.equal", base, base
    yield "temporal.low", base, base + 4
    yield "temporal.local_motion", base, ref
    yield "temporal.flash", base, base + 250
    y, x = np.indices(base.shape)
    steps = 400 + 8*np.sin(0.21*x) + 5*np.sin(0.31*y) + 3*((x+y) % 2)
    yield "multiscale", base, np.rint(steps).astype(np.int64)


def reference_output(adapter, include_splits=True):
    report = {"cases": [], "old_quality_limits": evaluate.LIMITS, "old_internal_probe_limits": evaluate.PROBE_LIMITS}
    old = json.loads(PREVIOUS_FREEZE.read_text())
    configs = {"train_dev_seeds": scenes.SEEDS, "split_sequence_counts_per_scene": scenes.COUNTS,
               "quality_limits": evaluate.LIMITS, "probe_limits": evaluate.PROBE_LIMITS}
    for key, expected in configs.items():
        if old[key] != expected:
            raise ValueError(f"previous public {key} does not match archived freeze")
    cases = list(fixtures())
    if include_splits:
        for split in ("train", "dev"):
            cases.extend(
                (f"{split}.{f.scene}.{f.sequence}.{index}", f.current, f.reference)
                for index, f in enumerate(scenes.samples(split))
            )
    original, _ = pipeline.make_kernel(pipeline.BODY.read_text())
    checksum = sha256()
    with original as kernel:
        archived_probes = json.loads(PREVIOUS_VERIFICATION.read_text())["fixed_probe_outputs"]
        actual_probes = {t: out.tolist() for t, out in evaluate.fixed_probes(kernel).items()}
        if archived_probes != actual_probes:
            raise ValueError("previous fixed probe outputs do not match public archive")
        if include_splits:
            dev = scenes.samples("dev")
            predictions = evaluate.predict(kernel, dev)
            if evaluate.metrics(dev, predictions, predictions) != old["reference_dev_metrics"]:
                raise ValueError("previous reference development statistics do not match frozen record")
        for name, current, previous in cases:
            expected, _, expected_cut = pipeline.run(kernel, current, previous)
            result = adapter(current, previous)
            actual = np.asarray(result[0] if isinstance(result, tuple) else result)
            if actual.shape != expected.shape or actual.dtype.kind not in "iu":
                raise ValueError(f"{name}: expected same-shape integer raster")
            if not np.array_equal(actual, expected):
                first = tuple(int(k) for k in np.argwhere(actual != expected)[0])
                raise ValueError(f"{name}: first mismatch at {first}: {actual[first]} != {expected[first]}")
            if isinstance(result, tuple) and len(result) >= 3 and isinstance(result[2], (bool, np.bool_)):
                if result[2] != expected_cut:
                    raise ValueError(f"{name}: cut mismatch {result[2]} != {expected_cut}")
            raw = expected.astype("<i8", copy=False).tobytes(order="C")
            checksum.update(name.encode("utf-8"))
            checksum.update(raw)
            report["cases"].append({"name": name, "shape": list(current.shape), "cut": expected_cut,
                                    "sha256": sha256(raw).hexdigest()})
    report["count"] = len(report["cases"])
    report["named_rasters_sha256"] = checksum.hexdigest()
    return report


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("adapter", help="importable module:function accepting current and previous integer rasters")
    parser.add_argument("--fixture-only", action="store_true")
    args = parser.parse_args()
    module, name = args.adapter.rsplit(":", 1)
    adapter = getattr(importlib.import_module(module), name)
    print(json.dumps(reference_output(adapter, include_splits=not args.fixture_only), indent=2))


if __name__ == "__main__":
    main()
