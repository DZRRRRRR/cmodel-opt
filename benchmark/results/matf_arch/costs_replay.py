"""Recompute frozen costs from the archive without reading any quality dataset."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

ARCHIVE = Path(__file__).resolve().parent
ROOT = ARCHIVE.parents[2]
sys.path.insert(0, str(ROOT))

from benchmark.matf_arch.graph import Executable, validate  # noqa: E402
from benchmark.matf_arch.resource import score  # noqa: E402
from benchmark.resource import compiler  # noqa: E402

LAYOUTS = ("declared", "frame", "auto")
SEED = 27109


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def examples():
    rng = np.random.default_rng(SEED)
    for h, w in ((13, 17), (14, 18)):
        y, x = np.indices((h, w), dtype=np.int32)
        edge = np.where(x < w // 2, 0, 1023)
        checker = ((x + y) % 2) * 1023
        noise = rng.integers(0, 1024, size=(h, w), dtype=np.int32)
        yield edge, edge.copy()
        yield checker, 1023 - checker
        yield noise, np.clip(noise + rng.integers(-34, 35, size=(h, w)), 0, 1023)
        yield np.zeros((h, w), dtype=np.int32), np.full((h, w), 1023, dtype=np.int32)


def execute(graph, plan, cases, observe=()):
    variant = validate(graph)
    for node in variant["nodes"]:
        if node["id"] in plan["active_layout"]:
            node["storage"] = plan["active_layout"][node["id"]]
    images = []
    observed = {}
    with Executable(variant) as executable:
        for current, reference in cases:
            image, fields = executable(current, reference, observe=observe)
            images.append(image)
            for key, values in fields.items():
                low, high = int(np.min(values)), int(np.max(values))
                before = observed.get(key, [low, high])
                observed[key] = [min(low, before[0]), max(high, before[1])]
    return images, observed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cost-only",
        action="store_true",
        help="omit synthetic execution and range checks",
    )
    args = parser.parse_args()
    frozen_raw = (ARCHIVE / "frozen.json").read_bytes()
    frozen = json.loads(frozen_raw)
    if compiler() != frozen["compiler"]:
        raise ValueError("current Clang version differs from frozen resource harness")
    for path, sha in frozen["source_sha256"].items():
        if digest((ROOT / path).read_bytes()) != sha:
            raise ValueError(f"frozen dependency changed: {path}")

    cases = tuple(examples()) if not args.cost_only else ()
    records = {}
    for group in ("original", *frozen["groups"]):
        if group == "original":
            path = ARCHIVE / "original.json"
            sha = frozen["source_sha256"]["benchmark/matf_arch/original.json"]
            locked = frozen["reference_resource"]["total"]
        else:
            path = ARCHIVE / "locked" / f"{group}.json"
            state = json.loads((ARCHIVE / "ledgers" / f"{group}.json").read_bytes())
            sha = state["locked"]["sha256"]
            locked = state["locked"]["cost"]["total"]
        raw = path.read_bytes()
        if digest(raw) != sha:
            raise ValueError(f"{group} graph differs from the freeze or lock")
        graph = validate(json.loads(raw))
        plans = {}
        expected = None
        running_range = {}
        for layout in LAYOUTS:
            try:
                report = score(graph, **frozen["resource_size"], layout=layout)
            except ValueError as exc:
                plans[layout] = {"status": "unmeasurable", "reason": str(exc)}
                continue
            plans[layout] = {"status": "measured", **report}
            if layout == "declared" and report["total"] != locked:
                raise ValueError(
                    f"{group} declared replay no longer matches locked score"
                )
            if cases:
                observe = tuple(report["active_layout"]) if layout == "declared" else ()
                images, values = execute(graph, report, cases, observe)
                if layout == "declared":
                    expected, running_range = images, values
                if expected is None or not all(
                    np.array_equal(a, b) for a, b in zip(expected, images, strict=True)
                ):
                    raise ValueError(f"{group}/{layout} changed synthetic outputs")
        if plans["declared"]["status"] != "measured":
            raise ValueError(f"{group} declared layout is no longer measurable")
        records[group] = {
            "archive_source": str(path.relative_to(ARCHIVE)),
            "sha256": sha,
            "locked_total": locked,
            "layout_counts": dict(Counter(plans["declared"]["active_layout"].values())),
            "layouts": plans,
            "synthetic_observed_node_ranges": running_range,
        }

    groups = {
        method: tuple(name for name in frozen["groups"] if name.startswith(method))
        for method in ("direct", "system")
    }
    means = {}
    for layout in LAYOUTS:
        means[layout] = {}
        base = records["original"]["layouts"][layout]
        for scale, b in base["memory_sensitivity"].items():
            savings = {}
            for group in frozen["groups"]:
                parts = records[group]["layouts"][layout]
                if parts["status"] == "measured":
                    savings[group] = 100 * (b - parts["memory_sensitivity"][scale]) / b
            average = {
                method: (
                    sum(savings[n] for n in names) / len(names)
                    if all(n in savings for n in names)
                    else None
                )
                for method, names in groups.items()
            }
            delta = (
                average["system"] - average["direct"]
                if None not in average.values()
                else None
            )
            means[layout][scale] = {
                "savings_percent": savings,
                "mean_by_method_percent": average,
                "system_minus_direct_percentage_points": delta,
            }
    payload = {
        "locked_not_reselected": True,
        "frozen_sha256": digest(frozen_raw),
        "synthetic_patch_pairs_per_measured_configuration": len(cases),
        "synthetic_seed": SEED if cases else None,
        "metrics": records,
        "savings": means,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
