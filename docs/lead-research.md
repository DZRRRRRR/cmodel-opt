# Astra 主导的跨 IP 算法研究平台

[打开工作台](studio/lead-research.html#research) · [看两轮研究示例](studio/lead-demo.html) · [下载可编辑图](diagrams/lead-research.mmd) · [MATF 项目清单](../examples/workflow/matf-lead-research.json) · [适配器契约](../ispopt/workflow/CONTRACT.md)

主研究员决定下一项最值得做的实验。它可以先看一处定点舍入是否真的必要，也可以先质疑整条数据通路，直接在工程阶段测试一种新架构。发生反例后，可以沿原路线修正、换一条分支、请求独立审查或主动停止。每轮都能引用先前的研究记录和本组已完成的开发测量。

![Astra 主导的研究与工程反馈](diagrams/lead-research.svg)

## 1. 哪些决定交给模型

| 决策者 | 职责 | 行动边界 |
| --- | --- | --- |
| 项目负责人 | 启动前一次确定功能、源码与数据权限、IQ、评估器、质量与吞吐、模型角色和停止条件 | 用 `prepare` 冻结。运行中无需逐项审核 |
| Astra 主研究员 | 按信息价值选择问题、设计验证、分支或合并、决定交接目标 | 只能引用本组已有记录。没有有效交接时不派发候选 |
| 可选的独立审查员 | 针对指定主张和来源寻找反例、隐藏假设、成本转移 | 单独的新请求，只能做出质疑或支持并提出下一项检验。意见不作为实测 |
| Sol 工程模型 | 按研究目标提交完整图或允许的图改写，保留精确基准和工程约束 | 交接记录限定本批试验目标。是否实际实现了原理仍需检查代码与测量 |
| 工作流与 IP 适配器 | 约束输入、运行数学工具、合法性检查、编译、质量回归、分项评估、锁定和验收 | 研究模型没有放宽质量门槛、调阅留出或直接执行任意脚本的接口 |

原有[七步法](ip-research.md)仍可作为一套研究问题清单或单独启用的策略。新模式没有强制的前四次调用、每轮两路线下限或算子清单。动作名称表示研究员可用的能力，具体算法由模型提出。

## 2. 交接的依据是什么

| 动作 | 模型给出什么 | 系统返回或检查什么 |
| --- | --- | --- |
| `hypothesis` | 原图节点、机制、可观察预测、什么能推翻它 | 检查原图引用，标为待测假设。允许直接交接一个难以用局部数学表达的架构试验 |
| `test` | 原始节点、变量与端口、输入域、参考式、可见信号、替代式和局部容差 | 在受支持的整数 C 子集上交叉核对参考式，搜索信息碰撞和隐藏依赖，计算局部误差、保留见证 |
| `probe` | 自编整数表达式、条件切片、分组、预测或碰撞检验 | 在获准使用的开发观测表上运行，比较切片、排除部分和全表，发现切片掩盖的反例 |
| `review` → `critique` | 主研究员提供所质疑的记录和问题。审查员给出判断、理由和建议试验 | 只在配置审查员时开放，单独路由，传递相关祖先记录及同组开发上下文 |
| `handoff` | 可交接的记录编号、原理、预期、风险、下一项工程试验，可附量化预测 | 改写本批工程目标，保留冻结图语言、开发评测和最终验收。原理文本只进入私有记录和授权请求 |
| `abstain` | 停止原因 | 保存已有证据，停止派发，不把缺乏结论的研究当作完整交付 |

每个动作自动获得编号，例如 `r2a3` 表示第 2 轮第 3 个研究动作。`parents` 表示引用哪些更早的研究记录，允许跨轮、分叉或多父引用。它与代码候选 `c002` 的实际父版本分开管理。

**反例如何改变选择。** 假设和获支持的局部读数可以交接。检验发现反例时，它直接引用的记录退出可选集合。审查员质疑时，被送审的记录也退出。主研究员可以引用失败记录，重新提交修订版。交接不能直接引用反例、审查意见、不可用数据或尚不存在的记录。系统检查的是显式关系，无法识别所有换个说法重新提交的相同算法。

**预测如何落到工程读数。** 对可量化的目标，主研究员可在 `handoff` 中增加 `"forecast": {"metric": "total_delta", "at_most": -20}`。总成本、逻辑、缓存、布线和流量的 `*_delta` 都按候选减实际父版本计算，单位与项目评估器一致。`max_error` 使用候选的绝对最大误差。缺读数标为未测。预测达到与否和质量是否合格分别记录。下一轮的 `context.lab.engineering` 提供可见历史中各候选的判断，私有研究笔记还包含末轮记录。不能从同轮关联推断算法归因。

## 3. 为什么要同时看切片和全表

设适配器授权三列 `delta`、`region`、`original_output`，分别代表差值、区域标记和原始输出。研究员想验证仅靠差值是否就能决定输出。它可以请求下列实验。

```json
{
  "action": "probe",
  "parents": [],
  "purpose": "检查静止区中相同差值是否对应不同输出，并与其他区域对照。",
  "spec": {
    "kind": "collisions",
    "bindings": {"x": "delta", "y": "region"},
    "expressions": ["x"],
    "where": [{"left": "y", "operator": "eq", "right": "0"}],
    "group_by": "y",
    "tolerance": 0
  }
}
```

例如开发表中两行分别是 `[6,0,0]` 和 `[6,1,5]`。静止切片内没有碰撞，全表中同一个差值 6 却要输出 0 和 5。只靠差值的确定性整数解码器，最坏绝对误差至少为 3。此时程序返回全表反例，主研究员可以尝试加入区域判决，或改成只在静止区应用这项化简，重新定义和验证条件。若加入区域后每个桶只剩一行，仍需更多样本才能评价泛化。

这项工具需要在清单中显式开启 `developmentProbes`，适配器还要提供[列声明与原版观测表](../ispopt/workflow/CONTRACT.md#optional-research-input)。原版必须在开发数据上通过且逐位一致。最多 512 行、8 个输入信号和一列参考输出，参考输出不得作为预测输入。允许 `prediction`、`collisions`、`extremes` 和 `coverage` 四类分析。后两类属于描述性观测。表达式在受限解释器内运行，不能读文件或请求网络。

原表保留在本地。开启该功能意味着允许向配置的研究与工程模型传递列名、范围、分组统计及有限数值见证。多次查询可能暴露更多开发信息，只接入获准用于模型研究的信号。关闭该功能时不提供按需观测工具的数据。既有研究策略仍会使用项目明确声明的开发摘要。MATF 示例默认关闭观测表实验。

## 4. 离线复现

直接打开[交互工作台](studio/lead-research.html#research)的「算法研究」，从第二轮跳回第一轮，查看反例、独立审查、工程交接与候选。详细的合成数值可以对照[离线讲解页](studio/lead-demo.html)。

```sh
python3 -m scripts.lead_demo .runs/lead-demo.html --studio-output .runs/lead-studio.html
```

生成器使用临时项目、本地预写响应和合成评估器，无需模型、编译器或 ISP 样本。它经过与正式项目相同的托管调用和交付核验。第一轮只传奇偶性时，原输入 0 和 2 无法区分。补回商后复验通过，独立审查提示需要测量重建开销。第一轮预期成本下降至少 20，预设读数从 100 到 84，少降 4。第二轮请求收到这项偏差，引用第一轮的修正和审查，检查另一种表示。末轮读数 62 相对其实际父图原版 100 下降 38。此处所有成本都是验收脚本指定的数值。

## 5. 接入 Astra 和 Sol

在[项目模板](../examples/workflow/matf-lead-research.json)中使用 `mode=single` 和 `strategy=research`。研究模式通过 `leadResearch` 启用，与 `prestudy` 和 `deepResearch` 互斥。以下是可移植到其他项目的配置片段。

```json
{
  "leadResearch": {
    "version": 1,
    "brief": "说明必须保持的输入输出行为、状态、质量与实现边界。允许质疑原设计中的结构选择。",
    "lead": "openai-compatible",
    "reviewer": "openai-compatible",
    "developmentProbes": false,
    "maxActionsPerRound": 12
  }
}
```

角色由项目部署方明确绑定。示例只规定传输方式，具体模型 ID 必须使用团队网关实际提供的值。当前聊天的模型身份与凭据不会自动传给命令行。需要兼容 Chat Completions 消息格式和 JSON 对象输出的受信网关，或接收单次 JSON 请求、返回单个 JSON 对象的本地命令。

| 角色 | 网关配置变量 | 本地 JSON 命令 |
| --- | --- | --- |
| 主研究员，建议 Astra | `ISPOPT_LEAD_OPENAI_URL`、`ISPOPT_LEAD_OPENAI_MODEL`、`ISPOPT_LEAD_OPENAI_API_KEY` | `ISPOPT_LEAD_PROVIDER_COMMAND` |
| 独立审查员，可用独立 Astra 会话 | `ISPOPT_REVIEWER_OPENAI_URL`、`ISPOPT_REVIEWER_OPENAI_MODEL`、`ISPOPT_REVIEWER_OPENAI_API_KEY` | `ISPOPT_REVIEWER_PROVIDER_COMMAND` |
| 工程实现，建议 Sol | `ISPOPT_OPENAI_URL`、`ISPOPT_OPENAI_MODEL`、`ISPOPT_OPENAI_API_KEY` | `ISPOPT_PROVIDER_COMMAND` |

密钥通过运行环境注入。省略 `reviewer` 字段会关闭审查动作，不会自动复用主研究员。相同模型可以承担不同角色，每次提交都是独立请求。网关实际使用哪一个后端由部署方保证。使用 `local` 的命令是受信程序，工作流分离各角色的 `ISPOPT_` 环境变量。它仍拥有当前系统用户的本地权限。

```sh
PROJECT=examples/workflow/matf-lead-research.json
RUN=.runs/lead-run
# 只读预检，检查注册的模型角色，不发模型请求
python3 -m ispopt.workflow doctor "$PROJECT" --provider openai-compatible --format markdown
# 真实项目准备将执行基线。启动前核准模型可见的项目资料
python3 -m ispopt.workflow prepare "$RUN" "$PROJECT" --provider openai-compatible --format markdown
# 启动或恢复自主运行
python3 -m ispopt.workflow auto "$RUN"
# 以下只读取本地记录
python3 -m ispopt.workflow inspect "$RUN" --format markdown
python3 -m ispopt.workflow study "$RUN" --format markdown
python3 -m ispopt.workflow study "$RUN" --private --format markdown
python3 -m ispopt.workflow replay "$RUN" --format markdown
```

`prepare` 冻结简报摘要、角色身份、代码、评估器与约束。每轮 2–40 项研究行动上限用于防空转，每次独立审查回复也计一次。程序预留一次交接或停止决策。工程批次沿用项目自身的 `budget`。中断前已记账的研究调用不会自动重发。没有形成交接、模型响应无效或传输失败时，记录 `research_inconclusive`，不追加工程候选。用 `study` 查明失败位置，修改冻结条件时须新建运行。

## 6. 审查与适用边界

- 公开工作台、N4 记录和默认 `study` 含角色、动作、因果引用、覆盖、时间与摘要。原始模型假设、公式、具体见证、研究预测及对照记录可用 `study --private` 在本机查看。私有导出可能包含 IP 信息。
- 模型的研究记忆保存在同一运行的同一组内。长历史优先保留近期内容和审查目标，更早记录可缩成索引，完整内容仍保存在本机。不同组、独立验收记录和其他项目的私有结论不会混入请求。
- `test` 延用[有界整数语义](ip-research.md)。声明域超过 4096 点时采用确定性采样。复杂时空、跨节点和浮点问题可作为工程假设提交，必须通过适配器验证。
- [接入新的 IP](workflow-adapter.md)时需提供可编辑原图、状态与边界语义、可信执行器和质量回归，面积评估保留[独立接口](area-interface.md)。验收数据在锁定后使用一次，结果不回流。
- 本版验证范围包括本地假网关、角色隔离、软件验收、证据及回放。没有新增真实 Astra 和 Sol 联合运行的胜率、MATF 画质收益或芯片面积测量。
