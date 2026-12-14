"""Persist each round; keep final evaluation separate from planning."""

from dataclasses import asdict
from hashlib import sha256
import json
import math
from pathlib import Path

import numpy as np

from .evaluation import (
    ablation,
    evaluate,
    exchange,
    load_split,
    metrics,
    prepare,
    resources,
    violations,
)
from .kernel import EXACT, Kernel, Structure
from .planner import brief, frontier, offline, validate_batch

FILES = ("reference.h", "train.npz", "dev.npz", "holdout.npz", "probe.npz")


def write(path, text):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def dump(path, obj):
    write(path, json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read(folder, expected_version=1):
    state = json.loads((folder / "state.json").read_text())
    if state.get("version") != expected_version:
        raise ValueError("实验目录与运行模式不匹配")
    for name, expected in state["hashes"].items():
        if digest(folder / name) != expected:
            raise ValueError(f"冻结文件有改动，请新建实验 {name}")
    return state


def report(state):
    unit = state["base_area"]["unit"]
    selected = frontier(state)
    lines = [
        "# ISP 门控结构探索",
        "",
        f"输入为{state['data']}，IQ 阈值 T={state['threshold']}。原版成本 {state['base_area']['total']} {unit}。",
        f"演示验收限值为 MAE ≤ {state['limits']['max_mae']} LSB，最大误差 ≤ {state['limits']['max_error']} LSB。",
    ]
    if not state["area_tool"]:
        lines += ["**当前仅比较逻辑行存储 bit/列，未估算逻辑、物理宏及芯片面积。**"]
    lines += [
        "",
        f"探针的原版输出为 {state['intent']['reference_outputs']}。仅看中间三行且二选一的最坏误差下界为 {state['intent']['binary_choice_bound']} LSB。",
        "",
        "| 轮次 | ID | 父版 | 窗口 / 统计量 / 边界 / 保护 | 成本 | 开发 MAE | 开发最大 | 探针最大 | 判断 |",
        "|---:|---|---|---|---:|---:|---:|---:|---|",
    ]
    for r in state["history"]:
        s = r["structure"]
        spec = f"{s['window']} / {s['metric']} / {s['edge']} / {int(s['guard'])}"
        dev = r.get("dev")
        values = f"{dev['mae']:.4f} | {dev['max']}" if dev else "跳过 | —"
        note = "、".join(r["reasons"]) or "开发通过"
        if (
            r["track"] == "E"
            and dev
            and dev["max"] == 0
            and r["probe_max"] == 0
            and not r.get("train_changed")
        ):
            note = "样本逐位一致 " + note
        lines.append(
            f"| {r['round']} | [{r['id']}](kernels/{r['id']}.h) | {r['parent']} | {spec} | {r['area']['total']} | {values} | {r['probe_max']} | {note} |"
        )
    lines += ["", "开发集非支配候选为 " + ("、".join(selected) or "无") + "。", ""]
    if "final" in state:
        final = state["final"]
        lines += [
            "## 锁定验收",
            "",
            f"锁定版本为 {final['locked']}。最终保留 **{final['chosen']}**。",
        ]
        if "holdout" in final:
            m = final["holdout"]
            lines += [
                f"独立验收 MAE {m['mae']:.4f} LSB，P99 {m['p99']}，最大 {m['max']}，样本数 {m['n']}。"
            ]
        lines += ["、".join(final["reasons"]) or "已通过本次配置的数值门槛。"]
        if final["chosen"] != "B":
            winner = next(r for r in state["history"] if r["id"] == final["chosen"])
            lines += [
                f"相对原版，{unit} 从 {state['base_area']['total']} 降至 {winner['area']['total']}，减少 {winner['saving_pct']:.2f}%。"
            ]
    else:
        lines += ["尚未执行独立验收。"]
    lines += ["", "## 迭代依据", ""]
    for t in state["intent"].get("tests", []):
        lines.append(
            f"- 探针　{t['hypothesis'].rstrip('。')}。预测 {t['predicted']}，原版 {t['actual']}。"
        )
    for r in state["history"]:
        lines.append(f"- **{r['id']}**　{r['hypothesis']}")
        if r.get("dev") and r["dev"]["max"]:
            w = r["dev"]["witness"]
            lines.append(
                f"  最差场景 {w['scene']}，原版 {w['gold']}，候选 {w['actual']}。"
            )
    return "\n".join(lines) + "\n"


def save(folder, state):
    dump(folder / "state.json", state)
    write(folder / "report.md", report(state))
    prompt = (
        brief(state, (folder / "reference.h").read_text())
        if "final" not in state
        else {"closed": True}
    )
    dump(folder / "brief.json", prompt)


def batches(folder, state):
    data = {key: load_split(folder, key) for key in ("train", "dev", "probe")}
    tests = state["intent"].get("tests", [])
    if tests:
        p, g, labels = data["probe"]
        data["probe"] = (
            np.concatenate([p, [x["patch"] for x in tests]]),
            np.concatenate([g, [x["actual"] for x in tests]]),
            np.concatenate([labels, ["challenge"] * len(tests)]),
        )
    return data


def challenge(folder, state, tests):
    """Recheck prior survivors so new probes apply to all selectable structures."""
    p = np.array([test["patch"] for test in tests], dtype=np.int64)
    with Kernel((folder / "reference.h").read_text(), "reference(p,arg)") as original:
        gold = original(p, state["threshold"])
    mean = (p[:, 1:4, 1:4].sum(axis=(1, 2)) + 4) // 9
    if not np.all((gold == mean) | (gold == p[:, 2, 2])):
        raise ValueError("新探针发现原版超出二选一接口")
    state["intent"].setdefault("tests", []).extend(
        dict(t, actual=int(g)) for t, g in zip(tests, gold)
    )
    for row in state["history"]:
        if row["status"] != "eligible":
            continue
        path = folder / "kernels" / (row["id"] + ".h")
        if digest(path) != row["header_hash"]:
            raise ValueError("候选头文件已被修改")
        with Kernel(path.read_text(), "candidate(p)") as k:
            output = k(p)
        row["probe"].extend(output.tolist())
        row["probe_max"] = max(row["probe_max"], int(abs(output - gold).max()))
        if row["probe_max"] > (
            0 if row["track"] == "E" else state["limits"]["max_error"]
        ):
            row.update(status="rejected", reasons=["新探针误差超限"])


def record(plan, state, data):
    row, header = evaluate(Structure(**plan["structure"]), state, data)
    return dict(
        plan,
        **row,
        round=state["round"],
        header_hash=sha256(header.encode()).hexdigest(),
    ), header


def initialize(
    folder,
    *,
    threshold=12,
    max_error=60,
    max_mae=0.5,
    area_tool=None,
    dataset=None,
    reference=None,
):
    if not (
        1 <= threshold <= 127
        and 0 <= max_error <= 1023
        and math.isfinite(max_mae)
        and max_mae >= 0
    ):
        raise ValueError("要求 T 在 1..127，最大误差在 0..1023，MAE 限值非负且有限")
    if reference and not dataset:
        raise ValueError("自定义原版需要配套数据集")
    if folder.exists() and any(folder.iterdir()):
        raise ValueError("请使用空目录或用 step 继续已有实验")
    source = Path(reference or Path(__file__).with_name("reference.h")).read_text()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "kernels").mkdir()
    write(folder / "reference.h", source)
    intent = prepare(folder, dataset, source, threshold)
    state = {
        "version": 1,
        "round": 0,
        "history": [],
        "rounds": [],
        "data": "外部窗口数据" if dataset else "合成窗口",
        "threshold": threshold,
        "limits": {"max_error": max_error, "max_mae": max_mae},
        "area_tool": area_tool,
        "base_area": resources(area_tool, source, None, threshold),
        "smooth_bound": (math.isqrt(1800 * threshold**2) + 4) // 9,
        "intent": intent,
        "ablation": ablation(folder),
        "hashes": {name: digest(folder / name) for name in FILES},
    }
    plan = {
        "id": "exact",
        "parent": "B",
        "structure": asdict(EXACT),
        "hypothesis": "先平移像素再求方差，检验整数等价性。实际硬件收益待测。",
    }
    r, h = record(plan, state, batches(folder, state))
    state["history"].append(r)
    write(folder / "kernels/exact.h", h)
    save(folder, state)
    return state


def step(folder, proposal_file=None, planner=None):
    state = read(folder)
    if "final" in state or "locked" in state:
        raise ValueError("已锁定，不能继续探索")
    if proposal_file:
        batch = json.loads(Path(proposal_file).read_text())
        mode = "interactive"
    elif planner:
        batch = exchange(planner, brief(state, (folder / "reference.h").read_text()))
        mode = "planner"
    else:
        batch = offline(state)
        mode = "rules"
    accepted, skipped = validate_batch(batch, state)
    tests = batch.get("tests", [])
    if not accepted and not tests:
        return {"evaluated": [], "skipped": skipped, "mode": mode}
    state["round"] += 1
    if tests:
        challenge(folder, state, tests)
    data = batches(folder, state)
    results = [record(p, state, data) for p in accepted]
    for r, h in results:
        state["history"].append(r)
        write(folder / "kernels" / (r["id"] + ".h"), h)
    summary = {
        "tests": len(tests),
        "evaluated": [r["id"] for r, _ in results],
        "skipped": skipped,
        "mode": mode,
    }
    state["rounds"].append(summary)
    save(folder, state)
    return summary


def finish(folder):
    state = read(folder)
    if "final" in state:
        return state["final"]
    if "locked" not in state:
        # Deterministic choice before reading any holdout measurements.
        state["locked"] = next(iter(frontier(state)), "B")
        dump(folder / "state.json", state)
    selected = state["locked"]
    result = {
        "locked": selected,
        "chosen": "B",
        "reasons": ["无通过成本和数值门槛的候选"],
    }
    if selected != "B":
        row = next(r for r in state["history"] if r["id"] == selected)
        kernel = folder / "kernels" / (selected + ".h")
        if digest(kernel) != row["header_hash"]:
            raise ValueError("锁定版本源码有改动，拒绝验收")
        data = load_split(folder, "holdout")
        with Kernel(kernel.read_text(), "candidate(p)") as k:
            m = metrics(data, k(data[0]))
        reasons = violations(m, state["limits"], row["track"] == "E")
        result.update(holdout=m, reasons=reasons, chosen="B" if reasons else selected)
    state["final"] = result
    save(folder, state)
    return result
