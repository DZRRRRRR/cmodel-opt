# 策略晋级与回退

[Workflow 4.1](workflow-4.1.md)支持预注册竞争实验、迁移复验和可恢复的双策略资格评估。[打开合成深度研究工作台](studio/research-deep.html#research)。

`promote` 从外部可信摘要已校验的 v2 对照交付生成离线决策。候选和回退策略先分别验证相对 direct 的资格。两者合格后，继续检查候选相对回退策略的增量。增量通过返回 `promote`。回退策略合格而候选资格或增量未过返回 `rollback`。回退策略失去资格时返回 `blocked`。报告包含两策略的证据缺口、适用时的 `incumbent_comparison` 和选中策略身份，可供发布流程读取。

```bash
python3 -m ispopt.workflow promote examples/workflow/promotion-matrix.json
```

退出码 0 表示晋级，1 表示回退或阻塞，2 表示输入矩阵无法解析。新矩阵使用 `version: 2`。`promote` 仍可读取 v1 矩阵，两个版本应用相同的增量门禁。矩阵提供 `candidate` 和 `fallback` 两个策略对象，每个对象有 `strategyHash`、`providerFingerprint` 和 `deliveries`。交付数组中的每项只有 `path` 与 `sha256`。相对路径以矩阵所在目录为基准。`sha256` 是从受信的独立渠道收到的 `SHA256SUMS` 文件的 SHA-256。收益、质量和失败率均从核验后的交付重算。可先用空交付数组检查覆盖缺口。

[随包矩阵](../examples/workflow/promotion-matrix.json)使用占位摘要和空交付数组，预期判定为 `blocked`，退出码 1。正式使用时复制到受控目录，将两组身份分别换成各策略已核验交付中 `task-card.json` 的 `identity.strategyHash` 和 `provider.fingerprint`。每项交付的 `path` 指向完整九文件目录。发布方与接收方分别保管证据和可信摘要。

## 冻结工况声明

可信适配器在初始化前通过 `objective.qualification` 登记工况。v1 允许以下字段。

| 字段 | 值 |
| --- | --- |
| `version` | 整数 1 |
| `moduleId` | `matf`、`denoise`、`sharpen`、`color`、`resize`、`motion` 或 `other` |
| `originalFamilyHash` | 同一真实模块跨尺寸和位深共享的固定 SHA-256 家族身份 |
| `tier` | `real-isp` 或 `fixture` |
| `bitDepth` | 8、10 或 12 |
| `width`、`height` | 正整数像素尺寸 |
| `resolutionClass` | `primary` 或 `unaligned` |
| `alignment` | 2–256 的原有块对齐要求。非整倍数工况至少有一维无法整除 |
| `dataSplit` | `unseen-module` 或 `development-module` |
| `independentHoldout` | 是否独立留出的布尔声明 |
| `scenes` | 零个或多个 `flat`、`texture`、`edge`、`low_light`、`noise`、`motion`、`scene_cut`、`boundary`、`extreme` |
| `holdoutSplits` | 零个或多个 `scene`、`device`、`version`、`time` |

审批人应按已冻结的数据划分核实声明。工况只有枚举、数字和摘要，交付无需暴露原始帧或数据集标识。门禁要求任务卡中的语义分辨率来自实际使用的代理配置或代理测量，且宽高与工况一致。只有工况声明或存在分辨率冲突时会阻塞。任务卡另有位深或代理栅格时，这些字段也必须一致。

## 完整预检与来源隔离

`evolve campaign` 冻结计划、成对清单、策略和提供方身份。正式探索评估在首次模型派发前准备全部槽位，运行沙箱探针、复现基线并检查试点准入。每一对候选和回退任务以冻结的工况、输入、评估器、目标、基线、质量门槛、选择规则、工程预算、研究简报、研究行动上限和角色身份匹配。`evolve cycle` 从核验的开发历史生成策略，再进入同一预检。重入时重新校验冻结输入、准备任务卡与交付摘要。

开发来源固定三类身份，即 `originalFamilyHash`、原始文件摘要 `identity.sources.original` 和实际规范化基线图摘要 `identity.baselineHash`。历史回放与继承库都计入来源，即使没有程序被保留。评估任务使用 `unseen-module`，其家族、原始文件和基线图均须与参与策略形成的对应来源集合分离。缺少完整来源会阻塞带库策略的评估。评估矩阵内同一原始文件或规范化基线也只能归属一个模块和家族组合，更换家族标签不能再计作独立家族。评估前和读取封存交付时都会核对这些身份。不同摘要仍可能指向近似或相关的实现与数据，需通过项目审查确定划分。

## 决策门槛

- 交付必须是 `exploration`、具有完整配对并通过外部摘要验证的 v2 交付。比较两臂使用相同的实验协议与预算，工况必须是未用于调参的真实模块，执行模式须为 `sandbox`。每份交付还须通过由 v2 验证器重算的工程 readiness 门槛。缺少或未通过 readiness 的交付会显示晋级缺口。
- 至少两种不同模块类别参与验证。同一模块类别的多个家族哈希只计为一种。每个模块至少有两个位深，且这两个位深各自覆盖同两种主尺寸和一个不同的非整倍数尺寸。场景和留出切分也须覆盖各自列出的维度。每个参加晋级统计的冻结工况协议须有至少两个独立交付。重复提交同一交付、复用留出承诺或在同一策略内复用验收样本集都会阻塞晋级。
- 两臂每对均须通过独立验收，且系统臂的留出 MAE、P99 和最大误差均不能高于配对的 direct 臂。direct 验收逐样本精确时，系统臂也须精确，即使面板上三项误差都显示为零。按模块比较评估失败率、无效提案率、评估 worker 基础设施失败率和 provider 失败率，要求系统臂均无上升。worker 的失败率包含重试后恢复的失败，分母为 worker 调用次数。有完整证据的结构指纹覆盖不能下降，系统应有至少两个不同结构指纹。
- 每个交付内多个同一留出的配对先求平均，随后以独立交付为样本，报告系统相对 direct 的保留代理节省差值、样本均值、样本方差、最差模块和双侧 95% Student t 区间。每个模块平均差值和合并区间下限均须大于零。区间依赖交付级独立和均值近似正态，保留成本采用各实验冻结的代理单位。

### 相对回退策略的增量

- 两个策略须覆盖相同的工况与冻结配置分层。每层两侧交付数量相同，且每侧至少两份。以独立交付为统计单位，先平均该交付内 system 臂的保留代理节省率，再计算候选减回退的差值，单位为百分点。
- 同一层两侧样本集清单完全相同则逐样本集配对；两侧清单完全分离则采用独立样本差值。部分配对、跨层复用同一验收集、同一留出承诺对应不同验收集以及层数或交付数不匹配均会阻断增量判定。
- 各匹配层等权。用层内方差构造双侧 95% 区间，自由度按 Welch–Satterthwaite 近似。下限须严格大于零。每个家族内，候选的平均保留节省和相对 direct 的平均优势均不得低于回退策略。质量检查覆盖验收非精确率和 MAE、P99、最大误差的均值与最大值，配对层逐对检查，独立层按各自的交付集合检查。

`promote` 只读取交付并输出报告。`evolve activate` 以及成功完成的 campaign 或 cycle 可依据核验决策写出单组项目清单，并核对选中的策略身份。生产默认项和硬件投产仍由项目方按自身发布流程处理。可运行原生沙箱合成软件检查 `python3 -m scripts.verify_qualification_cycle --full`，夹具使用固定响应和合成点运算，不代表真实模块独立性或硬件收益。

## 验收样本集身份

审计适配器在其验收测量的 `diagnostics.sample_set_hash` 中登记实际使用的样本集 SHA-256，格式为 64 位小写十六进制。用实际样本内容生成规范记录，确定性排序后计算摘要，并保留样本的重复次数。每个时序样本内部保留帧序和必要的序列边界。摘要不加种子、运行编号或候选输出。公开交付在 `summary.groups[].acceptance.sample_set_hash` 和 `nodes.trace.audit[].sampleSetHash` 中引用同一摘要。见[标准库实现](../examples/workflow/sample_identity.py)与[适配方法](production-workflow.md#验收样本集身份)。

同一交付的所有组须具有相同且有效的样本集摘要。同一策略的不同交付须使用不同样本集。不同种子仍可能抽得同一批样本，因而留出承诺和样本集身份都要检查。摘要的内容来源由可信的审计适配器保证。样本集摘要相异能排除整集完全重用，仍须按预注册方案控制交付间样本重叠和其他相关性。

旧 v2 或软件演示可继续用 `verify` 校验。有晋级意图的交付缺少样本集身份时会报告 `requires_independent_holdout_sample_set`，重复样本集则返回 `reused_holdout_sample_set`。真实跨模块晋级需要预注册工况下的独立对照交付。
