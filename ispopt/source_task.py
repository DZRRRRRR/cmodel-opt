"""Frozen input/output contract for scalar, stateless, integer CModels."""

from pathlib import Path

import numpy as np

from .evaluation import SPLITS, load_split, measure, synthetic
from .intcode import inspect_reference
from .kernel import Kernel
from .lab import digest, write


def cost(state, source, entry, analysis):
    bits = analysis["row_span"] * state["bits"] if analysis else None
    if bits is None and not state["area_tool"]:
        return {"total": None, "unit": "unknown", "breakdown": {}}
    return measure(
        state["area_tool"],
        source,
        entry,
        state["threshold"],
        bits,
        state.get("base_area", {}).get("unit") if state["area_tool"] else None,
    )


def original(folder, state):
    return Kernel(
        (folder / "reference.h").read_text(), "reference(p,arg)", pixels=state["pixels"]
    )


def candidate(state, code):
    return Kernel(code, "candidate(p,arg)", pixels=state["pixels"], checked=True)


def probes(shape, peak):
    zero = np.zeros(shape, dtype=np.int64)
    mid = zero + peak // 2
    step = mid.copy()
    step[:, shape[1] // 2 :] = peak
    impulse = mid.copy()
    impulse[shape[0] // 2, shape[1] // 2] = peak
    return np.stack(
        [zero, zero + peak, mid, step, impulse, np.indices(shape).sum(0) % 2 * peak]
    )


def intervene(baseline, p, gold, t, peak):
    """Change one row at a time. The model gets measurements, not assumed intent."""
    picks = np.linspace(0, len(p) - 1, min(64, len(p)), dtype=int)
    rows = np.linspace(0, p.shape[1] - 1, min(16, p.shape[1]), dtype=int)
    trials = np.repeat(p[picks][None], len(rows), axis=0)
    for j, r in enumerate(rows):
        trials[j, :, r, :] = peak - trials[j, :, r, :]
    values = baseline(trials.reshape(-1, *p.shape[1:]), t).reshape(len(rows), -1)
    delta = abs(values - gold[picks])
    return {
        "method": "仅将指定行的 x 改成峰值减 x，保留其余输入，观察输出变化。零变化不能证明无依赖。",
        "sample_count": len(picks),
        "row_changes": [
            {
                "row": int(r),
                "changed": int(np.count_nonzero(e)),
                "max_delta": int(e.max()),
            }
            for r, e in zip(rows, delta)
        ],
    }


def prepare(folder, reference, dataset, bits, threshold, limits, area_tool):
    if not 1 <= bits <= 16 or not 0 <= threshold <= 65535:
        raise ValueError("bits 要求 1..16，threshold 要求 0..65535")
    if not dataset and (reference or bits != 10 or not 1 <= threshold <= 127):
        raise ValueError("自定义源码、位深或扩展 IQ 范围需要配套 NPZ")
    source = Path(reference or Path(__file__).with_name("reference.h")).read_text()
    if dataset:
        with np.load(dataset, allow_pickle=False) as f:
            data = {k: f[k] for k in f.files}
    else:
        data = synthetic(threshold, holdout_seed=20261215)
    if data["train"].ndim != 3:
        raise ValueError("需要 [N,H,W] 整数窗口")
    shape = data["train"].shape[1:]
    size = shape[0] * shape[1]
    if not 1 <= size <= 4096 or not dataset and size != 25:
        raise ValueError("每窗口需有 1..4096 个像素")
    if not reference and shape != (5, 5):
        raise ValueError("内置原版要求 5×5，其他尺寸请指定 --reference")
    peak = 2**bits - 1
    state = {
        "version": "source-1",
        "shape": list(shape),
        "pixels": size,
        "bits": bits,
        "threshold": threshold,
        "limits": limits,
        "area_tool": area_tool,
        "data": "external" if dataset else "synthetic",
        "round": 0,
        "rounds": [],
        "history": [],
        "tests": [],
        "hashes": {},
    }
    write(folder / "reference.h", source)
    with original(folder, state) as baseline:
        for split in SPLITS:
            p, g, names = [data[split + suffix] for suffix in ("", "_gold", "_scene")]
            if (
                p.ndim != 3
                or not len(p)
                or p.shape != (len(p), *shape)
                or g.shape != (len(p),)
                or names.shape != (len(p),)
            ):
                raise ValueError(f"{split} 需要 [N,H,W]、[N]、[N] 同一窗口定义")
            if names.dtype.kind != "U" or np.any(names == ""):
                raise ValueError(f"{split} 场景标签必须是非空 Unicode 字符串")
            if any(
                a.dtype.kind not in "iu" or a.min() < 0 or a.max() > peak
                for a in (p, g)
            ):
                raise ValueError(f"{split} 数据超出 {bits} 位无符号范围")
            p, g = p.astype(np.int64), g.astype(np.int64)
            for _ in range(2):
                values = baseline(p, threshold)
                if np.any(values != g):
                    i = int(np.flatnonzero(values != g)[0])
                    raise ValueError(f"{split} 样本 {i} 原版未复现，停止实验")
            np.savez_compressed(folder / f"{split}.npz", p=p, g=g, scene=names)
            if split == "train":
                state["intervention"] = intervene(baseline, p, g, threshold, peak)
        patches = probes(shape, peak)
        outputs = baseline(patches, threshold)
        if np.any((outputs < 0) | (outputs > peak)):
            raise ValueError("原版对定向输入输出越界，请核对任务输入域与位深")
        for p, g in zip(patches, outputs):
            state["tests"].append({"patch": p.tolist(), "actual": int(g)})
    state["analysis"] = inspect_reference(source, *shape)
    state["base_area"] = cost(state, source, "reference", state["analysis"])
    for file in ("reference.h", "train.npz", "dev.npz", "holdout.npz"):
        state["hashes"][file] = digest(folder / file)
    return state


def diagnostics(data, y):
    p, g, names = data
    e = np.abs(y - g)
    i = int(e.argmax())
    return {
        "n": len(g),
        "mae": float(e.mean()),
        "max": int(e[i]),
        "p99": int(np.percentile(e, 99, method="higher")),
        "changed": int(np.count_nonzero(e)),
        "bias": float(np.mean(y - g)),
        "scenes": {str(k): float(e[names == k].mean()) for k in np.unique(names)},
        "witness": {
            "patch": p[i].tolist(),
            "scene": str(names[i]),
            "index": i,
            "gold": int(g[i]),
            "actual": int(y[i]),
        },
    }


def evaluate_batch(k, state, data):
    y = k(data[0], state["threshold"])
    if np.any((y < 0) | (y >= 2 ** state["bits"])):
        i = int(np.flatnonzero((y < 0) | (y >= 2 ** state["bits"]))[0])
        raise ValueError(f"输出超出有效位深，样本 {i} 返回 {y[i]}")
    return diagnostics(data, y)


def probe_batch(tests):
    return (
        np.array([r["patch"] for r in tests], dtype=np.int64),
        np.array([r["actual"] for r in tests]),
        np.array(["probe"] * len(tests)),
    )


def search_data(folder, state):
    return {
        "train": load_split(folder, "train"),
        "dev": load_split(folder, "dev"),
        "probe": probe_batch(state["tests"]),
    }
