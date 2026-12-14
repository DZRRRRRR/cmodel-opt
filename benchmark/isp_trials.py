"""Fixed-budget innovate experiment for three ISP window modules."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import shlex
import shutil
import sys
import tempfile

import numpy as np

from ispopt import innovation
from ispopt.lab import digest, dump, write
from ispopt.planner import frontier

from . import suite
from .resource import UNIT, WEIGHTS, compiler, score

PROJECT = Path(__file__).resolve().parent.parent
ROOT = PROJECT / ".runs" / "generalization"
GROUPS = ("direct1", "system1", "direct2", "system2")
ROUNDS, PER_ROUND = 3, 2
ROW_SENSITIVITY = (2, 4, 8)
COUNTS = {**suite.TRAIN_DEV_COUNTS, "holdout": 1536}
SEEDS = {module: {"train": 2026121400 + i * 2, "dev": 2026121401 + i * 2}
         for i, module in enumerate(suite.TASKS)}
COST_RULE = (
    "用固定参数 t=0 将源码同样降至 Clang -O2 非向量化 LLVM IR，常量循环完全展开。"
    "行跨度按实际保留的静态像素读行号最大值减最小值计算；仍有动态读时取全窗。"
    "总分为 1 加各资源项乘权重之和，行项单位为每列位数，其他项单位为优化后指令计数。"
    "成本越低越好，在同一分数单位里比较同一模块。"
)
SYNTAX = (
    "p 为行优先只读像素，t 固定 0。候选 body 仅含函数体，允许有初值的 int/const int 局部标量、"
    "十进制整数常量、p[i]、整数算术/比较/位运算、三元、if/else/return、纯标量赋值和"
    "for (int i=0; i<N; ++i) 形式的常量界循环。禁止其它函数、指针、数组、转换、预处理、浮点数，"
    "且只可使用 32 位有符号整数有效操作。严禁按样本硬编码输出。"
)
PROTOCOL = (
    "每轮提交恰好两个候选，共三轮；失败和重复均占位。"
    "parent 用 B 或先前轮已生成头文件的 cNNN，track 用 E（指定数据和固定探针逐位一致）"
    "或 Q（按冻结上限）；Q 仅以开发集整体 MAE/最大值及固定探针最大值判定。"
    "tests 必须缺省或 []。留出只验按开发默认 frontier 锁定的唯一候选；不通过回退 B。"
    "只读本 CLI 返回的实验数据和公共说明，只写自己的组目录。"
)


def read_json(path):
    return json.loads(path.read_text())


def private_dir():
    tag = sha256(str(PROJECT).encode()).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"ispopt-generalization-{tag}"


def methodology_hashes():
    files = [*sorted(Path(__file__).resolve().parent.glob("*.py")),
             *sorted(suite.REFS.glob("*.h")),
             *sorted((PROJECT / "ispopt").glob("*.py"))]
    return {str(p.relative_to(PROJECT)): digest(p) for p in files}


def init_engine(folder, module, dataset):
    cfg = suite.TASKS[module]
    return innovation.initialize(
        folder, reference=suite.REFS / f"{module}.h", dataset=dataset,
        bits=suite.BITS, threshold=suite.T, max_error=cfg["max_error"],
        max_mae=cfg["max_mae"],
        area_tool=shlex.join([sys.executable, "-m", "benchmark.resource", str(cfg["size"])]),
    )


def protect_search_files(folder, state, group):
    state["hashes"].pop("holdout.npz", None)
    (folder / "holdout.npz").unlink()
    innovation.save(folder, state)
    scrub_direct(folder, group)


def scrub_direct(folder, group):
    if group.startswith("direct"):
        for name in ("brief.json", "report.md"):
            (folder / name).unlink(missing_ok=True)


def prepare():
    manifest_path = ROOT / "manifest.json"
    private = private_dir()
    if manifest_path.exists() or private.exists():
        raise ValueError("冻结实验已存在")
    private.mkdir(mode=0o700)
    ROOT.mkdir(parents=True, exist_ok=True)
    manifest = {
        "compiler": compiler(), "numpy": np.__version__, "python": sys.version,
        "methodology_sha256": methodology_hashes(), "groups": GROUPS,
        "rounds": ROUNDS, "per_round": PER_ROUND, "counts_per_scene": COUNTS,
        "scenes": suite.SCENES, "weights": WEIGHTS,
        "row_weight_sensitivity": ROW_SENSITIVITY, "modules": {},
    }
    holdout_seeds = {}
    for module, seeds in SEEDS.items():
        holdout_seeds[module] = secrets.randbits(64)
        datafile = private / f"{module}.npz"
        np.savez_compressed(datafile, **suite.dataset(module, {**seeds, "holdout": holdout_seeds[module]}, COUNTS))
        for group in GROUPS:
            folder = ROOT / group / module / "engine"
            state = init_engine(folder, module, datafile)
            case_manifest = {
                "config": suite.TASKS[module], "t": suite.T, "bits": suite.BITS,
                "search_seeds": seeds, "hashes": state["hashes"].copy(),
                "base_area": state["base_area"],
                "fixed_probes_sha256": hash_probes(state),
            }
            first = manifest["modules"].setdefault(module, case_manifest)
            if case_manifest != first:
                raise ValueError("初始化冻结数据在组间不一致")
            private_holdout = private / f"{module}-holdout.npz"
            if not private_holdout.exists():
                shutil.copyfile(folder / "holdout.npz", private_holdout)
            protect_search_files(folder, state, group)
        datafile.unlink()
    dump(private / "seeds.json", holdout_seeds)
    dump(manifest_path, manifest)
    return manifest


def hash_probes(state):
    return sha256(json.dumps(state["tests"], sort_keys=True).encode()).hexdigest()


def frozen():
    manifest = read_json(ROOT / "manifest.json")
    if manifest["methodology_sha256"] != methodology_hashes() or manifest["compiler"] != compiler():
        raise ValueError("实验工具或编译器发生变更")
    return manifest


def case(group, module, manifest):
    folder = ROOT / group / module / "engine"
    state = innovation.current(folder)
    record = manifest["modules"][module]
    if (state["base_area"] != record["base_area"] or hash_probes(state) != record["fixed_probes_sha256"]
            or any(record["hashes"].get(n) != h for n, h in state["hashes"].items() if n != "optimized.h")
            or state["shape"] != [record["config"]["size"]] * 2
            or state["limits"] != {k: record["config"][k] for k in ("max_mae", "max_error")}
            or state["bits"] != record["bits"] or state["threshold"] != record["t"]):
        raise ValueError("冻结样本、分项、固定探针或门槛发生变更")
    return folder, state


def allowed_feedback(row):
    result = {key: row[key] for key in ("id", "status", "parent", "track", "area", "probe_max") if key in row}
    for split in ("train", "dev"):
        if split in row:
            result[split] = {k: row[split][k] for k in ("n", "mae", "max", "p99", "changed", "bias")}
    result["reasons"] = [
        re.sub(r"样本 \d+ 返回 -?\d+", "输出越界", reason)
        for reason in row.get("reasons", [])
    ]
    return result


def brief(group, module, folder, state):
    ctx = innovation.proposal_context(folder, state)
    common = {
        "module": module, "function": suite.TASKS[module]["description"],
        "syntax": SYNTAX, "protocol": PROTOCOL, "cost_rule": COST_RULE,
        "cost_unit": UNIT, "cost_weights": WEIGHTS,
        "example": {"understanding": "观察或修改目标", "edits": [
            {"parent": "B", "track": "E", "hypothesis": "修改摘要", "body": "<第一份函数体>"},
            {"parent": "B", "track": "Q", "hypothesis": "修改摘要", "body": "<第二份函数体>"},
        ]},
    }
    if group.startswith("system"):
        ctx["instruction"] = (
            "使用结构探索评审：区分确定语义和操作意图，比较行干预、训练样本、固定探针和开发反例。"
            "检查首个失败原因并提出两个可检验候选。可在 understanding 中写下假设和预测，"
            "只使用已冻结的评估探针。"
        )
        return {**common, **ctx}
    keys = ("reference.h", "shape", "unsigned_bits", "t", "base_area", "limits",
            "samples", "tests", "round", "previous_ids")
    return {
        **common, **{key: ctx[key] for key in keys},
        "history": [allowed_feedback(r) for r in state["history"]],
    }


def step(group, module, proposal, folder, state):
    if state["round"] >= ROUNDS or "locked" in state:
        raise ValueError("固定预算已经用完")
    batch = read_json(proposal)
    if (not isinstance(batch, dict) or set(batch) - {"understanding", "edits", "tests"}
            or not isinstance(batch.get("edits"), list) or len(batch["edits"]) != PER_ROUND
            or batch.get("tests", []) != []):
        raise ValueError("需恰好两条 edits、understanding、无额外 tests")
    if not isinstance(batch.get("understanding"), str) or not 0 < len(batch["understanding"].strip()) <= 2400:
        raise ValueError("understanding 需要 1 至 2400 个字符")
    record = folder.parent / f"round-{state['round'] + 1}.json"
    if record.exists():
        raise ValueError("该轮已有提交文件")
    dump(record, batch)
    log = innovation.step(folder, proposal_file=record)
    scrub_direct(folder, group)
    updated = innovation.current(folder)
    return {"evaluated": log["evaluated"], "brief": brief(group, module, folder, updated)}


def outcomes(group, module, state, decision):
    by_id = {row["id"]: row for row in state["history"]}
    base = state["base_area"]
    final = by_id.get(decision["chosen"], {}).get("area", base)
    selected = by_id.get(decision["locked"], {})
    estimates = {
        str(weight): {
            "base": score(base["breakdown"], weight),
            "final": score(final["breakdown"], weight),
            "locked": score(selected.get("area", base)["breakdown"], weight),
        }
        for weight in ROW_SENSITIVITY
    }
    return {
        "group": group, "module": module, "decision": decision,
        "baseline": base, "final_area": final, "locked_area": selected.get("area", base),
        "locked_dev": selected.get("dev"), "locked_track": selected.get("track"),
        "eligible": [r["id"] for r in state["history"] if r["status"] == "eligible"],
        "attempts": [allowed_feedback(r) for r in state["history"]],
        "saving_pct": 100 * (base["total"] - final["total"]) / base["total"],
        "weight_sensitivity": estimates,
    }


def replay_search(group, module, folder, state, manifest):
    """Replay every proposal without using independent holdout in selection."""
    seeds = SEEDS[module]
    # innovate init validates all splits. For replay, a clone of dev occupies its placeholder holdout.
    data = suite.dataset(module, seeds, COUNTS)
    for suffix in ("", "_gold", "_scene"):
        data["holdout" + suffix] = data["dev" + suffix]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        samples = path / "search.npz"
        np.savez_compressed(samples, **data)
        replay = path / group
        baseline = init_engine(replay, module, samples)
        protect_search_files(replay, baseline, group)
        for index in range(1, ROUNDS + 1):
            proposal = folder.parent / f"round-{index}.json"
            innovation.step(replay, proposal_file=proposal)
        reproduced = innovation.current(replay)
        keys = ("round", "history", "rounds", "tests", "limits", "base_area", "shape",
                "intervention", "area_tool", "analysis", "hashes")
        for key in keys:
            if reproduced[key] != state[key]:
                raise ValueError(f"未能重建 {group}/{module} 的 {key}")
        for row in state["history"]:
            if "header_hash" in row:
                innovation.header(folder, row)
        by_round = [r["round"] for r in state["history"]]
        if by_round != [i for i in range(1, ROUNDS + 1) for _ in range(PER_ROUND)]:
            raise ValueError("候选预算不一致")
        return next(iter(frontier(reproduced)), "B")


def finalize(manifest):
    if (ROOT / "audit.json").exists() or (ROOT / "locked.json").exists():
        raise ValueError("本轮基准已锁定")
    states = [(group, module, *case(group, module, manifest))
              for group in GROUPS for module in suite.TASKS]
    if any(state["round"] != ROUNDS or len(state["history"]) != ROUNDS * PER_ROUND
           or "locked" in state for group, module, folder, state in states):
        raise ValueError("所有 12 个实验必须花完预算且保持未锁定")
    private = private_dir()
    locked = {}
    for group, module, folder, state in states:
        winner = replay_search(group, module, folder, state, manifest)
        locked.setdefault(group, {})[module] = {
            "candidate": winner,
            "state_sha256": digest(folder / "state.json"),
            "proposals_sha256": {f"round-{i}.json": digest(folder.parent / f"round-{i}.json")
                                for i in range(1, ROUNDS + 1)},
            "header_sha256": next(
                (r["header_hash"] for r in state["history"] if r["id"] == winner),
                state["hashes"]["reference.h"],
            ),
        }
    dump(ROOT / "locked.json", locked)
    results = []
    for group, module, folder, state in states:
        record = locked[group][module]
        if digest(folder / "state.json") != record["state_sha256"]:
            raise ValueError("实验状态锁定后发生修改")
        holdout = private / f"{module}-holdout.npz"
        expected = manifest["modules"][module]["hashes"]["holdout.npz"]
        if digest(holdout) != expected:
            raise ValueError("留出文件 SHA-256 不匹配")
        shutil.copyfile(holdout, folder / "holdout.npz")
        state["hashes"]["holdout.npz"] = expected
        state["locked"] = record["candidate"]
        innovation.save(folder, state)
        decision = innovation.finish(folder)
        results.append(outcomes(group, module, state, decision))
    seeds = read_json(private / "seeds.json")
    for module, seed in seeds.items():
        p, scene = suite.samples(module, seed, COUNTS["holdout"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "holdout.npz"
            np.savez_compressed(path, p=p, g=suite.golden(module, p), scene=scene)
            if digest(path) != manifest["modules"][module]["hashes"]["holdout.npz"]:
                raise ValueError(f"{module} 留出未能从公开种子重建")
    deltas = []
    for module in suite.TASKS:
        values = {r["group"]: r["saving_pct"] for r in results if r["module"] == module}
        deltas.append({
            "module": module, "direct_pct": [values["direct1"], values["direct2"]],
            "system_pct": [values["system1"], values["system2"]],
            "system_minus_direct_pp": [values[f"system{i}"] - values[f"direct{i}"] for i in (1, 2)],
        })
    audit = {
        "manifest_sha256": digest(ROOT / "manifest.json"),
        "locked_sha256": digest(ROOT / "locked.json"),
        "holdout_seeds": seeds, "results": results, "deltas": deltas,
        "system_minus_direct_mean_pp": sum(sum(r["system_minus_direct_pp"]) for r in deltas) / len(results) * 2,
    }
    dump(ROOT / "audit.json", audit)
    return audit


def main():
    parser = argparse.ArgumentParser(__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    for name in ("brief", "step"):
        p = commands.add_parser(name)
        p.add_argument("group", choices=GROUPS)
        p.add_argument("module", choices=suite.TASKS)
        if name == "step":
            p.add_argument("proposal", type=Path)
    commands.add_parser("prepare")
    commands.add_parser("finalize")
    args = parser.parse_args()
    try:
        if args.cmd == "prepare":
            result = prepare()
        elif args.cmd == "finalize":
            result = finalize(frozen())
        else:
            folder, state = case(args.group, args.module, frozen())
            result = (brief(args.group, args.module, folder, state) if args.cmd == "brief"
                      else step(args.group, args.module, args.proposal, folder, state))
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
