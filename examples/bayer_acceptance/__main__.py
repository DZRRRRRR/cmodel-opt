"""Local tools for a Bayer research brief, predictor wiring and final acceptance."""

import argparse
from contextlib import ExitStack
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import sys

_HERE = Path(__file__).resolve().parent


def _json(data):
    return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def _brief(args):
    from .gate import read_json, validate_task

    task, policy = read_json(args.task), read_json(args.quality)
    validate_task(task, policy)
    rgb = policy["mode"] == "rgb"
    title = "Bayer 去马赛克" if rgb else "Bayer 绿色通道插值"
    channels = (
        "RGB 联合及 R、G、B 各通道"
        if rgb and policy["require_channel_psnr"]
        else ("RGB 联合" if rgb else "G 平面")
    )
    labels = {
        "false_color": "中性边缘伪色",
        "zipper": "水平、垂直和斜向拉链纹"
        if policy.get("diagonal_edges")
        else "水平和垂直切向拉链纹",
        "texture": "纹理细节偏差",
        "cfa_site": "各 CFA 实采相位偏差",
        "border": "边界偏差",
    }
    limits = "、".join(
        f"{label} {policy[group]['p99_limit_10bit']}/{policy[group]['max_limit_10bit']}"
        for group, label in labels.items()
        if rgb or group != "false_color"
    )
    scenes = "、".join(task["required_scenes"])
    scene_rule = f"两个集合分别覆盖 {scenes}。" if scenes else ""
    profiles = task.get("tradeoff", {}).get("profiles", [])
    tradeoff = ""
    if profiles:
        tiers = "。".join(
            f"{tier['id']} 档 PSNR > {tier['psnr_gt_db']} dB，降幅至少 {tier['min_saving_pct']}%，"
            f"排序扣 {tier['reserve_pp']} 个百分点，"
            + ("已预授权" if tier["authorized"] else "仅供探索，未授权放宽")
            for tier in profiles
        )
        tradeoff = (
            "保留严格版并探索面积与画质的帕累托前沿。每次测量前在候选图声明 profile，默认 strict。"
            f"{tiers}。放宽仅限 PSNR，所有专项和原 IP 检查均不可抵消。"
            "预算允许时分别寻找严格线下的最省面积方案、达标所需画质让步最小的方案和高收益方案。"
            "对临界方案用同一批开发场景局部修复或比较，优先消除最差帧失真，禁止事后修改档位。"
        )
    text = (
        f"优化 {title}。相对原版，在相同工具版本、IP 范围、依赖和约束下，"
        f"公司 CModel 工具预测面积降低至少 {task['target_reduction_pct']}%。"
        "保留接口、IQ 语义、吞吐和已约定的时序与存储边界。保持原版、可编辑范围、测量工具和验收规则冻结。"
        f"按相同 RAW{task.get('raw_bit_depth', policy['bit_depth'])}、IQ、排列和有效区与原版"
        f" {policy['bit_depth']} 位线性输出比较。每帧{channels} PSNR 严格 > {policy['psnr_gt_db']} dB。"
        f"专项按 10 位等效码值检查最差帧，P99/峰值上限为{limits}。"
        f"每项累计至少覆盖 {policy['min_support']} 个有效位置。"
        f"开发和独立验收分别至少 {task['min_development_frames']}、{task['min_audit_frames']} 帧，"
        f"均覆盖 {'、'.join(task['required_patterns'])}。{scene_rule}"
        "先保留逐位一致的改进，再探索受控近似。先还原原版的方向判别、估计和重建原理，"
        "为同一瓶颈提出至少两种不同机制，在共同输入域预先给出可区分的数值预测，"
        "用斜线、细纹、暗部与边界反例证伪。允许重构方向选择、插值核和行缓存，"
        f"列出节省和新增的代价，针对开发失败修正。所有原有 IP 检查继续生效。{tradeoff}"
        "仅对锁定版本进行一次独立验收，失败保留原版。分开报告锁定降幅和最终保留降幅，"
        "不得宣称已取得物理布局布线收益。"
    )
    if not args.project_fragment:
        print(text)
        return 0
    from ispopt.workflow.lead import policy_card

    research = {
        "version": 2,
        "depth": "deep",
        "policy": "adaptive",
        "lead": "openai-compatible",
        "reviewer": "openai-compatible",
        "maxActionsPerRound": 16,
        "developmentProbes": False,
        "developmentInterventions": False,
        "brief": text,
    }
    policy_card(research)
    print(
        _json(
            {
                "mode": "single",
                "strategy": "research",
                "selection": "cheapest",
                "leadResearch": research,
            }
        ),
        end="",
    )
    return 0


def _decision(passed, fixture, allow_fixture):
    if fixture and not allow_fixture:
        print(
            "演示预测只用于接线。验证演示时可显式使用 --allow-fixture。",
            file=sys.stderr,
        )
        return 3
    return 0 if passed else 1


def _predict(args):
    from .predictor import Predictor, compare

    try:
        target = Decimal(args.target_pct)
    except InvalidOperation:
        raise ValueError("invalid target percentage") from None
    if not target.is_finite() or not 0 < target < 100:
        raise ValueError("target percentage must be between 0 and 100")
    tool = Predictor(args.config)
    base, candidate = tool.measure(args.baseline), tool.measure(args.candidate)
    if base["cmodel_sha256"] == candidate["cmodel_sha256"] and (
        Decimal(base["value_decimal"]) != Decimal(candidate["value_decimal"])
    ):
        raise ValueError("predictor is not repeatable on identical CModel input")
    comparison = compare(base, candidate, target)
    fixture = base["fixture"]
    print(
        _json(
            {
                "stage": "predictor_preflight",
                "fixture": fixture,
                "scope": "fixture" if fixture else "cmodel_prediction",
                "area": comparison,
                "baseline_area": base,
                "candidate_area": candidate,
            }
        ),
        end="",
    )
    return _decision(comparison["passed"], fixture, args.allow_fixture)


def _outputs(files, protected=()):
    """Write private results only into new files, never into the sealed evidence."""
    paths = [path.resolve() for path, _ in files]
    if len(set(paths)) != len(paths) or any(
        path.is_relative_to(root.resolve()) for root in protected for path in paths
    ):
        raise ValueError("use distinct destinations outside the workflow and delivery")
    if any(path.exists() or path.is_symlink() for path, _ in files):
        raise ValueError("output exists, choose a new filename")
    created = []
    try:
        with ExitStack() as stack:
            for path, content in files:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                created.append(path)
                stream = stack.enter_context(os.fdopen(fd, "w", encoding="utf-8"))
                stream.write(content)
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def _images(args):
    from .precheck import image_precheck

    result = image_precheck(args.pairs, args.task, args.quality)
    if args.json:
        _outputs([(args.json, _json(result))])
    quality = result["quality"]
    print(
        _json(
            {
                "stage": result["stage"],
                "quality_passed": quality["passes"],
                "frames": quality["count"],
                "metrics": quality["metrics"],
                "failures": quality["failures"],
            }
        ),
        end="",
    )
    return 0 if quality["passes"] else 1


def _frontier(args):
    from .report import development_frontier

    run = args.run.resolve()
    result = development_frontier(run, args.group)
    if args.json:
        _outputs(
            [(args.json, _json(result))], (run, run.with_name(run.name + "-delivery"))
        )
    print(_json(result), end="")
    return 0


def _report(args):
    from .report import from_run
    from .view import render_html

    run = args.run.resolve()
    delivery = args.delivery or run.with_name(run.name + "-delivery")
    result = from_run(
        run, args.group, delivery=delivery, expected_sha256=args.expected_sha256
    )
    if result["fixture"] and not args.allow_fixture:
        return _decision(result["target_met"], True, False)
    outputs = []
    if args.json:
        outputs.append((args.json, _json(result)))
    if args.html:
        outputs.append((args.html, render_html(result)))
    _outputs(outputs, (run, delivery))
    summary = {
        key: result[key]
        for key in (
            "scope",
            "fixture",
            "decision",
            "target_met",
            "approval_met",
            "strict_quality_passed",
            "active_profile",
            "ranking_cost",
            "locked_id",
            "retained_id",
            "area",
            "retained_saving_pct",
            "audit_passed",
            "ip_checks_passed",
            "report_sha256",
        )
    }
    summary["quality_passed"] = result["quality"]["passes"]
    summary["worst_psnr"] = result["quality"]["metrics"]["psnr"]
    summary["representatives"] = {
        k: result["portfolio"][k]
        for k in (
            "strict_best_id",
            "target_best_quality_id",
            "max_saving_id",
            "frontier_ids",
        )
    }
    print(_json(summary), end="")
    passed = result["approval_met"] if args.accept_authorized else result["target_met"]
    return _decision(passed, result["fixture"], args.allow_fixture)


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="command", required=True)
    brief = actions.add_parser(
        "brief", help="print a research brief from the frozen task and quality limits"
    )
    brief.add_argument("--quality", type=Path, default=_HERE / "quality.json")
    brief.add_argument("--task", type=Path, default=_HERE / "task.json")
    brief.add_argument(
        "--project-fragment",
        action="store_true",
        help="emit a Workflow 4.1 JSON fragment",
    )
    brief.set_defaults(action=_brief)
    predict = actions.add_parser("predict", help="compare two CModel predictions only")
    predict.add_argument("--config", type=Path, required=True)
    predict.add_argument("--baseline", type=Path, required=True)
    predict.add_argument("--candidate", type=Path, required=True)
    predict.add_argument("--target-pct", default="34")
    predict.set_defaults(action=_predict)
    images = actions.add_parser(
        "check-images", help="check paired development images without a predictor"
    )
    images.add_argument("--pairs", type=Path, required=True)
    images.add_argument("--task", type=Path, default=_HERE / "task.json")
    images.add_argument("--quality", type=Path, default=_HERE / "quality.json")
    images.add_argument(
        "--json", type=Path, help="new file for detailed development measurements"
    )
    images.set_defaults(action=_images)
    frontier = actions.add_parser(
        "frontier", help="compare development options without opening holdout"
    )
    frontier.add_argument("run", type=Path)
    frontier.add_argument("--group", default="single-01")
    frontier.add_argument(
        "--json", type=Path, help="new file for the development-only comparison"
    )
    frontier.set_defaults(action=_frontier)
    report = actions.add_parser(
        "report", help="verify a completed auto run and export the private acceptance"
    )
    report.add_argument("run", type=Path)
    report.add_argument("--group", default="single-01")
    report.add_argument("--delivery", type=Path)
    report.add_argument(
        "--accept-authorized",
        action="store_true",
        help="accept a preauthorized tier for the exit status only",
    )
    report.add_argument(
        "--expected-sha256", help="trusted digest of the Workflow delivery SHA256SUMS"
    )
    report.add_argument("--json", type=Path, help="new file for local audit evidence")
    report.add_argument(
        "--html", type=Path, help="new file for the offline IQ review page"
    )
    report.set_defaults(action=_report)
    for action in (predict, report):
        action.add_argument(
            "--allow-fixture",
            action="store_true",
            help="allow synthetic checks for wiring tests",
        )
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        return args.action(args)
    except OSError as error:
        print(
            f"无法读写本机输入或输出文件（{error.__class__.__name__}）。",
            file=sys.stderr,
        )
    except (ValueError, OverflowError) as error:
        print(f"验收输入或证据无效，{error}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
