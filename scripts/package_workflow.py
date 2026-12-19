"""Build the portable workflow bundle from an explicit list of reviewed inputs."""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
VERIFIED_SAMPLE = "examples/workflow/verified-delivery"
VERIFIED_SAMPLE_SHA256 = (
    "cdf4190d7e35cf7800e33cf26bc8a56415891b822f1e28d36110432696b7b5dd"
)
VERIFIED_SAMPLE_FILES = (
    "SHA256SUMS delivery.json nodes.json report.md studio.html studio.json "
    "summary.json task-card.json task-card.md"
)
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
        "algorithm-research.md area-interface.md autonomous-workflow.md autonomy-comparison.md autonomy-validation.md "
        "exploration-loop.md exploration-strategy.md industrial-acceptance.md "
        "industrial-review-astra.md hypothesis.md ip-research.md lead-research.md research-v4.md isolation.md learning.md operations.md "
        "production-workflow.md promotion.md semantics.md studio.md verification.md workflow.md workflow-4.1.md workflow-adapter.md"
    ),
    "docs/contracts": "delivery-v2.schema.json nodes-v1.schema.json",
    "docs/diagrams": (
        "algorithm-research.mmd algorithm-research.svg lead-research.mmd lead-research.svg "
        "research-v4.mmd research-v4.svg research-v4-architecture.mmd research-v4-architecture.svg "
        "research-evidence-loop.mmd research-evidence-loop.svg "
        "exploration-architecture.mmd exploration-architecture.svg "
        "exploration-flow.mmd exploration-flow.svg ip-research.mmd ip-research.svg"
    ),
    "docs/studio": (
        "acceptance.md engineering-review.md evolution.schema.json review.schema.json index.html "
        "lead-research.html lead-demo.html research-v4.html research-v4-studio.html research-deep.html prestudy.html workflow-v2.html autonomy.png preview.png quality.png"
    ),
    "examples/workflow": (
        "adapter.py adaptive_provider.py area.py auto-smoke.sh comparison.json dev.json "
        "lead_demo_adapter.py matf-lead-research.json matf-research-v4.json matf-research-deep.json research-cycle.json fake_provider.py holdout.py iq.json matf-arch.json matf-autonomous.json matf-deep-research.json "
        "matf-prestudy.json matf-research.json original.c "
        "operator-knowledge.json project.json promotion-matrix.json quality.json sample_identity.py "
        "smoke.sh studio-smoke.sh train.json"
    ),
    "examples/workflow/research": "graph.json objective.json trace.json",
    VERIFIED_SAMPLE: VERIFIED_SAMPLE_FILES,
    "ispopt": (
        "__init__.py evaluation.py intcode.py kernel.py lab.py planner.py "
        "reference.h source_task.py"
    ),
    "ispopt/explore": (
        "__init__.py __main__.py INTERFACE.md cli.py decode.py engine.py "
        "matf.py planner.py provider.py report.py"
    ),
    "ispopt/studio": "__init__.py __main__.py data.py evolution.py research.py review.py watch.py",
    "ispopt/studio/web": (
        "app.js assets.json index.html quality-input.js quality-math.js "
        "quality-viewer.js quality.css research.css research.js run-evidence.css run-evidence.js styles.css"
    ),
    "ispopt/workflow": (
        "__init__.py __main__.py CONTRACT.md acceptance.py area.py assurance.py autonomous.py cli.py "
        "experiment.py guidance.py hypothesis.py learning.py model_context.py operations.py project.py promotion.py provenance.py "
        "science.py science_worker.py intervention.py attribution.py development_panel.py research_depth.py research_lineage.py "
        "research_memory.py research_review.py strategy_comparison.py strategy_replay.py evolution.py campaign.py cycle.py "
        "lead.py lead_evidence.py lab_probe.py lab_program.py lab_experiment.py challenges.py distinguish.py foundation.py inquiry.py investigation.py investigation_evidence.py oracle.py research_agenda.py research_notebook.py "
        "contrasts.py factorial.py information.py parameter_flow.py research.py research_cli.py source_math.py state_codes.py "
        "prestudy.py review.py runtime.py semantics.py study_evidence.py theory.py theory_check.py "
        "verification.py worker.py worker_entry.py"
    ),
    "scripts": "check_workflow_release.py package_workflow.py lead_demo.py research_v4_demo.py verify_qualification_cycle.py",
    "tests": (
        "studio_quality_input.test.js studio_quality_math.test.js studio_research.test.js "
        "test_explore_cli.py test_explore_engine.py test_explore_matf_feedback.py "
        "test_explore_planner.py test_explore_planner_b.py test_explore_planner_c.py "
        "test_explore_provider.py test_explore_report.py test_package_workflow.py "
        "test_studio_autonomy.py test_studio_data.py test_studio_evidence.py test_studio_watch.py "
        "test_studio_research.py test_matf_research_trace.py test_workflow_contrasts.py "
        "test_workflow_information.py test_workflow_parameter_flow.py test_workflow_source_math.py test_workflow_state_codes.py "
        "test_workflow_research.py test_workflow_research_cli.py test_workflow_research_replay.py "
        "test_workflow_factorial.py test_workflow_research_delivery.py "
        "test_workflow_challenges.py test_workflow_inquiry.py test_workflow_research_agenda.py "
        "test_workflow.py test_workflow_adapter.py test_workflow_area.py test_workflow_autonomous.py "
        "test_workflow_assurance.py test_workflow_guidance.py test_workflow_hypothesis.py "
        "test_workflow_isolated_delivery.py test_workflow_learning.py test_workflow_model_context.py "
        "test_workflow_operations.py test_workflow_portability.py "
        "test_workflow_promotion.py test_workflow_provenance.py test_workflow_review.py "
        "test_workflow_runtime.py test_workflow_sample_identity.py test_workflow_semantics.py "
        "test_workflow_prestudy.py test_workflow_prestudy_delivery.py test_workflow_study_evidence.py "
        "test_workflow_theory.py test_workflow_theory_check.py "
        "test_workflow_science.py test_workflow_intervention.py test_workflow_attribution.py test_workflow_lead_comparison.py "
        "test_workflow_evolution.py test_workflow_campaign.py test_workflow_research_v4_demo.py "
        "test_workflow_cycle_positive.py test_workflow_development_panel.py test_workflow_panel_integration.py "
        "test_workflow_pilot_roles.py test_workflow_research_depth.py test_workflow_research_lineage.py "
        "test_workflow_research_memory.py test_workflow_research_review.py test_workflow_strategy_comparison.py "
        "test_workflow_lead.py test_workflow_lead_delivery.py test_workflow_lab_probe.py "
        "test_workflow_lab_program.py test_workflow_lab_experiment.py test_workflow_offline.py "
        "test_workflow_deep_delivery.py test_workflow_distinguish.py test_workflow_foundation.py test_workflow_investigation.py "
        "test_workflow_investigation_evidence.py test_workflow_oracle.py test_workflow_research_notebook.py "
        "test_workflow_verification.py test_workflow_worker.py"
    ),
}
SENSITIVE = re.compile(
    rb"/(?:Users|home|private/var/folders)/|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    rb"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    rb"|sk-(?:proj-)?[A-Za-z0-9_-]{28,}|AKIA[A-Z0-9]{16}"
    rb"|\.runs/autonomy-sol-(?:check|paired)"
)
HISTORICAL_LINK = (
    " [历史 MATF 全架构对照](../benchmark/results/matf_arch/report.md)".encode("utf-8")
)
BUNDLE_README = """# ISP 优化工作流 4.1.0

**[4.1 工作流和验证方法](docs/workflow-4.1.md)** · [研究证据闭环](docs/diagrams/research-evidence-loop.svg) · [深度研究清单](examples/workflow/matf-research-deep.json) · [离线合成深度研究工作台](docs/studio/research-deep.html#research)

在提供原生沙箱的环境，可另用 `python3 -m scripts.verify_qualification_cycle --check-one` 验证一个工况。显式切换为 `--full` 可验证 48 份合成交付、候选与回退策略比较和安全恢复。加 `--studio-output PATH` 可生成标有合成范围的离线工作台。夹具使用固定响应，不发送网络请求，退出后删除所有临时交付。结果仅覆盖软件流程。

**[离线研究与策略演进](docs/research-v4.md)** · [4.0 研究工作台](docs/studio/research-v4-studio.html#research) · [打开 4.0 示例](docs/studio/research-v4.html) · [研究和对照流程](docs/diagrams/research-v4.svg) · [系统架构](docs/diagrams/research-v4-architecture.svg)

可用 `python3 -m scripts.research_v4_demo research-v4.html` 重建合成示例。需要预装 NumPy 和系统原生隔离工具。先阅读项目授权与隔离要求，再使用 `python3 -m ispopt.workflow evolve cycle --help` 查看整轮策略验证入口。

**[Astra 主导的自主研究](docs/lead-research.md)** · [研究工作台](docs/studio/lead-research.html#research) · [两轮研究示例](docs/studio/lead-demo.html) · [项目清单](examples/workflow/matf-lead-research.json)

主研模式可在无外网环境运行。模型仅接可信本机命令、回环服务或直接使用私有 IP 的 HTTPS 网关。研究员可编写有界整数程序，系统从原始 C 返回式或授权开发表计算参考输出并核对修订前后的反例。包内不含模型、编译器和 Python 二进制依赖，须使用预装环境或本机依赖目录。

新建研究项目可用 `leadResearch` 分开配置主研究员、可选审查员和工程提供方。主研究员根据反例和工程预测偏差自行选择下一项行动。包内示例采用固定脚本与合成读数，不需要模型密钥。已有七步项目仍可按原清单启动。

在解压后的 ispopt-workflow 目录中使用 macOS 或 Linux 和 Python 3.10+。
运行内置点核或 MATF 评估器时需要支持 C++17 的 Clang。自带的交互示例可以直接在浏览器离线打开。
[算法研究手册](docs/algorithm-research.md) · [MATF 交互示例](docs/studio/index.html) · [V2 交付证据夹具](docs/studio/workflow-v2.html) · [工作台使用说明](docs/studio.md)

仅查看算法研究时，在解压目录用 Python 标准库执行以下命令，无需模型、编译器或图像评测。第二个示例使用人工构造的小型信号表。

```sh
python3 -m ispopt.workflow research --matf
python3 -m ispopt.workflow research --graph examples/workflow/research/graph.json \\
  --objective examples/workflow/research/objective.json --trace examples/workflow/research/trace.json
```

要把研究证据交给下一轮 AI，在准备任务前选择 [research 策略](examples/workflow/matf-research.json)。
默认策略保持不变。研究发现不能代替开发评测、独立验收或物理面积测量。

要在托管单组研究中增加两个独立模型步骤，使用 [MATF 前置研究清单](examples/workflow/matf-prestudy.json)。
准备任务时会冻结行为简报和调用上限。运行时先仅凭行为简报提出路线，再参考原始算法逐条反驳，保留通过筛选的路线供候选搜索参考。
另一个可独立启用的 [MATF 深入研究清单](examples/workflow/matf-deep-research.json) 让模型复原功能、建立数学模型、挑战假设并提出不同算法路线，再使用每轮单独预算进行检验。
工具在声明的整数输入域中查找中间表示相同而原输出不同的输入对，并把发现交给下一次模型修正。`python3 -m ispopt.workflow study RUN` 显示阶段、调用和筛选结果。本地所有者可用 `study RUN --private --format markdown` 查看研究笔记。[深入研究交付软件夹具](docs/studio/prestudy.html)
[跨 IP 深入研究手册](docs/ip-research.md)

```sh
python3 -m venv .venv
source .venv/bin/activate
# WHEELHOUSE 指向已离线准备的依赖目录
python3 -m pip install --no-index --only-binary=:all: --find-links "$WHEELHOUSE" -r requirements.txt
python3 -m ispopt.workflow --version
python3 -m ispopt.workflow --help
```

新的探索任务可由 **scaffold** 建立模板，**doctor** 检查接入和静态配置，**prepare** 冻结项目并生成任务卡。
确认任务卡后由 **auto** 继续同一运行，运行中用 **inspect** 查看保存的进度和阻断，交付后用 **verify** 校验证据。
配置模型提供方和要评估的项目后，按生产接入手册运行。需要无外部 API 的流程演示时，
可用 **bash examples/workflow/auto-smoke.sh .runs/auto-demo**，该夹具使用预写提案。
完成后打开 **.runs/auto-demo-delivery/studio.html**，或导入同目录的 **studio.json**。
归档示例的历史合成图像节选已嵌入静态页面。

也可以直接校验 [已封存的原生沙箱软件夹具](examples/workflow/verified-delivery/report.md)。
命令只读取随包证据，使用本发行记录中的 SHA256SUMS 摘要。

```sh
python3 -m ispopt.workflow verify examples/workflow/verified-delivery \\
  --expected-sha256 cdf4190d7e35cf7800e33cf26bc8a56415891b822f1e28d36110432696b7b5dd
```

封存的 [Studio 页面](examples/workflow/verified-delivery/studio.html) 保留交付时的历史字节。

运行中也可用 **python3 -m ispopt.studio.watch .runs/auto-demo** 启动本机只读
工作台，打开命令打印的网址查看保存后的账本变化。

- [生产接入手册](docs/production-workflow.md) · [工业验收](docs/industrial-acceptance.md)
- [项目接入和运行](docs/operations.md) · [评估器隔离](docs/isolation.md)
- [交付校验](docs/verification.md) · [开发轨迹回放](docs/learning.md) · [策略晋级](docs/promotion.md)
- [自主优化指南](docs/autonomous-workflow.md) · [单组功能实测](docs/autonomy-validation.md)
- [配对预注册](docs/autonomy-comparison.md)。本次配对已停止，未形成有效对照。
- [完整流程与 MATF 清单](docs/workflow.md)
- [模块接入与适配器契约](docs/workflow-adapter.md)
- [可选面积工具接口与可运行示例](docs/area-interface.md)
- [A、B、C 对照报告](benchmark/results/explore_ab/report.md)
- [工作台截图](docs/studio/preview.png)
- [自主优化工作台截图](docs/studio/autonomy.png)
- [专家画质工具截图](docs/studio/quality.png)
- [方案演化 JSON Schema](docs/studio/evolution.schema.json)
- [工程审查 JSON Schema](docs/studio/review.schema.json)
- [工业化审查](docs/industrial-review-astra.md) · [工作台工程审查](docs/studio/engineering-review.md)
- [工作台验收](docs/studio/acceptance.md)

用 `python3 -m scripts.check_workflow_release` 执行纯软件验收，包含可重复打包、干净目录解压、
协议护栏、离线工作台和发布证据夹具。Node.js 也可单独运行包内离线画质测试。

```sh
node --test tests/studio_quality_math.test.js tests/studio_quality_input.test.js tests/studio_research.test.js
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
    parser.add_argument(
        "--output", type=Path, default=ROOT / "dist/ispopt-workflow.zip"
    )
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
