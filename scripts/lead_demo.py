"""Run an offline lead-research demonstration and publish its redacted HTML."""

import argparse
from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "examples/workflow/lead_demo_adapter.py"
GROUP = "single-01"
PRIVATE_MARKER = "LEAD_DEMO_PRIVATE_PROSE"
BRIEF = "Preserve the difference of two rounded sums, each before rounding in 0..63."
REFERENCE = "(y + 2) // 4 - (x + 2) // 4"
BINDINGS = {"x": "p[0]", "y": "p[1]"}
DOMAIN = {"x": [0, 63], "y": [0, 63]}
TRIAL = "n = y - x + ((x + 2) & 3)\nresult = trunc_div(n, 4)"
REPAIR = TRIAL + "\nif n < 0 and (n & 3) != 0:\n    result -= 1"

STUDIO_NOTICE = (
    "固定响应脚本与合成适配器演示。局部点域检验由工作流执行，工程代理成本由夹具预设。"
)
ROLE_ENV = {
    "lead": "ISPOPT_LEAD_PROVIDER_COMMAND",
    "reviewer": "ISPOPT_REVIEWER_PROVIDER_COMMAND",
    "engineering": "ISPOPT_PROVIDER_COMMAND",
}


def _test(parents, signals, alternative, purpose):
    return {
        "action": "test",
        "parents": parents,
        "node": "point",
        "bindings": BINDINGS,
        "signals": signals,
        "claim": {
            "variables": DOMAIN,
            "reference": REFERENCE,
            "alternative": alternative,
            "tolerance": 0,
        },
        "purpose": purpose,
    }


def _lead_response(round_number, index):
    if round_number == 1:
        actions = {
            1: _test(
                [],
                ["y-x"],
                "(y-x+2)//4",
                f"{PRIVATE_MARKER} Test a single rounded difference.",
            ),
            2: _test(
                ["r1a1"],
                ["y-x", "(x+2)&3"],
                "(y-x+((x+2)&3))//4",
                "Restore the rounding phase lost by keeping only the difference.",
            ),
            3: {
                "action": "review",
                "parents": ["r1a2"],
                "question": "Is the reconstructed value fully determined on the checked domain?",
            },
            5: {
                "action": "handoff",
                "parents": ["r1a2"],
                "principle": "Keep the difference and two bits of rounding phase.",
                "prediction": "Preserve both separate rounding decisions.",
                "risk": "Recombination may outweigh the savings.",
                "next_test": "Use a positive bias, then subtract the exact quotient offset.",
                "forecast": {"metric": "total_delta", "at_most": -20},
            },
        }
    else:
        actions = {
            1: {
                "action": "program",
                "parents": ["r1a2", "r1a4"],
                "target": {
                    "kind": "node",
                    "node": "point",
                    "bindings": BINDINGS,
                    "variables": DOMAIN,
                },
                "purpose": "Remove the positive bias and check C division at negative numerators.",
                "code": TRIAL,
                "tolerance": 0,
            },
            2: {
                "action": "program",
                "parents": ["r2a1"],
                "target": {
                    "kind": "node",
                    "node": "point",
                    "bindings": BINDINGS,
                    "variables": DOMAIN,
                },
                "purpose": "Correct nonintegral negative quotients and count both fixes and regressions.",
                "code": REPAIR,
                "tolerance": 0,
            },
            3: {
                "action": "review",
                "parents": ["r2a2"],
                "question": "Does the correction also change exact negative multiples of four?",
            },
            5: {
                "action": "handoff",
                "parents": ["r2a2"],
                "principle": "Correct the quotient only for a negative numerator with nonzero remainder.",
                "prediction": "Restore floor division over the whole declared local domain.",
                "risk": "The correction branch may cost more than a constant bias.",
                "next_test": "Compare the fixture development reading with the previous route.",
                "forecast": {"metric": "total_delta", "at_most": -30},
            },
        }
    return actions[index]


def _review_response(round_number):
    if round_number == 1:
        return {
            "action": "critique",
            "parents": ["r1a3"],
            "verdict": "endorse",
            "reason": "The point check supports reconstruction. It does not measure its cost.",
            "next_test": "Measure the total cost including the bias and reconstruction.",
        }
    return {
        "action": "critique",
        "parents": ["r2a3"],
        "verdict": "endorse",
        "reason": "A zero remainder bypasses correction. Local coverage does not prove whole-IP behavior.",
        "next_test": "Score the alternative and retain the independent acceptance check.",
    }


def _candidate_response(round_number):
    first = round_number == 1
    delta = -16 if first else -38
    body = (
        "return (p[1] - p[0] + ((p[0] + 2) & 3) + 64) / 4 - 16;"
        if first
        else "int n = p[1] - p[0] + ((p[0] + 2) & 3); return n / 4 - (n < 0 && n % 4 != 0);"
    )
    return {
        "candidates": [
            {
                "parent": "original",
                "hypothesis": "A fixed candidate exercises the synthetic engineering reading.",
                "design": {
                    "version": 1,
                    "structure_family": "arithmetic",
                    "affected_paths": [["point"]],
                    "expected_delta": {
                        "logic": delta,
                        "memory": None,
                        "traffic": None,
                        "total": delta,
                    },
                    "preserved_invariants": ["interface", "sample_exact"],
                    "falsifier": {
                        "metric": "total_delta",
                        "op": "ge",
                        "threshold": -10,
                    },
                },
                "graph": {
                    "version": 1,
                    "output": "point",
                    "nodes": [{"id": "point", "body": body}],
                },
            }
        ],
    }


def provider(root, role):
    if role == "engineering":
        assert not any(
            key.startswith(("ISPOPT_LEAD_", "ISPOPT_REVIEWER_")) for key in os.environ
        )
    else:
        prefix = f"ISPOPT_{role.upper()}_"
        assert all(
            key.startswith(prefix) for key in os.environ if key.startswith("ISPOPT_")
        )
    request = json.load(sys.stdin)
    with (root / "calls.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps({"role": role, "request": request}) + "\n")

    if (root / f"fail-{role}").exists():
        return 42
    json.dump(fixture_response(root, role, request), sys.stdout)
    return 0


def fixture_response(root, role, request):
    context = request["context"]
    round_number = context["round"]
    if role == "engineering":
        assert "phase" not in request and request["slots"] == 1
        response = _candidate_response(round_number)
    elif role == "reviewer":
        assert request["phase"] == "critique"
        response = _review_response(round_number)
    else:
        assert request["phase"] == "lead"
        lab = context["lab"]
        index = int(lab["nextId"].removeprefix(f"r{round_number}a"))
        if round_number == 2 and index == 1:
            assert _first_reading(context)["evaluation"]["cost"] == 84
            (feedback,) = lab["engineering"]
            assert feedback["candidate"] == "c001" and feedback["verdict"] == "missed"
            prior_ids = {record["id"] for record in lab["history"]}
            assert {"r1a2", "r1a4"} <= prior_ids
        if round_number == 2 and index == 2:
            assert lab["history"][-1]["evidence"]["status"] == "counterexample"
        if round_number == 2 and index == 3:
            result = lab["history"][-1]["evidence"]
            assert result["status"] == "supported"
            assert result["comparison"]["fixed"] > 0
            assert result["comparison"]["regressed"] == 0
        if (root / "abstain").exists():
            response = {
                "action": "abstain",
                "parents": [],
                "reason": "No supported route.",
            }
        elif index == 2 and (root / "invalid-handoff").exists():
            response = {
                "action": "handoff",
                "parents": ["r1a1"],
                "principle": "Unjustified handoff.",
                "prediction": "No supporting check.",
                "risk": "The referenced test refuted the proposed route.",
                "next_test": "Do not dispatch.",
            }
        else:
            response = _lead_response(round_number, index)
    return response


def create_fixture(root):
    owner = root / "owner"
    owner.mkdir()
    shutil.copyfile(ADAPTER, owner / "adapter.py")
    assets = {}
    for role in (
        "original",
        "iq",
        "train",
        "development",
        "holdout",
        "quality",
        "area_tool",
    ):
        filename = f"{role}.txt"
        assets[role] = filename
        contents = "LEAD_SYNTHETIC_AUDIT" if role == "holdout" else role
        (owner / filename).write_text(contents, encoding="utf-8")
    project = owner / "project.json"
    project.write_text(
        json.dumps(
            {
                "version": 1,
                "mode": "single",
                "intent": "smoke",
                "adapter": "trusted:adapter.py:create",
                "assets": assets,
                "strategy": "research",
                "budget": {"rounds": 2, "batch": 1, "repeats": 1},
                "selection": "exact-preferred",
                "leadResearch": {
                    "version": 1,
                    "brief": BRIEF,
                    "maxActionsPerRound": 6,
                    "lead": "local",
                    "reviewer": "local",
                },
            }
        ),
        encoding="utf-8",
    )
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("ISPOPT_")
    }
    for role, key in ROLE_ENV.items():
        env[key] = json.dumps(
            [sys.executable, str(Path(__file__).resolve()), "--role", role, str(root)]
        )
    return project, env


def cli(env, *args, returncode=0, output_json=True):
    result = subprocess.run(
        [sys.executable, "-m", "ispopt.workflow", *map(str, args)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != returncode:
        raise RuntimeError(
            f"{args[0]} exited {result.returncode}: {result.stderr or result.stdout}"
        )
    output = result.stdout or result.stderr
    return json.loads(output) if output_json else output


def prepare(root, project, env):
    return cli(
        env,
        "prepare",
        root / "run",
        project,
        "--provider",
        "local",
        "--trust-local-adapter",
        "--isolation",
        "process",
    )


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def calls(root):
    return [
        json.loads(line)
        for line in (root / "calls.jsonl").read_text(encoding="utf-8").splitlines()
    ]


def verify(root, env, result):
    delivery = root / "run-delivery"
    digest = sha256((delivery / "SHA256SUMS").read_bytes()).hexdigest()
    if result["execution"] != "delivered" or result["sha256sums_sha256"] != digest:
        raise ValueError("delivery checksum does not match the managed result")
    verification = cli(env, "verify", delivery, "--expected-sha256", digest)
    if not verification["passed"]:
        raise ValueError(verification["errors"])
    return verification


def second_round_context(entries):
    return next(
        item["request"]["context"]
        for item in entries
        if item["role"] == "lead" and item["request"]["context"]["round"] == 2
    )


def _first_reading(round_context):
    return next(
        row for row in round_context["development"]["history"] if row["id"] == "c001"
    )


def render(root, env, verification):
    run = root / "run"
    rounds = cli(env, "study", run, "--private")["groups"][GROUP]["leadResearch"]
    second_round = second_round_context(calls(root))
    (outcome,) = second_round["lab"]["engineering"]
    records = {row["id"]: row for turn in rounds for row in turn["records"]}
    loss = records["r1a1"]["evidence"]["representation"]
    repair = records["r1a2"]["evidence"]["representation"]
    witness = loss["witness"]
    left, right = (witness[side] for side in ("left", "right"))

    def pair(row):
        return f"({row['inputs']['x']}, {row['inputs']['y']})"

    trial = records["r2a1"]["evidence"]
    revision = records["r2a2"]["evidence"]
    trial_code = escape(records["r2a1"]["proposal"]["code"])
    revision_code = escape(records["r2a2"]["proposal"]["code"])
    comparison = revision["comparison"]
    wrong = trial["witness"]
    measured_cost = _first_reading(second_round)["evaluation"]["cost"]
    planned_saving = -outcome["forecast"]["at_most"]
    actual_saving = -outcome["actual"]
    (verified_group,) = verification["groups"]
    baseline_cost = verified_group["baseline_cost"]
    final_cost = verified_group["effective_cost"]
    retained = escape(verified_group["retained"])
    (next_outcome,) = rounds[1]["engineering"]
    next_bound = -next_outcome["forecast"]["at_most"]
    next_saving = -next_outcome["actual"]
    roles = {"lead": "主研", "reviewer": "独立评审"}
    actions = {
        "test": "数学检验",
        "program": "程序实验",
        "review": "请求评审",
        "critique": "评审意见",
        "handoff": "提交工程试验",
    }
    verdicts = {
        "counterexample": "发现反例",
        "supported": "在检验范围内获得支持",
        "review_requested": "已请求评审",
        "endorse": "评审支持",
        "handed_off": "已交接",
    }
    rows = []
    for row in records.values():
        proposal = row["proposal"]
        links = " ".join(
            f'<a href="#{escape(parent)}">{escape(parent)}</a>'
            for parent in proposal["parents"]
        )
        verdict = proposal.get("verdict", row["evidence"]["status"])
        rows.append(
            f'<tr id="{escape(row["id"])}"><th scope="row"><code>{escape(row["id"])}</code></th>'
            f"<td>{roles.get(row['role'], '角色未记录')}</td>"
            f"<td>{actions.get(proposal['action'], '行动未记录')}</td>"
            f"<td>{verdicts.get(verdict, '结果未记录')}</td><td>{links}</td></tr>"
        )
    lines = "\n".join(rows)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>主导研究闭环演示</title>
<style>
:root {{color-scheme:light;--ink:#172d23;--dim:#476052;--rule:#cfdbd0;--green:#286144}}
* {{box-sizing:border-box}}
body {{margin:0;background:#f3f5ee;color:var(--ink);font:1rem/1.6 system-ui,sans-serif}}
main {{max-width:70rem;padding:clamp(1rem,4vw,3rem);margin:auto}}
header {{border-bottom:1px solid var(--rule);padding-bottom:1.2rem}}
h1 {{font-size:clamp(2rem,5vw,3.8rem);line-height:1.06;margin:.5rem 0}}
h2 {{font-size:1.12rem;margin:0 0 .3rem}}
p {{margin:.35rem 0;color:var(--dim)}}
.reading {{font-size:clamp(1.4rem,4vw,2.25rem);font-weight:700;color:var(--ink)}}
.cards {{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,15rem),1fr));gap:1rem;margin:1.5rem 0}}
article {{padding:1rem 1.2rem;background:#fff;border:1px solid var(--rule);border-radius:.7rem}}
.records {{overflow:auto}}
table {{width:100%;border-collapse:collapse;text-align:left}}
caption {{text-align:left;font-weight:700;font-size:1.25rem;margin-bottom:.5rem}}
th,td {{padding:.5rem .6rem;border-bottom:1px solid var(--rule);white-space:nowrap}}
a {{color:var(--green);text-underline-offset:.18rem}}
tr:target {{background:#ddeddf}}
code {{font-size:.9em}}
pre {{padding:1rem;background:#edf4ec;white-space:pre-wrap;overflow-wrap:anywhere}}
article {{min-width:0}}
.case {{margin:1rem 0}}
.case .reading {{font-size:1.35rem}}
</style>
</head>
<body><main>
<header><h1>两路分别舍入后求差，能否只算一次？</h1>
<p>输入 x、y 各取 0 到 63 的整数。需保持的原版输出为 ⌊(y + 2) / 4⌋ − ⌊(x + 2) / 4⌋。目标是减少跨级传输，同时保留定点舍入结果。</p>
<p>{STUDIO_NOTICE}</p>
</header>
<section class="cards" aria-label="研究和验证结果">
<article><h2>反例驱动修正</h2>
<p class="reading">相同差值 {witness["signals"][0]}，输出相差 {right["reference"] - left["reference"]}</p>
<p>输入 {pair(left)} 和 {pair(right)} 的正确结果分别为 {left["reference"]} 和 {right["reference"]}。<a href="#r1a1">只传差值</a>会丢失舍入信息。<a href="#r1a2">补传 (x + 2) 的低两位</a>后，{repair["checked"]} 个输入对的误差下界降至 {repair["minimum_worst_error"]}。</p></article>
<article><h2>独立审查</h2><p class="reading">两次审查</p>
<p>本演示的独立审查由预写脚本提供。<a href="#r1a4">首轮审查</a>要求测量重构中的偏置开销。<a href="#r2a4">第二轮审查</a>确认负数整除时无需减一，仍须验证实际实现。</p></article>
<article><h2>工程读数进入下一轮</h2><p class="reading">{baseline_cost} → {measured_cost} → {final_cost}</p>
<p>两轮候选的实际父图都是原版，各自与原版代理成本 {baseline_cost} 比较。<a href="#r1a5">首轮交接</a>预计代理成本至少下降 {planned_saving}，候选 c001 实际下降 {actual_saving}，未达预期。第二轮收到这个差值后，<a href="#r2a1">试验取消正偏置</a>，预计至少下降 {next_bound}，实际下降 {next_saving}。交付校验通过，保留 {retained}。</p></article>
</section>
<article class="case">
<h2>第二轮程序实验 · 用原始 C 返回式逐点核对</h2>
<p>令 x + 2 = 4q + r。两个商中的 q 抵消，于是输出为 ⌊n / 4⌋，其中 n = y − x + r。第一版用正偏置 64 避免负数除法，再从商中减去 16。去掉这两步后，C 整数除法向零截断，负数非整除时所得的商偏大 1。</p>
<div class="cards"><div><h2><a href="#r2a1">移除偏置</a></h2>
<pre><code>{trial_code}</code></pre>
<p class="reading">{trial["violating_rows"]} 个输入对超差</p>
<p>例如 {pair(wrong)}，原版得到 {wrong["reference"]}，试验得到 {wrong["alternative"]}，绝对误差 {wrong["error"]}。</p></div>
<div><h2><a href="#r2a2">仅修正负数非整除</a></h2>
<pre><code>{revision_code}</code></pre>
<p class="reading">修复 {comparison["fixed"]} 处，新增 {comparison["regressed"]} 处</p>
<p>同一组 {revision["checked"]} 个输入对，容差 0，仍超差 {comparison["still_failing"]} 处。该结论仅覆盖固定公开夹具中这个节点的声明域。</p></div></div>
</article>
<div class="records"><table>
<caption>研究动作与引用</caption>
<thead><tr><th scope="col">记录</th><th scope="col">角色</th><th scope="col">动作</th><th scope="col">结果</th><th scope="col">引用</th></tr></thead>
<tbody>{lines}</tbody></table></div>
</main></body></html>
"""


def annotate_studio(source):
    anchor = '<p id="research-context"></p>'
    if source.count(anchor) != 1:
        raise ValueError("synthetic Studio notice needs exactly one research section")
    return source.replace(anchor, f"{anchor}<p>{STUDIO_NOTICE}</p>", 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output", type=Path, help="output HTML path (or provider fixture directory)"
    )
    parser.add_argument(
        "--studio-output",
        type=Path,
        help="also publish the verified delivery's Studio HTML with a synthetic fixture notice",
    )
    parser.add_argument("--role", choices=ROLE_ENV, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.role is not None:
        return provider(args.output, args.role)
    with TemporaryDirectory(prefix="lead-research-demo-") as directory:
        root = Path(directory).resolve()
        project, env = create_fixture(root)
        prepare(root, project, env)
        result = cli(env, "auto", root / "run")
        verification = verify(root, env, result)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(render(root, env, verification), encoding="utf-8")
        if args.studio_output:
            args.studio_output.parent.mkdir(parents=True, exist_ok=True)
            studio = (root / "run-delivery/studio.html").read_text(encoding="utf-8")
            args.studio_output.write_text(annotate_studio(studio), encoding="utf-8")
    print(args.output.resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
