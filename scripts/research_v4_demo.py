"""Render a verified offline walkthrough of the synthetic v4 research loop."""

import argparse
from html import escape
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from examples.workflow import lead_demo_adapter as adapter
from ispopt.studio.__main__ import html_document
from ispopt.workflow import evolution
from scripts import lead_demo

SYSTEM = "system-01"
DIRECT = "direct-01"
PLAN = {
    "nodes": ["gain", "phase", "point"],
    "observe": "point",
    "intervene": "gain",
    "bindings": {
        "x": [{"node": "gain", "port": 0}],
        "y": [{"node": "point", "port": 1}],
    },
    "variables": {"x": [0, 15], "y": [0, 15]},
    "change": {"kind": "fix", "value": 0},
    "model": {"baseline": "(3*x+1)//4+y//2", "effect": "-((3*x+1)//4)", "tolerance": 0},
}
TARGET = {
    "kind": "node",
    "node": "point",
    "bindings": {"x": "p[0]", "y": "p[1]"},
    "variables": {"x": [0, 11], "y": [0, 15]},
}
ACTIONS = {
    "intervene": "跨节点干预",
    "science": "科学试验",
    "review": "请求独立评审",
    "critique": "独立评审",
    "handoff": "提交工程试验",
}
STATUSES = {
    "supported": "局部检查支持",
    "counterexample": "发现反例",
    "review_requested": "已请求评审",
    "endorsed": "评审支持",
    "handed_off": "已交接",
}
ATTRIBUTIONS = {
    "mismatch": "候选偏离交接结构",
    "consistent": "候选符合交接结构",
    "unknown": "缺少结构归因读数",
}
PROTOTYPES = {
    "matched": "声明域内原型与候选一致",
    "different": "候选与原型存在局部差异",
    "unavailable": "缺少有效原型对照",
    "not_requested": "未要求原型核对",
}


def create_fixture(root):
    project, env = lead_demo.create_fixture(root)
    (project.parent / "original.txt").write_text(adapter.V4_ORIGINAL, encoding="utf-8")
    config = lead_demo.read_json(project)
    config["mode"] = "comparison"
    config["budget"]["batch"] = 2
    config["leadResearch"].update(
        {
            "version": 2,
            "brief": "Model how a gain and integer rounding phase affect the final output.",
        }
    )
    project.write_text(json.dumps(config), encoding="utf-8")
    for role, key in lead_demo.ROLE_ENV.items():
        env[key] = json.dumps(
            [
                sys.executable,
                "-m",
                "scripts.research_v4_demo",
                "--role",
                role,
                str(root),
            ]
        )
    return project, env


def _science(parents, code, purpose):
    return {
        "action": "science",
        "parents": parents,
        "purpose": purpose,
        "target": TARGET,
        "code": code,
        "tolerance": 0,
    }


def _handoff(prototype, at_most):
    return {
        "action": "handoff",
        "parents": [prototype],
        "principle": "Separate the integer phase from the final division.",
        "prediction": "Change the final point body while preserving its local output.",
        "risk": "An edit at another stage could reach the cost target.",
        "next_test": "Compare the implemented point body against the prototype.",
        "forecast": {"metric": "total_delta", "at_most": at_most},
        "contract": {
            "family": "arithmetic",
            "expect": [{"node": "point", "change": "body"}],
            "prototype": prototype,
        },
    }


def _lead(turn, index):
    if turn == 1:
        return {
            1: {
                "action": "intervene",
                "parents": [],
                "purpose": "Isolate gain.",
                "spec": PLAN,
            },
            2: _science(
                ["r1a1"], "result = x + (y + 1) // 2", "Test a half-up rounding offset."
            ),
            3: _science(
                ["r1a2"],
                "result = x + y // 2",
                "Remove the offset and verify the repair.",
            ),
            4: {
                "action": "review",
                "parents": ["r1a3"],
                "question": "Does the repair preserve truncation?",
            },
            6: _handoff("r1a3", -10),
        }[index]
    return {
        1: _science(
            ["r1a3", "r1a5"],
            "result = x + np.floor(y / 2)",
            "Retest after an implementation mismatch.",
        ),
        2: _handoff("r2a1", -30),
    }[index]


def _candidate(variant):
    node, _, cost = adapter.V4_VARIANTS[variant]
    delta = cost - 100
    return {
        "candidates": [
            {
                "parent": "original",
                "hypothesis": "Exercise a fixed synthetic candidate.",
                "design": {
                    "version": 1,
                    "structure_family": "arithmetic",
                    "affected_paths": [[node]],
                    "expected_delta": {
                        "logic": delta,
                        "memory": 0,
                        "traffic": 0,
                        "total": delta,
                    },
                    "preserved_invariants": ["interface", "sample_exact"],
                    "falsifier": {"metric": "total_delta", "op": "ge", "threshold": -5},
                },
                "graph": adapter.v4_graph(variant),
            }
        ]
    }


def provider(root, role):
    request = json.load(sys.stdin)
    with (root / "calls.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps({"role": role, "request": request}) + "\n")
    context = request["context"]
    turn = context["round"]
    if role == "lead":
        index = int(context["lab"]["nextId"].removeprefix(f"r{turn}a"))
        if (
            turn == 2
            and context["lab"]["engineering"][-1]["attribution"]["verdict"]
            != "mismatch"
        ):
            raise ValueError(
                "the second round must receive the measured structural mismatch"
            )
        response = _lead(turn, index)
    elif role == "reviewer":
        response = {
            "action": "critique",
            "parents": ["r1a4"],
            "verdict": "endorse",
            "reason": "The repair preserves truncation on the local domain.",
            "next_test": "Require the point edit and check the implemented prototype.",
        }
    else:
        control = "leadResearch" not in context
        variant = (
            f"control-{turn}" if control else ("mismatch" if turn == 1 else "match")
        )
        extra = "control-2" if turn == 1 else "control-1"
        if not control and turn == 2:
            extra = "paired-control"
        response = {
            "candidates": _candidate(variant)["candidates"]
            + _candidate(extra)["candidates"]
        }
    json.dump(response, sys.stdout)
    return 0


def _fmt(value):
    return format(value, ".6g") if type(value) is float else escape(str(value))


def _row(values, row_id=None):
    title, *cells = values
    ident = f' id="{escape(row_id)}"' if row_id else ""
    return (
        f'<tr{ident}><th scope="row">{title}</th>'
        + "".join(f"<td>{item}</td>" for item in cells)
        + "</tr>"
    )


def _table(labels, rows):
    headers = "".join(f'<th scope="col">{label}</th>' for label in labels)
    return (
        '<div class="table"><table><thead><tr>'
        + headers
        + "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )


def _engineering_rows(rounds):
    rows = []
    for turn in rounds:
        for record in turn["engineering"]:
            a = record["attribution"]
            control = a.get("control")
            comparison = (
                f"配对对照 {_fmt(control['candidate'])}，相对对照 {_fmt(control['total_delta'])}"
                if control
                else "本条未提供配对对照读数"
            )
            observed = "、".join(
                f"{_fmt(check['node'])} "
                + (
                    "已修改"
                    if check.get("observed") is True
                    else "未见修改"
                    if check.get("observed") is False
                    else "缺少图记录"
                )
                for check in a["checks"]
            )
            controls_for = a.get("controls_for") or []
            purpose = (
                "配对对照（用于 " + "、".join(map(_fmt, controls_for)) + "）"
                if controls_for
                else ATTRIBUTIONS[a["verdict"]]
            )
            rows.append(
                _row(
                    (
                        f"第 {turn['round']} 轮 · {_fmt(record['candidate'])}",
                        purpose + "<br>" + observed,
                        PROTOTYPES[a["prototype"]],
                        _fmt(a["deltas"]["total"]) + "<br>" + comparison,
                    )
                )
            )
    return rows


def render(root, env, verification, library):
    report = lead_demo.cli(env, "study", root / "run", "--private", "--group", SYSTEM)
    rounds = report["groups"][SYSTEM]["leadResearch"]
    records = {row["id"]: row["evidence"] for turn in rounds for row in turn["records"]}
    model, challenge = (records["r1a1"][key] for key in ("modeling", "challenge"))
    witness = challenge["worst"]["effect"]
    modeled = (
        f"{model['checked']} 点，最大效应绝对残差 {_fmt(model['max_effect_error'])}"
    )
    challenged = f"{challenge['checked']} 点，最大效应绝对残差 {_fmt(challenge['max_effect_error'])}"
    science = []
    for key in ("r1a2", "r1a3", "r2a1"):
        evidence = records[key]
        if evidence["panel_type"] != "exhaustive_node_grid":
            raise ValueError("the walkthrough expects exhaustive science evidence")
        residuals = evidence["residuals"]
        science.append(
            _row(
                (
                    key,
                    STATUSES[evidence["status"]],
                    evidence["checked"],
                    *(_fmt(residuals[name]) for name in ("mean_error", "mae", "rmse")),
                    evidence["violating_rows"],
                ),
                key,
            )
        )
    scientific = _table(
        ("行动", "结果", "输入点", "残差均值", "MAE", "RMSE", "超差"), science
    )
    engineering = _table(
        ("工程候选", "结构归因", "原型核对", "总代价代理变化"),
        _engineering_rows(rounds),
    )
    repairs = records["r1a3"]["comparison"]
    actions = "".join(
        f"<li><code>{_fmt(s['id'])}</code> {ACTIONS[s['action']]} · {STATUSES[s['status']]}<small>"
        + ("引用 " + "、".join(map(_fmt, s["parents"])) if s["parents"] else "")
        + "</small></li>"
        for turn in rounds
        for s in turn["steps"]
    )
    verified = {row["id"]: row for row in verification["groups"]}
    replay = library["replay"]
    policy = library["policy"]
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>跨节点研究与工程归因</title>
<style>
:root{{color-scheme:light;--ink:#172e28;--muted:#415e55;--line:#c5d6cc;--paper:#f1f6ef;--accent:#29604c}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--paper);color:var(--ink);font:1rem/1.6 system-ui,sans-serif}}
main{{max-width:69rem;margin:auto;padding:clamp(1rem,4vw,3rem)}}header{{margin-bottom:1.2rem}}
h1{{font-size:clamp(2rem,5vw,3.7rem);line-height:1.1;margin:.3rem 0 .7rem}}h2{{font-size:1.22rem;margin:0}}
p{{margin:.4rem 0;color:var(--muted)}}a{{color:var(--accent);text-underline-offset:.2em}}
nav{{display:flex;flex-wrap:wrap;gap:.4rem 1rem;margin-top:.8rem}}
article{{padding:1rem 1.15rem;background:white;border:1px solid var(--line);border-radius:.65rem;margin:.9rem 0}}
.scope{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,17rem),1fr));gap:.75rem}}
.scope div{{padding:.6rem .8rem;background:var(--paper);border-left:3px solid var(--accent)}}.scope p{{margin:0}}
.table{{overflow:auto}}table{{width:100%;border-collapse:collapse;text-align:left;margin:.7rem 0}}
th,td{{vertical-align:top;padding:.5rem .55rem;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}}
th[scope=col]{{white-space:nowrap}}tr:target{{background:var(--paper)}}code{{overflow-wrap:anywhere}}
ol{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,16rem),1fr));gap:.55rem;padding:0;list-style:none}}
li{{padding:.45rem .6rem;background:var(--paper);border:1px solid var(--line)}}li small{{display:block;color:var(--muted)}}
</style></head><body><main>
<header><h1>局部原理成立后，工程是否实现了它？</h1>
<p>这是固定公开数值夹具的离线演示。主研、独立评审和工程响应来自本地预写脚本。开发质量和成本代理读数由合成适配器预设。</p>
<nav aria-label="页面导航"><a href="#intervention">跨节点干预</a><a href="#science">科学试验</a><a href="#engineering">工程归因</a><a href="#library">研究经验</a><a href="#actions">行动记录</a></nav></header>
<article id="intervention"><h2>固定中间值，测量它对下游输出的影响</h2>
<p>原图依次算出 <code>gain = 3x</code>、<code>phase = ⌊(gain + 1)/4⌋</code>，再将 phase 与 y 的整数商相加。两个边界输入各取 0 至 15。干预将 gain 固定为 0，y 保持不变。效应为干预后减干预前，单位是观察节点的整数输出单位。</p>
<div class="scope"><div><strong>建模子集</strong><p>{modeled}</p></div><div><strong>挑战子集</strong><p>{challenged}</p></div></div>
<p>两个子集来自同一声明输入域且互不重合。挑战点示例中，干预前为 {witness["original"]}、干预后为 {witness["intervened"]}，预测效应 {_fmt(witness["predicted_effect"])}。</p></article>
<article id="science"><h2>局部残差区分了两种舍入方法</h2>
<p>原版 point 的局部输入是 phase 和 y。试验 <a href="#r1a2">r1a2</a> 增加半入偏置，修订 <a href="#r1a3">r1a3</a> 恢复原版的截断。同域修复 {repairs["fixed"]} 点，新增超差 {repairs["regressed"]} 点。下表覆盖该节点的声明输入域。</p>
{scientific}</article>
<article id="engineering"><h2>交接后核对实际图与配对对照</h2>
<p>交接要求修改 point 的算式。首轮主候选实际改了 gain。第二轮收到结构核对的读数后重新验证原型，再将修改落实到 point。总代价代理变化以实际父图为基准，相对对照读数来自同轮、同父图且共用其他改动的候选。</p>
{engineering}
<p>固定夹具交付验证通过。直接组最终代理读数 {verified[DIRECT]["effective_cost"]}，研究组 {verified[SYSTEM]["effective_cost"]}。这些预设读数用于验证工作流。局部输入域的结果和合成验收分别记录。</p></article>
<article id="library"><h2>从已验收记录编排下一轮研究</h2>
<p>库提案从可信摘要核验后的历史生成了 {library["entries"]} 条经验。回放覆盖 {len(replay["rounds"])} 轮，其中 {replay["informativeRounds"]} 轮观察到可供排序的失败类型。优先策略 <code>{_fmt(policy)}</code> 的排序代理为 {replay["scores"][policy]}。这衡量策略能否优先调查后来出现的问题。新策略的效果仍需独立验证。</p></article>
<article id="actions"><h2>行动记录</h2><ol>{actions}</ol></article>
</main></body></html>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--studio-output", type=Path, help="also render the verified redacted workbench"
    )
    parser.add_argument("--role", choices=lead_demo.ROLE_ENV, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.role is not None:
        return provider(args.output, args.role)
    with TemporaryDirectory(prefix="research-v4-demo-") as directory:
        root = Path(directory).resolve()
        project, env = create_fixture(root)
        lead_demo.prepare(root, project, env)
        result = lead_demo.cli(env, "auto", root / "run")
        verification = lead_demo.verify(root, env, result)
        library = evolution.propose(
            project,
            project.with_name("next-project.json"),
            [(root / "run", result["sha256sums_sha256"])],
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            render(root, env, verification, library), encoding="utf-8"
        )
        if args.studio_output:
            args.studio_output.parent.mkdir(parents=True, exist_ok=True)
            studio = lead_demo.read_json(root / "run-delivery/studio.json")
            studio["defaultGroup"] = SYSTEM
            args.studio_output.write_text(
                lead_demo.annotate_studio(html_document(studio)), encoding="utf-8"
            )
    print(args.output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
