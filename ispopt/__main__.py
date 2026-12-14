import argparse
from pathlib import Path
import subprocess
import sys

from .lab import finish, initialize, step


def main():
    innovate = sys.argv[1:2] == ["innovate"]
    parser = argparse.ArgumentParser(
        prog="python3 -m ispopt innovate" if innovate else "python3 -m ispopt",
        description="自由源码探索"
        if innovate
        else "ISP 结构探索。使用 innovate --help 查看源码模式。",
    )
    sub = parser.add_subparsers(dest="action", required=True)
    for name, help_text in [
        ("run", "从基线跑到验收"),
        ("init", "冻结原版并运行等价候选"),
        ("step", "评估一轮结构"),
        ("finish", "锁定后独立验收"),
    ]:
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("--out", type=Path, required=True, help="实验目录")
        if name in ("init", "run"):
            if innovate:
                cmd.add_argument(
                    "--bits", type=int, default=10, help="输入输出位深，1..16"
                )
            cmd.add_argument("--threshold", type=int, default=12)
            cmd.add_argument("--max-error", type=int, default=60)
            cmd.add_argument("--max-mae", type=float, default=0.5)
            cmd.add_argument("--dataset", type=Path, help="包含输入和原输出的 NPZ")
            cmd.add_argument(
                "--reference", type=Path, help="可信、可独立编译的 C++ 原版头文件"
            )
            cmd.add_argument(
                "--area-tool", help="可信的面积评估命令，标准输入输出均为 JSON"
            )
        if name == "run":
            cmd.add_argument("--rounds", type=int, default=4)
        if name in ("step", "run"):
            group = cmd.add_mutually_exclusive_group(required=innovate)
            group.add_argument(
                "--planner", help="可信的 AI 规划命令，标准输入输出均为 JSON"
            )
            if name == "step":
                group.add_argument("--proposals", type=Path, help="AI 提案 JSON 文件")
    args = parser.parse_args(sys.argv[2:] if innovate else sys.argv[1:])
    if args.action == "run" and args.rounds < 1:
        parser.error("rounds 至少为 1")
    try:
        if innovate:
            from .innovation import dispatch

            return dispatch(args)
        if args.action in ("run", "init"):
            config = {
                k: vars(args)[k]
                for k in (
                    "threshold",
                    "max_error",
                    "max_mae",
                    "area_tool",
                    "dataset",
                    "reference",
                )
            }
            initialize(args.out, **config)
            print(f"原版复现完成，提案上下文 {args.out / 'brief.json'}")
        if args.action in ("step", "run"):
            for _ in range(getattr(args, "rounds", 1)):
                result = step(args.out, getattr(args, "proposals", None), args.planner)
                print(
                    f"{result['mode']} 评估 {result['evaluated']}，重复跳过 {result['skipped']}"
                )
                if not result["evaluated"] and not result.get("tests"):
                    break
        if args.action in ("finish", "run"):
            result = finish(args.out)
            print(
                f"锁定 {result['locked']}，保留 {result['chosen']}。{'、'.join(result['reasons'])}"
            )
        print(f"报告 {args.out / 'report.md'}")
    except (
        ValueError,
        TypeError,
        OSError,
        KeyError,
        subprocess.SubprocessError,
    ) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
