# ISP CModel 自主优化流程 · 软件接入手册

[Workflow 4.1](workflow-4.1.md)将深度研究、工程试点和策略晋级连成可复核的流程。[合成深度研究工作台](studio/research-deep.html#research)可离线打开。项目方可启动前为工程、主研和评审分别指定模型。受信研究可使用本地命令。工程试点要求工程和所有已配置的研究角色均通过获准的 JSON 网关。含主研的离线项目允许回环 HTTP(S) 或私有 IP 直连 HTTPS。

交付单元是一次可复核的算法选择。项目方在启动前确认源码边界、质量规则、数据权限、评分器与预算。启动后，程序负责守住边界、计算证据与决定保留项，AI 根据同组开发反馈重写候选。完成一次运行不意味着成本下降。独立验收失败时，程序按冻结规则恢复原版。

先看 [N0–N11 软件回退示例](studio/workflow-v2.html) 和 [审查整改与验收矩阵](industrial-acceptance.md)。[既有 MATF 历史研究](studio/index.html) 展示实际算法轨迹，保留原始版本的证据范围。两份工作台 HTML 均可下载后离线打开。

如需执行[跨 IP 七步研究](ip-research.md)，在项目里启用 `deepResearch`。每个开发轮次都会先形成一份可审查的研究结论，然后进入下图的 N4 候选提案。项目方在准备阶段确认功能说明和模型可见的内容。研究记录可在[独立工作台示例](studio/prestudy.html#research)中查看。

## 1. 决策链

```mermaid
flowchart TD
  human["项目负责人一次确认<br/>源码权限、IQ、接口、画质、预算和失败处置"]
  n0["N0 冻结任务卡与数据身份"] --> n1["N1 复现原版和黄金输出"]
  n1 --> n2["N2 识别路径、定点语义和未知项"] --> n3["N3 分项代理、热点与不确定度"]
  n3 --> ready{"前置条件满足？"}
  ready -- 否 --> blocked["阻止派发，列出缺项"]
  ready -- 是 --> human --> n4["N4 AI 提出父图、结构假设、候选与反证条件"]
  n4 --> n5["N5 规范化、静态检查、去重"]
  n5 -- 可评测 --> n6["N6 固定探针与局部性质"]
  n6 --> n7["N7 同次开发测量、回归、成本风险检查"]
  n5 -- 非法或重复 --> n8["N8 扣槽、分轨筛选和 Pareto 归档"]
  n7 --> n8 --> n9["N9 对照真实父图，检查预测和反例"]
  n9 -- 本组还有预算 --> n4
  n9 -- 所有组完成 --> n10["N10 核对整组证据并统一锁定"]
  n10 --> n11{"N11 对锁定项执行一次独立验收"}
  n11 -- 通过 --> keep["保留锁定项"]
  n11 -- 失败或中断 --> rollback["记录失败与原版回退"]
  keep --> verify["离线验证、原子发布和只读复盘"]
  rollback --> verify
```

N0–N3 由程序生成任务卡。已审核项目可以一次启动。N4–N9 由代码根据全局预算循环推进。图中的 N6、N7 是分开的证据口径，可来自同一次评测。每个槽位都会留下 N5–N9 的处置，未测项保留原因。N10、N11 是跨组屏障，所有组先锁定，之后才允许在独立进程读取留出。回退不会触发第二次选号。

## 2. 选择运行级别

如需 AI 从原版数值语义、信号冲突和真实父子差异中选择下一轮问题，启动前选用 [research 项目](../examples/workflow/matf-research.json)，并确认允许向提案模型展示的列名。运行时不需要额外逐轮确认。可先通过 `python3 -m ispopt.workflow research --matf` 仅读取原图，或按[研究手册](algorithm-research.md)接入自己的开发轨迹。原版轨迹可选，留出不可用作研究输入。

| 场景 | 入口 | 证据范围 |
| --- | --- | --- |
| 离线评审 | 打开随包 HTML，或对已有交付运行 `verify` | 查看脱敏证据，无模型、编译或重新盲验 |
| 工具接线 | `scaffold` 生成样例，或运行 `examples/workflow/auto-smoke.sh` | 固定提案的 smoke，不计策略收益 |
| 研究探索 | `prepare` 后 `auto` | 受信项目、可选隔离、开发选择、独立验收与回退 |
| 工程试点 | `prepare --isolation sandbox --require-pilot`，再用 `verify --require-pilot` | 强制核对 12 项启动条件、外部摘要与各组独立验收 |
| 策略晋级 | `promote` 读取已封存的对照交付矩阵，或用 `evolve campaign`／`evolve cycle` 执行预授权评估 | 先分别验证候选和回退对 direct 的资格，再验证候选相对回退的增量。编排可写出经核验的单组清单，生产生效由项目方管理 |

工程试点仅描述软件证据。硬件面积、时序、功耗、主观画质和全输入域等价均需要相应的独立证据。默认研究入口允许部分缺项，用于接入调试，不能通过试点门禁。

## 3. 接入自己的模块

使用 macOS 或 Linux、Python 3.10+。从仓库根目录或解压后的 `ispopt-workflow/` 运行。MATF 与点核编译示例还需要支持 C++17 的 Clang 和 `requirements.txt`。部署前先按组织的受信渠道核对软件包摘要。Node.js 和 jsonschema 4.x 用于发布测试。

```sh
python3 -m ispopt.workflow --version
mkdir -p .runs
python3 -m ispopt.workflow scaffold .runs/my-project
PROJECT="$PWD/.runs/my-project/project.json"
RUN="$PWD/.runs/my-run"
python3 -m ispopt.workflow doctor "$PROJECT" --format markdown
```

示例是接线起点。无需真实项目即可浏览 [已验证的软件夹具](studio/workflow-v2.html)。如需本机点核 smoke 的完整指令，按 [接入与观察](operations.md) 执行。**把示例的 intent 改名不会使其成为真实项目。**

1. 将基线实现、IQ、训练、开发、留出、画质规则、成本工具分别映射到 `assets.original/iq/train/development/holdout/quality/area_tool`。每个角色引用项目内实际文件，附加依赖列入 `assets.dependencies`。留出数据仅通过 holdout 角色提供，不能混入通用依赖。沙箱按操作暂存文件，开发进程无留出文件。大数据项目可使用只在独立验收时解包的自包含留出归档。
2. 由项目适配器定义图和可编辑的整数函数体，提供 `identity`、`baseline`、`normalize`、`evaluate`、`audit`。原始 C/C++ 的取样坐标、端口顺序、状态更新、数据范围、舍入和饱和须转为可检查的语义。编译器、实际依赖与计费配置需进入身份。仅上传源码不会自动生成可验证的任意 C++ 前端。见 [适配器指南](workflow-adapter.md) 和 [接口定义](../ispopt/workflow/CONTRACT.md)。
3. 启动前核对模型可见内容。模型能看到授权图中的源码、原始目标、候选与同组开发证据。切勿在可见的注释、目标、算子卡或诊断里夹带私有留出和个人信息。外部模型需使用获准的网关。本地命令继承本机文件权限，只适用于受信研究。
4. 冻结 `intent`、`mode`、`selection`、`strategy` 和 `budget`。默认建议 `exact-preferred`。单组总槽数为轮数 × 每轮槽数 × 重复数，配对模式再乘 2。轮数 1–20，批宽 1–8，重复数 1–10。槽位相同不保证 token、墙钟时间或开发评测次数相同。
5. 选择交付级别。真实探索使用 `intent: exploration`。工程试点还需下节的完整声明、项目专属验收器和独立留出。建议将 `--require-pilot` 固定在发布作业中，禁止自动降级。

## 4. 将验收条件写进适配器

以下为 `adapter.objective` 的字段示例，数值和摘要只演示格式。生产接入时由负责人按设备、模块、场景和已批准限值替换。此对象由适配器提供，切勿将这些字段加入 project.json 顶层。

```json
{
  "graph": {
    "input_frames": ["current", "reference"],
    "contracts": {
      "boundary": "replicate",
      "state": "reference supplied by caller; no internal writeback",
      "rounding": "nearest with symmetric signed half steps",
      "saturation": "clip output to 0..1023"
    }
  },
  "iq": {"input_bits": 10},
  "quality_limits": {"mae": 1, "p99": 4, "max": 12},
  "audit_sample_unit": "frame_pairs",
  "assurance": {
    "version": 1,
    "developmentSamples": 48,
    "holdoutSamples": 80,
    "sampleUnit": "frame_pairs",
    "requireDesign": true,
    "regressions": [
      {"caseHash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "metric": "max", "limit": 5}
    ],
    "maxRelativeCostUncertainty": 0.1
  },
  "qualification": {
    "version": 1,
    "moduleId": "matf",
    "originalFamilyHash": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "tier": "fixture",
    "bitDepth": 10,
    "width": 1920,
    "height": 1080,
    "resolutionClass": "primary",
    "alignment": 16,
    "dataSplit": "development-module",
    "independentHoldout": true,
    "scenes": ["edge", "motion", "scene_cut", "boundary"],
    "holdoutSplits": ["scene", "device"]
  }
}
```

示例刻意保留 `tier: fixture`。只有经项目方确认的真实模块才能登记为 `real-isp`。晋级另要求未参与调参的 `unseen-module`。位深、分辨率和场景要与实际测量对应。独立性声明和不同文件摘要无法自动排除同场景近重复。

`baseline()` 和 `evaluate()` 返回的开发读数需包含以下结构。成本会按正数检查，分项使用非负数。这里的成本、误差和风险也是字段示例。

```json
{
  "passes": true,
  "exact": true,
  "cost": 100,
  "error": {"mae": 0, "p99": 0, "max": 0},
  "diagnostics": {
    "resource_components": {"logic": 32, "memory": 58, "routing": 6, "traffic": 4},
    "development_sample_count": 48,
    "regressions": {"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa": 0},
    "cost_uncertainty": {"method": "sensitivity", "relative": 0.08}
  }
}
```

- `assurance` 可整体省略。声明后须返回精确的开发样本数和同一份回归清单。每个 `caseHash` 绑定一组已确认的开发输入、度量与参考值，不能直接使用留出失败案例。支持 `mae`、`p99`、`max`。案例编号须为唯一的 64 位小写十六进制，每个任务最多 128 项。
- `relative` 为相对比例，0.08 表示 8%。可报告 `sensitivity`、`calibration` 或 `upper_bound`。必需读数缺失、覆盖不足、超出上限、声称通过但强制回归失败时禁止入选。合法的质量失败保留读数，供下一轮修复。风险估计方法的适用性由项目方负责。
- `audit(graph_or_none, seed)` 返回独立读数和样本数，锁定原版时接收 `None`。验收按本组冻结样本数和单位核对。不得将开发回归回填为独立验收。每组只接受一次，验收异常也会登记。
- 自定义局部探针须在 `external_probe_limits` 声明并由适配器实现。标量干预读数放入 `diagnostics.fixed_probes.interventions`。图像最大差 `output_max_delta` 由非空 `image_probe_summary` 的逐图 `max` 聚合，不允许直接在干预表中填一个总数。门槛名含 `_min_` 时检查下界，其余检查上界。未声明探针时 N6 保持未测。
- 新提案的 `design` 见 [结构假设契约](hypothesis.md)。成本预测统一按候选减实际父版计算。用于评审的原版收益和父版差分必须分开看。设计预测被证伪时，候选是否保留仍由实测门槛和冻结选择规则决定。

### 验收样本集身份

工程试点还要在 `audit()` 内部保存实际测量输入的摘要。将 [sample_identity.py](../examples/workflow/sample_identity.py) 复制至项目根目录并加入 `assets.dependencies`，沙箱适配器可从项目中导入。以下代码示意一帧当前图加一帧参考图的验收。由项目实现 `canonical_frame`，把尺寸、位深、布局、端序和像素序列按同一格式编码成非空 `bytes`。传入刚刚实际测量的样本，不能再次抽样。

```python
from sample_identity import sample_set_hash

def record_audit_inputs(reading, measured_pairs):
    digest = sample_set_hash(
        (canonical_frame(current), canonical_frame(reference))
        for current, reference in measured_pairs
    )
    reading.setdefault("diagnostics", {})["sample_set_hash"] = digest
    return reading, len(measured_pairs)
```

摘要保留样本内帧序、分界和重复次数。独立样本的外层顺序不影响结果。时域状态跨多帧延续时，把同一连续序列作为一个样本，保持内部顺序。不要混入种子、目录、候选输出或组编号。摘要只能检测整集复用或差异，场景近重复和采集独立性另行检查。[配对和跨交付要求](promotion.md#验收样本集身份)

## 5. 一次确认和无人值守执行

在执行环境中配置 `ISPOPT_OPENAI_URL`、`ISPOPT_OPENAI_MODEL`、`ISPOPT_OPENAI_API_KEY`。URL 为网关完整 chat completions 地址。密钥由部署环境注入，不写进项目文件。以下命令面向已经完成真实适配的试点项目，不能直接将原样点核或内置 MATF 预设置为试点。

若启用主研和评审，为相应角色设置 `ISPOPT_LEAD_OPENAI_` 和 `ISPOPT_REVIEWER_OPENAI_` 前缀的 `URL`、`MODEL`、`API_KEY`。每个已配置角色均须以 `openai-compatible` 接入。运行身份绑定网关地址、模型标识和超时，公开记录使用摘要。部署方应从服务端记录查证实际模型版本，客户端无法凭相同模型别名证明权重未变。

```sh
python3 -m ispopt.workflow doctor "$PROJECT" --provider openai-compatible \
  --isolation sandbox --format markdown
python3 -m ispopt.workflow prepare "$RUN" "$PROJECT" \
  --provider openai-compatible --trust-local-adapter \
  --isolation sandbox --worker-timeout 180 --require-pilot --format markdown
python3 -m ispopt.workflow auto "$RUN" --require-pilot
```

`doctor` 做静态检查，不加载插件。`prepare` 实际运行隔离探针、复现基线并计算任务卡，不请求模型。缺项时返回 `pilot_requirements_unmet` 及 `missing`，限制不满足的模型角色会列在 `unrestricted_roles`。核对任务卡后执行 `auto` 即确认。若项目已按相同配置获得前置批准，可在新目录执行 `auto RUN PROJECT` 并带上相同 provider、trust、isolation、timeout 和 pilot 选项。

| 试点检查 ID | 要求 |
| --- | --- |
| `real_project` | exploration 且冻结真实 ISP 工况 |
| `isolated_evaluator` | 强制 sandbox，后端不可用时停止 |
| `restricted_provider` | 工程、已配置的主研和评审角色均经 JSON 网关交互 |
| `distinct_splits` | train、development、holdout 的资产摘要两两不同 |
| `independent_holdout` | 明确独立留出并声明切分维度 |
| `sample_contract` | 开发与验收样本数、单位和基线检查齐全 |
| `numeric_quality_limits` | 冻结 MAE、P99、最大误差三项上限 |
| `operator_semantics` | 支持的表示，无未解析来源端口和尺寸冲突，四类定点及状态合同均有声明 |
| `structured_design` | 强制所有可评分提案携带结构假设 |
| `required_regressions` | 至少一条必测开发回归 |
| `proxy_breakdown` | 有允许公开的基线代理分项 |
| `cost_risk_bound` | 已声明相对风险上限且基线通过 |

`process` 是默认的受信子进程模式。内置 MATF 和依赖主机第三方 Python 包的点核使用该模式。严格沙箱适配器须可在隔离环境加载，充分声明项目文件。macOS 使用 Seatbelt，Linux 使用 bubblewrap。启动探针失败时保留阻断，不自动切换模式。详细限制见 [隔离与故障](isolation.md)。

## 6. AI 如何迭代及如何复核

- 系统组从冻结图读取有序端口、层级、缓存、整数源码和 [语义与热点](semantics.md)，按原图身份检索适用算子卡。原版声明的连线、词法引用和代理模型记录的实际消费者分别保存。模型可提交整图或受支持的编辑，机制族允许 `other`。模型不能改动评分器、预算或验收数据。
- 同一批次的提案只引用原版或本组更早轮次图。失败、重复、越界、不可测提案均扣槽。系统保留实际父边与规划建议，分别计算相对父版及原版的成本。下一轮根据失败聚集、已知反例、结构重复和预测偏差选择修复、换路或收敛。direct 臂接收相同可编辑范围、门槛和候选格式，使用中性开发反馈。
- `plan.autonomy.family_coverage` 区分尝试数、实测数、过门数和刷新本轨最低成本的贡献。若两个早轮在同一结构族或同一组节点字段上都未带来有效贡献，创新与转向槽优先选择不同的未充分探索方向、热点和可证伪条件。模型仍可提交其他机制。锚点、修复槽、预算和锁定规则保持不变。详见[探索槽分配](learning.md#用反证分配探索槽)。
- `historicalGates` 计数来自同组更早轮次失败的匿名门槛，区分已通过、仍失败和未观测。它衡量门槛覆盖，不能证明逐样本重测。正式强制回归由前置清单中的逐案例读数承担。
- 分别按样本零差与受控近似维护完整前沿。总分、代理分项和误差仅在已测维度相同的集合内比较。缺测不补零。合格项须通过开发门槛且成本严格低于原版。`exact-preferred` 优先样本零差轨，没有合格零差改进时才选择近似轨。`cheapest` 合并两轨。依次按低成本、低 MAE、候选编号解同分。无合格改进时锁定原版。前沿是候选证据，最终锁定按任务卡规则重算。
- 所有组全预算结束才统一锁定。独立验收检查成本一致、画质和锁定项要求的样本精确度。失败时不尝试第二名，不把该批留出反馈到搜索。策略层的 [晋级和回退](promotion.md) 另有独立证据矩阵。

## 7. 观察、恢复、离线验收

```sh
python3 -m ispopt.workflow inspect "$RUN" --format markdown
python3 -m ispopt.workflow replay "$RUN" --group single-01 --format markdown
python3 -m ispopt.workflow verify "${RUN}-delivery" --format markdown
```

多组回放显式指定 `system-01` 或 `direct-01` 等实际组名。回放仅对历史前缀重新规划，不能测出新策略带来的收益。查看开发轨迹见 [学习与回放](learning.md)。

`auto` 返回交付路径和 `sha256sums_sha256`。将这个摘要在生成端单独保存到可信发布记录。接收端从该记录读取 `TRUSTED_SHA256`，禁止从待校验目录即时自取信任值。

交付验证通过后，`verify` 的 `calibration_queue` 列出超过冻结成本风险上限的候选。用组、候选号和图摘要关联私有测量记录，对照不确定度方法、实测相对值和上限。这些候选不能进入本次成本排名。队列为 `not_configured` 表示没有启用风险上限，`configured` 且列表为空表示没有已验证的超限读数。更换校准方法或工具后须重新冻结任务。

```sh
python3 -m ispopt.workflow verify "${RUN}-delivery" \
  --expected-sha256 "$TRUSTED_SHA256" --require-pilot
python3 -m ispopt.workflow verify "${RUN}-delivery" \
  --expected-sha256 "$TRUSTED_SHA256" --require-pilot --require-improvement
python3 -m ispopt.workflow promote examples/workflow/promotion-matrix.json
```

`verify` 的退出码 0 表示所请求条件成立，1 表示交付无效，2 表示参数错误，3 表示包有效但额外门槛未过。试点要求 v2 交付、可信外部摘要、启动条件完整、所有组独立验收通过且登记相同的实际样本集摘要。对照实验还需配对完整。试点允许合格原版。收益门要求 exploration 至少一组独立通过且保留更低成本的候选。两者都不证明 system 优于 direct。摘要校验验证交付字节与可信记录一致，不能代替签名、测量真实性审计或数据独立性审计。

最后一条命令使用随包的空证据矩阵，预期返回 `blocked` 和退出码 1，用于检查证据缺口处理。实际晋级请复制矩阵，按[策略门禁](promotion.md)填入候选和回退策略的真实身份及独立交付。

运行预授权的资格评估时，先冻结工况及候选和回退任务。campaign 在派发首个模型请求前准备整个矩阵，核对两个策略的冻结配置、三类家族来源身份、匹配工况和各任务的工程试点条件。cycle 先从封存的开发历史和继承库派生候选，再执行同一预检。重入须通过现有任务卡、身份与交付校验。交付验证会重算试点条件，矩阵晋级再评估相对 direct 的资格和相对回退的增量。单组激活清单是经验证的部署输入，交付本身仍只是已核验的测量与流程证据。软件演练可用 `python3 -m scripts.verify_qualification_cycle --full`，该命令使用固定响应、合成运算和原生沙箱。

| 现场状态 | 处置 |
| --- | --- |
| 进程退出、已有批次或部分评测落盘 | 排除并发写者，在原路径、原环境重入 `auto "$RUN"`。缓存响应不重复派发，已完成槽位不重评 |
| 提供方网络异常 | 同组同轮最多 3 次传输尝试。额度耗尽保持阻断，禁止换模型接续 |
| 开发 worker 异常 | 仅临时的超时、崩溃、不可用重试一次。每次操作留痕，常规质量失败不重试 |
| 盲验过程中退出 | 已记录的验收只读复用。开始后没有可恢复结果的验收按中断处置，禁止再次打开留出 |
| `frozen_inputs_changed`、运行时或任务卡漂移 | 先核对项目资产、适配器、依赖和工具身份，恢复完全相同版本后重入。若目标或依赖确需更改，保留旧账本，使用新的运行目录 |
| `sandbox_source_changed` | 暂存字节与冻结摘要不符。恢复原文件后重入。开发阶段复用已接收的批次，已登记启动的独立验收按中断处理 |
| 交付目录冲突或摘要不符 | 保留现场并核查受信摘要，禁止覆盖已有目录或就地改写历史 |
| 策略证据不完整 | 返回 rollback 或 blocked，不修改当前默认策略 |

## 8. 交付契约及升级

私有运行目录保管源码、提案、运行事件、完整开发记录和验收材料。可分享的 v2 交付固定为 9 个文件，分别为 `delivery.json`、`task-card.json`、`task-card.md`、`nodes.json`、`summary.json`、`report.md`、`studio.json`、`studio.html`、`SHA256SUMS`。不向目录内增添其他报告。面向客户的原始测量文件按既有权限另行保管。

- [交付身份 Schema](contracts/delivery-v2.schema.json) 和 [节点 Schema](contracts/nodes-v1.schema.json) 约束结构。节点以 `runId + nodeId` 标识，候选以运行、组、候选编号联合标识。每条父产物边绑定上游节点及其证据哈希。
- [离线核验](verification.md) 进一步交叉检查预算、父图、调用顺序、两条选择路径、反证运算、回归读数、锁定、验收、报告和内嵌视图。版本化字段驱动 [Studio](studio.md)。旧交付缺失的新证据不补造。
- 项目清单仍为 v1。自主交付为 v2，节点为 v1，私有 journalRevision 为 3。既有完整 v1 交付可独立验证，但无法取得 v2 试点资格。旧版在途运行必须使用其冻结版本，不能用新运行时接续。软件回退可从 Git 标签 `workflow-v1.0.0` 另取旧版本，保留原运行路径和环境，不重开已使用的留出。
- 纯软件发布检查使用 `python3 -m scripts.check_workflow_release`。若宿主允许原生隔离，可附加 `--require-native-sandbox` 使缺少后端成为明确失败。仓库中另用 `python3 -m scripts.check_workflow_release --check-committed dist/ispopt-workflow.zip` 核对发布包与白名单源码的成员和内容。这些测试不调用真实模型、编译候选或重开真实留出。
