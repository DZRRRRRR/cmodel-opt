# MATF 自主算法探索

正式自主任务使用 [`ispopt.workflow auto`](autonomous-workflow.md)。该入口统一推进全部实验组、独立验收和证据包导出。本文解释底层 `ispopt.explore` 的单组接口及调试方法。

`ispopt.explore` 将候选生成、开发评测和最终验收串成可继续的实验。模型提交整数执行图或相对父图的修改，并说明资源假设和可能失效的场景。下一轮可以看到原图、选定父图、分项资源、最接近门槛的读数和可用反例，决定测试新结构、修复失败或复用已验证的分支。

两张图以正式的 `prepare / auto` 为入口。架构图标出分组请求、可信评测、隔离盲验与只读 Studio 的边界，并标明外部面积的接入位置。 [Mermaid 源](diagrams/exploration-architecture.mmd) · [面积接口](area-interface.md)

![探索架构图](diagrams/exploration-architecture.svg)

流程图展示自动轮转、失败计槽和断点恢复，以及统一锁定后的盲验与交付。 [Mermaid 源](diagrams/exploration-flow.mmd)

![探索流程图](diagrams/exploration-flow.svg)

## 环境和运行

在 macOS 或 Linux 的仓库根目录运行。需要 Python 3.10 或更新版本，以及 PATH 上支持 LLVM IR 输出的 `clang++`。

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
clang++ --version

RUN=.runs/matf-my-first
python3 -m ispopt.explore init "$RUN" --task matf-arch --rounds 3 --batch 2
python3 -m ispopt.explore ask "$RUN" > request.json
```

初始化会编译公开原版，在开发集与固定探针上建立基准，记录预算、评测身份和本次验收的种子承诺。`ask` 固定本轮请求，可再次调用取回同一份请求。它包含 `context`、`plan`、`slots` 与 `response_schema`。在手动模式下，将该 JSON 交给模型，让它按照指定槽位提交 `response.json`。提交和查看进度使用以下命令。

```sh
python3 -m ispopt.explore tell "$RUN" response.json
python3 -m ispopt.explore status "$RUN"
python3 -m ispopt.explore ask "$RUN" > request.json
```

重复到预算耗尽。每条提案指定 `parent`（`original` 或可用的早先候选 ID，例如 `c001`）、`hypothesis`，以及 `graph` 或 `edits` 中的一项。每个槽位提交一条，可在同一批混用两种表示。失败、重复和缺项仍占槽位。以下 JSON 适用于用 `--batch 1` 初始化的运行。

```json
{
  "candidates": [
    {
      "parent": "original",
      "hypothesis": "将粗层历史改为行缓存，预计降低存储分。比较粗层干预与原版逐像素误差。",
      "edits": [
        {"op": "patch_node", "id": "history_2", "changes": {"storage": "line"}}
      ]
    }
  ]
}
```

提交完整图时，`graph` 放整个 JSON 对象，含 `version`、有序的 `nodes` 和 `output`。以下脚本从公开原版构造同一提案的完整图形式，结果可交给单槽位运行的 `tell`。

```sh
python3 - <<'PY' > response.json
import json
from pathlib import Path

graph = json.loads(Path("benchmark/matf_arch/original.json").read_text())
next(node for node in graph["nodes"] if node["id"] == "history_2")["storage"] = "line"
print(json.dumps({"candidates": [{
    "parent": "original",
    "hypothesis": "将粗层历史改为行缓存，评估存储分和调度可行性。",
    "graph": graph,
}]}, ensure_ascii=False))
PY
```

改缓存以外，还可新增、替换、连接或删除节点，修改多尺度采样、运动置信和融合整数表达式。图语言、编译约束、画质限值和代理口径见 [MATF 全架构任务](../benchmark/matf_arch/README.md)。该文档的旧分组命令属于历史实验。本指南使用独立的 `ispopt.explore` 命令和运行目录。

## 自动调用模型

`run` 必须显式选择提供方，可用 `--max-rounds 1` 单轮试跑，再去掉它完成剩余轮次。自有适配器只需从标准输入读一个 UTF-8 JSON 对象并向标准输出写一个 UTF-8 JSON 对象。将 `adapter.py` 换成自己的适配器脚本，并在脚本内调用自己的模型或实验代理。

```sh
export ISPOPT_PROVIDER_COMMAND='["python3", "adapter.py"]'
python3 -m ispopt.explore run "$RUN" --provider local --max-rounds 1
python3 -m ispopt.explore run "$RUN" --provider local
```

命令以 JSON 参数数组配置，直接启动可执行文件。向标准错误写诊断或让脚本自行保存到其日志，标准输出只用于提案 JSON。运行器不保留本地适配器的标准错误。使用有本机权限的脚本时，应按对其他本机程序的信任标准选择脚本。适配器若自行联网，转发的数据与权限由适配器管理。

如果使用兼容 Chat Completions 的服务，设置完整请求 URL、服务实际支持的模型标识，并从环境或本机密钥管理器注入 `ISPOPT_OPENAI_API_KEY`。以下 URL 和模型标识需按服务配置替换。

```sh
export ISPOPT_OPENAI_URL=https://your-endpoint.example/v1/chat/completions
export ISPOPT_OPENAI_MODEL=your-model-id
python3 -m ispopt.explore run "$RUN" --provider openai-compatible
```

服务需支持 JSON object 输出。适配器发送模型指令以及请求中的全部图、节点源码、父代证据和开发评测信息。若这些材料需要留在本机，使用手动模式或确认所选本地脚本全程离线。内置 HTTP 适配器要求 HTTPS 或回环 HTTP，禁用重定向和环境代理。默认等待时限为 180 秒，可设置 `ISPOPT_PROVIDER_TIMEOUT`（本地调用的运行时限或 HTTP 的套接字操作超时）。两种传输均限制 JSON 大小。

提供方超时、退出失败或 API 响应缺少消息内容时，本轮保持待提交状态。已收到的模型提案即使 JSON 或方案格式无效也消耗本轮槽位。用 `status` 查看进度，每轮连续收到三次提供方错误后，改用手动提交。修复适配器后可在剩余自动尝试次数内重跑相同的 `run`，或用 `ask` 取回原请求，改为手动 `tell`。对于已收到提案、评测中断的轮次，执行 `python3 -m ispopt.explore resume "$RUN"` 继续。已提交并评测的候选、失败原因和谱系保存在运行目录中。使用同一个目录恢复，实验之间使用不同的目录。

## 锁定和独立验收

开发评测按统一的门槛拒绝不合格候选，保留候选与父图的关系、假设、误差或失败记录以及资源读数。预算用完后根据运行规则锁定唯一交付项。默认 `--select exact-preferred` 优先选择开发样本逐像素一致的合格改进，此时所选版本在留出上也必须逐像素一致。若希望按最低合格成本选择，在初始化时设置 `--select cheapest`。有限开发样本逐像素一致时，报告以观测零差描述证据。未达到合格改进时，原版是交付项。

```sh
python3 -m ispopt.explore lock "$RUN"
python3 -m ispopt.explore audit "$RUN"
python3 -m ispopt.explore report "$RUN" --format markdown --output "$RUN/report.md"
```

Markdown 报告按轮展示候选假设、父版本、失败门槛，以及逻辑、路由、存储与流量相对原版的变化。报告还列出开发样本逐像素一致和画质达标两条路线的当前最佳候选。锁定后可核对图的 SHA-256。独立验收完成后，可核对样本量、相对原版的 MAE、P99 和最大误差，以及最终保留项或回退原因。运行账本保留完整记录，Markdown 对诊断文本做限长与脱敏。

用 `python3 -m ispopt.explore graph "$RUN" c001 --output candidate.json` 导出指定候选的完整图。

`audit` 对唯一锁定项执行本次运行独立生成的留出评测。验收失败时回退原版。评测结果只用于交付判定，复看使用 `report`。如依据这些结果继续设计，创建新的运行，以新的种子承诺进行下一次独立验收。种子承诺和请求隔离用于流程核对。控制本机目录的人在操作层面仍可接触本机材料。

历史等预算对照是另一次实验，包含四个独立上下文、24 次提交和既有留出。原始报告中最佳锁定项为 18,849 代理分，相对当时的原版 63,847 分下降 70.48%。该数值来自特定缓存调度、合成帧和 LLVM 资源代理。当前闭环的运行结果以自身账本为准。代理分只能支持同口径的资源比较，真实面积、时序和感知质量需要对应的工程验收。 [历史 MATF 全架构对照](../benchmark/results/matf_arch/report.md)
