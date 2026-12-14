"""Experiment inputs, frozen reference, calibration, resource and quality gates."""

import json
import math
import shlex
import subprocess

import numpy as np

from examples.structure_search import SCENES, actions, fit, probes, scenes
from .kernel import EXACT, RUN, Kernel, freeze, generate

SPLITS = ("train", "dev", "holdout")


def exchange(command, request, timeout=120):
    """Trusted user-configured process. Never interpolate proposal fields into argv."""
    argv = shlex.split(command)
    if not argv:
        raise ValueError("外部工具命令为空")
    proc = subprocess.run(
        argv,
        input=json.dumps(request, ensure_ascii=False),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode:
        raise ValueError(f"外部工具退出码 {proc.returncode} {proc.stderr[:500]}")
    data = json.loads(proc.stdout)
    if not isinstance(data, dict):
        raise ValueError("外部工具应返回 JSON 对象")
    return data


def resources(tool, header, spec, t, unit=None):
    return measure(
        tool,
        header,
        "candidate" if spec else "reference",
        t,
        spec.line_bits if spec else 40,
        unit,
    )


def measure(tool, header, entry, t, bits, unit=None):
    result = {
        "total": bits,
        "unit": "line_bits_per_column",
        "breakdown": {"line_bits_per_column": bits},
    }
    if tool:
        result = exchange(
            tool,
            {
                "header": header,
                "threshold": t,
                "logical_line_bits_per_column": bits,
                "entry": entry,
            },
        )
        parts = result.get("breakdown")
        if not isinstance(parts, dict) or not parts:
            raise ValueError("面积工具缺少 breakdown 分项")
        for num in [result.get("total"), *parts.values()]:
            if type(num) not in (float, int) or not math.isfinite(num) or num < 0:
                raise ValueError("面积工具返回无效数字")
        if (
            not isinstance(result.get("unit"), str)
            or not result["unit"].strip()
            or result["total"] <= 0
        ):
            raise ValueError("面积工具缺少有效的总量或单位")
        if unit and result["unit"] != unit:
            raise ValueError("面积单位与原版不一致")
    return result


def synthetic(t, holdout_seed=20261214):
    data = {}
    for name, seed, n in zip(SPLITS, (21, 53, holdout_seed), (1024, 512, 1024)):
        p = scenes(seed, n)
        a, b = actions(p)
        gate = 25 * (p * p).sum(axis=(1, 2)) - p.sum(axis=(1, 2)) ** 2 <= 625 * t * t
        data[name] = p
        data[name + "_gold"] = np.where(gate, b, a)
        data[name + "_scene"] = np.repeat(SCENES, n)
    return data


def validate(p, gold, labels, name):
    if p.ndim != 3 or p.shape[1:] != (5, 5) or not len(p) or gold.shape != (len(p),):
        raise ValueError(f"{name} 需要非空 [N,5,5] 输入与 [N] 输出")
    for arr in (p, gold):
        if arr.dtype.kind not in "iu" or arr.min() < 0 or arr.max() > 1023:
            raise ValueError(f"{name} 要求 10 位无符号范围的整数")
    if labels.shape != (len(p),) or labels.dtype.kind != "U" or np.any(labels == ""):
        raise ValueError(f"{name}_scene 需要 [N] Unicode 场景名")


def prepare(folder, dataset, reference, t):
    if dataset:
        with np.load(dataset, allow_pickle=False) as archive:
            data = {key: archive[key] for key in archive.files}
    else:
        data = synthetic(t)
    # Always use a signed wide type before subtraction, even for uint16 archives.
    with Kernel(reference, "reference(p,arg)") as original:
        for name in SPLITS:
            p, g, labels = (data[name + s] for s in ("", "_gold", "_scene"))
            validate(p, g, labels, name)
            p, g = p.astype(np.int64), g.astype(np.int64)
            for replay in (1, 2):
                if not np.array_equal(original(p, t), g):
                    raise ValueError(
                        f"{name} 第 {replay} 次原版未复现给定输出，停止搜索"
                    )
            a, b = actions(p)
            if not np.all((g == a) | (g == b)):
                raise ValueError("本任务只支持中心像素或内窗均值二选一的输出")
            np.savez_compressed(folder / f"{name}.npz", p=p, g=g, scene=labels)
        p = probes()
        g = original(p, t)
        a, b = actions(p)
        if not np.all((g == a) | (g == b)):
            raise ValueError("原版在探针上不满足二选一接口")
        np.savez(
            folder / "probe.npz",
            p=p,
            g=g,
            scene=np.array(["flat_center", "outer_row", "corner", "weak_corner"]),
        )
    lower = int(g.max() - g.min())
    return {
        "reference_outputs": g.tolist(),
        "patches": p.tolist(),
        "same_middle_three_rows": True,
        "binary_choice_bound": lower,
        "explanation": "相同中间三行且无外部状态时，两动作选择的最坏误差下界。只约束该信息范围。",
    }


def load_split(folder, name):
    with np.load(folder / f"{name}.npz", allow_pickle=False) as z:
        return z["p"], z["g"], z["scene"]


def metrics(data, output):
    p, g, labels = data
    err = abs(output - g)
    i = int(err.argmax())
    a, b = actions(p)
    return {
        "n": len(p),
        "mae": float(err.mean()),
        "max": int(err[i]),
        "p99": int(np.percentile(err, 99, method="higher")),
        "changed": int(np.count_nonzero(err)),
        "scenes": {str(k): float(err[labels == k].mean()) for k in np.unique(labels)},
        "witness": {
            "patch": p[i].tolist(),
            "scene": str(labels[i]),
            "index": i,
            "gold": int(g[i]),
            "actual": int(output[i]),
            "center": int(a[i]),
            "mean": int(b[i]),
        },
    }


def violations(m, limits, exact=False):
    bad = []
    if m["max"] > (0 if exact else limits["max_error"]):
        bad.append("最大误差超限")
    if m["mae"] > limits["max_mae"]:
        bad.append("平均误差超限")
    return bad


def ablation(folder):
    data = load_split(folder, "dev")
    a, b = actions(data[0])
    return {
        "always_center": metrics(data, a)["mae"],
        "always_mean": metrics(data, b)["mae"],
    }


def evaluate(spec, state, batches):
    t = state["threshold"]
    raw = generate(spec, t)
    exact = spec == EXACT
    row = {"track": "E" if exact else "Q"}
    with Kernel(raw, RUN) as k:
        if exact:
            cutoff = 625 * t * t
        else:
            p, g, _ = batches["train"]
            a, b = actions(p)
            scores = k(p, -1)
            cutoff = fit(scores.clip(min=0), scores < 0, abs(a - b), g == b)
        row["cutoff"] = cutoff
        header = freeze(raw, cutoff)
        row["area"] = resources(
            state["area_tool"], header, spec, t, state["base_area"]["unit"]
        )
        row["saving_pct"] = 100 * (
            1 - row["area"]["total"] / state["base_area"]["total"]
        )
        p, g, _ = batches["probe"]
        outputs = k(p, cutoff)
        row["probe"] = outputs.tolist()
        row["probe_max"] = int(abs(outputs - g).max())
        if row["probe_max"] > (0 if exact else state["limits"]["max_error"]):
            row.update(status="rejected", reasons=["定向探针误差超限"])
            return row, header
        dev = batches["dev"]
        row["dev"] = metrics(dev, k(dev[0], cutoff))
        reasons = violations(row["dev"], state["limits"], exact)
        if exact:
            p, g, _ = batches["train"]
            row["train_changed"] = int(np.count_nonzero(k(p, cutoff) != g))
            if row["train_changed"]:
                reasons.append("校准集逐位不一致")
        if row["saving_pct"] <= 0:
            reasons.append("当前成本指标未下降")
        row.update(status="eligible" if not reasons else "rejected", reasons=reasons)
    return row, header
