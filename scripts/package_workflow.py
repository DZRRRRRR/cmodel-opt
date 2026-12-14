"""Build the portable workflow bundle from an explicit list of reviewed inputs."""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
FILES = {
    "": "requirements.txt",
    "benchmark": "__init__.py resource.py",
    "benchmark/matf": (
        "__init__.py __main__.py README.md cli.py evaluate.py frozen.json "
        "original.c pipeline.py scenes.py verify.py"
    ),
    "benchmark/matf_arch": (
        "__init__.py __main__.py README.md cli.py frozen.json graph.py original.json "
        "original.py quality.py resource.md resource.py resource_test.py"
    ),
    "benchmark/explore_ab": "__init__.py planner_b.py planner_c.py",
    "benchmark/explore_ab/review": (
        "B-system-mechanism.md planner-b.md planner-c.md "
        "preregistration.md preregistration-C.md"
    ),
    "benchmark/results/explore_ab": "report.md",
    "docs": (
        "area-interface.md exploration-loop.md exploration-strategy.md industrial-review-astra.md "
        "studio.md workflow.md workflow-adapter.md"
    ),
    "docs/diagrams": (
        "exploration-architecture.mmd exploration-architecture.svg "
        "exploration-flow.mmd exploration-flow.svg"
    ),
    "docs/studio": (
        "acceptance.md engineering-review.md evolution.schema.json review.schema.json index.html "
        "preview.png quality.png"
    ),
    "examples/workflow": (
        "adapter.py area.py comparison.json dev.json fake_provider.py holdout.py "
        "iq.json matf-arch.json original.c project.json quality.json smoke.sh studio-smoke.sh train.json"
    ),
    "ispopt": (
        "__init__.py evaluation.py intcode.py kernel.py lab.py planner.py "
        "reference.h source_task.py"
    ),
    "ispopt/explore": (
        "__init__.py __main__.py INTERFACE.md cli.py decode.py engine.py "
        "matf.py planner.py provider.py report.py"
    ),
    "ispopt/studio": "__init__.py __main__.py data.py evolution.py review.py watch.py",
    "ispopt/studio/web": (
        "app.js assets.json index.html quality-input.js quality-math.js "
        "quality-viewer.js quality.css styles.css"
    ),
    "ispopt/workflow": (
        "__init__.py __main__.py CONTRACT.md acceptance.py area.py cli.py experiment.py "
        "project.py review.py"
    ),
    "tests": (
        "studio_quality_input.test.js studio_quality_math.test.js "
        "test_explore_cli.py test_explore_engine.py test_explore_matf_feedback.py "
        "test_explore_planner.py test_explore_planner_b.py test_explore_planner_c.py "
        "test_explore_provider.py test_explore_report.py test_studio_data.py "
        "test_studio_watch.py test_workflow.py test_workflow_adapter.py test_workflow_area.py "
        "test_workflow_portability.py test_workflow_review.py"
    ),
}
SENSITIVE = re.compile(
    rb"/(?:Users|home|private/var/folders)/|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    rb"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    rb"|sk-(?:proj-)?[A-Za-z0-9_-]{28,}|AKIA[A-Z0-9]{16}"
)
HISTORICAL_LINK = (
    " [历史 MATF 全架构对照](../benchmark/results/matf_arch/report.md)".encode("utf-8")
)
BUNDLE_README = """# ISP 优化工作流

在解压后的 ispopt-workflow 目录中使用 macOS 或 Linux、Python 3.10+ 和支持
C++17 的 Clang。自带的交互示例可以直接在浏览器离线打开，无需 Python 或联网。
[MATF 交互示例](docs/studio/index.html) · [工作台使用说明](docs/studio.md)

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
bash examples/workflow/smoke.sh .runs/workflow/single
bash examples/workflow/studio-smoke.sh .runs/workflow/paired
python3 -m ispopt.workflow report .runs/workflow/paired --format markdown
python3 -m ispopt.workflow init .runs/workflow/matf examples/workflow/matf-arch.json
python3 -m ispopt.workflow status .runs/workflow/matf
```

离线示例使用固定本地提案，经真实编译、锁定和独立留出，无需外部 API。
用浏览器打开 **.runs/workflow/paired-studio.html**，或在工作台导入
**.runs/workflow/paired-studio.json**。归档视图的历史留出图已嵌入静态页面。
在另一台机器生成和导入自己的实验结果仅需要该次实验目录。
把项目清单和适配器替换成自己的模块后，可切换模型提供器和优化目标。

运行中也可用 **python3 -m ispopt.studio.watch .runs/workflow/paired** 启动本机只读
工作台，打开命令打印的网址查看保存后的账本变化。

- [完整流程与 MATF 清单](docs/workflow.md)
- [模块接入与适配器契约](docs/workflow-adapter.md)
- [可选面积工具接口与可运行示例](docs/area-interface.md)
- [A、B、C 对照报告](benchmark/results/explore_ab/report.md)
- [工作台截图](docs/studio/preview.png)
- [专家画质工具截图](docs/studio/quality.png)
- [方案演化 JSON Schema](docs/studio/evolution.schema.json)
- [工程审查 JSON Schema](docs/studio/review.schema.json)
- [工业化审查](docs/industrial-review-astra.md) · [工作台工程审查](docs/studio/engineering-review.md)
- [工作台验收](docs/studio/acceptance.md)

评审文档同时记录现状和待实现项。Node.js 可运行包内离线画质测试。

```sh
node --test tests/studio_quality_math.test.js tests/studio_quality_input.test.js
```

A、B、C 工作台是已经脱敏的静态样例。新实验使用 **ispopt.workflow**。
MATF 原版、评测实现与冻结清单用于复查和建立新实验。历史对照的完整重跑需要
独立保管的实验归档、环境和私有留出种子。
"""


def members():
    yield "README.md", BUNDLE_README.encode("utf-8")
    for folder, filenames in FILES.items():
        for filename in filenames.split():
            relative = Path(folder, filename)
            source = ROOT / relative
            if source.resolve() != source or not source.is_file():
                raise ValueError(f"expected a regular release input: {relative}")
            content = source.read_bytes()
            if relative.suffix != ".png" and SENSITIVE.search(content):
                raise ValueError(f"sensitive pattern in release input: {relative}")
            if relative == Path("docs/exploration-loop.md"):
                content = content.replace(HISTORICAL_LINK, b"")
            yield relative.as_posix(), content


def build(output):
    output.parent.mkdir(parents=True, exist_ok=True)
    checksum = output.with_suffix(output.suffix + ".sha256")
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        pending = Path(temporary) / output.name
        with ZipFile(pending, "w", compression=ZIP_DEFLATED, compresslevel=9) as bundle:
            for name, content in sorted(members()):
                info = ZipInfo("ispopt-workflow/" + name)
                info.compress_type = ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                bundle.writestr(info, content, compresslevel=9)
        digest = sha256(pending.read_bytes()).hexdigest()
        pending_checksum = pending.with_suffix(checksum.suffix)
        pending_checksum.write_text(f"{digest}  {output.name}\n", encoding="ascii")
        pending.replace(output)
        pending_checksum.replace(checksum)
    return checksum


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist/ispopt-workflow.zip")
    args = parser.parse_args()
    if args.output.suffix != ".zip":
        parser.error("--output must end in .zip")
    try:
        checksum = build(args.output)
    except (OSError, ValueError) as error:
        parser.exit(2, f"package_workflow: {error}\n")
    print(args.output)
    print(checksum)


if __name__ == "__main__":
    main()
