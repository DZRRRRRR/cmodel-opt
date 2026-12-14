# 工作台交付验收

## 正式 MATF 单页

1. 在桌面 Chrome 打开仓库中的 [工作台单页](index.html)，在地址末尾加上 `#quality` 后重新打开。滚动结束时，页面应定位到「画质统计与像素对照」。默认已锁定组应显示独立留出的 80 对帧，并将公开图像标为「MATF 独立留出合成样本」。裁切图只显示局部像素。
2. 将算法 DAG 依次切换为「候选」「原版」「对照」。各模式应显示对应图窗。将画质切至「开发集」再切回「独立留出」，默认组应分别显示 48 对帧和 80 对帧。在像素对照中切到绝对差异，所选按钮应高亮，图像显示绝对码值差。
3. 将浏览器视口宽度设为 390 CSS px，等待布局稳定。页面整体应无横向滚动条，质量画布和演化图窗口均应可见。演化图可在自身窗口内横向滚动。

## 同页导入非 MATF 夹具

在仓库根目录运行下列命令。它在系统临时目录写入虚构工作流状态，经实际 Studio 导出器生成 `studio-acceptance.json`，并清理虚构状态。请在空闲的输出文件名下运行。命令直接构造验收场景，无需执行搜索、模型或评估器。

```sh
python3 - <<'PY'
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ispopt.studio.data import dataset

def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")

def graph(bits):
    return {"output": "box", "nodes": [
        {"id": "box", "kind": "map", "body": "current", "bits": bits,
         "inputs": [{"source": "current"}]},
    ]}

def measured(cost):
    return {"cost": cost, "passes": True, "exact": True,
            "error": {"mae": 0, "p99": 0, "max": 0}}

baseline = {"graph": graph(8), "evaluation": measured(100)}
original = {"id": "original", "cost": 100, "require_exact": True}
winner = {"id": "c002", "cost": 70, "require_exact": True}

def attempt(identifier, parent, round_number, slot, cost):
    return {"id": identifier, "parent": parent, "round": round_number,
            "slot": slot, "category": "exact", "graph": graph(7),
            "evaluation": measured(cost)}

attempts = [
    {"id": "c001", "parent": "original", "round": 1, "slot": 1, "category": "invalid"},
    attempt("c002", "original", 1, 2, 70),
    attempt("c003", "c001", 2, 1, 69),
    attempt("c004", "c005", 2, 2, 67),
    attempt("c005", "c002", 3, 1, 65),
]

def complete(lock, cost, pairs):
    return {"status": "complete", "locked": lock, "retained": lock["id"],
            "retained_cost": lock["cost"], "frame_pairs": pairs,
            "evaluation": measured(cost)}

groups = {
    "single-01": (original, complete(original, 99, 3)),
    "single-02": (winner, complete(winner, 70, 80)),
    "single-03": (winner, {"status": "interrupted", "locked": winner,
                          "retained": "original", "retained_cost": 100}),
    "single-04": (None, None),
}

with TemporaryDirectory() as folder:
    run = Path(folder) / "generic-box"
    write(run / "experiment.json", {
        "phase": "audited", "groups": [{"id": key, "arm": "single"} for key in groups],
    })
    for group_id, (lock, audit) in groups.items():
        state = {"baseline": baseline, "attempts": attempts}
        if lock is not None:
            state.update(locked=lock, audit=audit)
        write(run / "groups" / group_id / "state.json", state)
    payload = dataset(runs=[run])

group = next(item for item in payload["cases"][0]["groups"] if item["id"] == "single-02")
locked = next(item for item in group["attempts"] if item["id"] == "c002")
locked["images"] = [{"scene": "Generic box", "width": 2, "height": 2,
                     "bitDepth": 8, "crop": "center",
                     "original": [1, 2, 3, 4], "candidate": [1, 2, 3, 5]}]
with Path("studio-acceptance.json").open("x", encoding="utf-8") as output:
    json.dump(payload, output, ensure_ascii=False)
PY
```

在当前浏览器的同一标签页使用「导入实验」选择生成的 JSON。确认导入成功，实验、策略组选择器、中段图形和证据区切换到通用实验，策略组共有四个。以下各项在同一次导入后执行。

| 验收条件 | 触发步骤 | 预期结果 |
| --- | --- | --- |
| 原版锁定后审计成本不一致 | 在 `single-01` 选原版，切到「独立留出」。夹具锁定成本为 100，审计成本为 99，保留 ID 仍为 `original`，观测误差为零。 | 工程状态、演化与画质区均显示留出未通过。零误差可作为观测值，验收仍失败。 |
| 后端拒绝的父版本不得用于对比 | 在 `single-02` 依次选 `c003` 和 `c004`，检查候选改动、资源表及演化图。再选通过父版本校验的 `c005`。 | `c003` 的 `c001` 无有效候选图，`c004` 的 `c005` 来自未来轮次。两项均无对应父版对比或派生边。对照项 `c005` 应能相对有效父版 `c002` 比较。 |
| 未验收组及中断组不得继承样本量 | 在 `single-02` 查看 `c002` 的 80 个留出样本，依次切到 `single-03` 和 `single-04`，各切到「独立留出」。 | 中断组显示执行失败或有记录的回退，未锁定组显示未锁定。两组的摘要、画质、过程详情和工程结论均不显示 80 个样本。 |
| 来源缺失的裁切图要保留未知标记 | 回到 `single-02` 和锁定项 `c002`，切至「独立留出」，查看通用 2×2 图的标题和裁切说明。 | 图像标为「像素来源未提供」和「图像裁切」，图像说明中无「合成留出」或「MATF」。 |

正式单页已在 Chrome 的离线文件和本机 HTTP 回环入口各执行一遍，涵盖上表四项、同页导入、锚点、视图切换及 390 CSS px 视口。移动设备及其他浏览器未纳入本轮回归。
