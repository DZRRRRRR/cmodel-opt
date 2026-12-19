# 用公司 CModel 面积预测器优化 Bayer 去马赛克

这个增补包把面积预测、专项画质、多个候选的取舍和一次独立验收接到 Workflow 4.1。先看[可离线打开的候选对照](../../docs/studio/bayer-tradeoff.html)。其中的 C 程序、RAW 和面积分数都是合成样例。每一帧的 PSNR 与专项读数来自程序实际输出。

## 一份可以下发的任务书

> 优化 Bayer 去马赛克。冻结原版 CModel、IQ、输入输出格式、吞吐、时序与存储边界。在同一公司预测器、版本、IP 范围和约束下，预测面积相对原版降低至少 34%。同一 RAW、IQ、Bayer 相位和有效区逐帧对比原版线性 RGB，PSNR 严格大于 50 dB。保留原 IP 的所有检查，增加中性边缘伪色、拉链纹、细节偏差、CFA 实采点和边界检查。
>
> 先保留逐位一致路线，再挑战方向判别、插值重建和行缓存的设计假设。围绕同一瓶颈提出至少两种不同原理，先在共同输入域找反例，再交给工程实现。在开发集保留三类候选，分别找出严格画质下最大降幅、达到面积目标所需的最小画质让步、以及允许范围内的最大降幅。报告每一步多省多少面积、最差画质损失多少、具体违反哪些门槛。未经预授权的超限候选只供研究。锁定后仅验收一个版本，失败回退原版。

这里按**相对原版降低 34%**处理，即候选预测值不大于原版的 0.66 倍。工具只输入 CModel 并输出预测，因此结论只到预测面积。实际布局布线面积还要用同范围、同约束的后端报告单独核验，见[面积接口](../../docs/area-interface.md)。

把任务写入 [task.json](task.json)，把画质规则写入 [quality.json](quality.json)。下面的命令从两份文件生成任务书和可并入项目清单的研究配置。换成公司的文件时，两条命令都可追加 `--task 私有目录/task.json --quality 私有目录/quality.json`。

```sh
python3 -m examples.bayer_acceptance brief
python3 -m examples.bayer_acceptance brief --project-fragment
```

配置片段指定单组、研究策略、深研主流程和按排序成本选择。它还需要合入项目的实际资产、适配器和预算。主研建议用 Astra，审查员使用独立会话，工程实现建议用 Sol。[内网模型配置](../../docs/lead-research.md)决定实际使用的模型。任务书向模型表达意图，最终约束由冻结的可信适配器执行。改变参数后要重新生成任务书并开新运行。

## 先看结果怎样取舍

下面是[五个固定候选](demo/README.md)在相同开发帧上的测量。最差 PSNR 是必检的逐帧联合及通道 PSNR 中的最小值。原始面积分数预先指定，用来验证决策逻辑。

| 候选 | 预测降幅 | 最差 PSNR | 与上一前沿候选相比 | 怎么处理 |
| --- | ---: | ---: | --- | --- |
| c001 | 31% | 50.247 dB | 严格版本 | 画质过线，面积差 3 个百分点 |
| c002 | 35% | 49.871 dB | 多省 4 个百分点，损失 0.376 dB | 达到 34% 所需的最小让步，比 50 dB 低 0.129 dB |
| c003 | 42% | 49.614 dB | 再多省 7 个百分点，损失 0.257 dB | 适合愿意进一步让出画质余量的项目 |
| c004 | 37% | 49.614 dB | 与 c003 画质相同 | 面积更大，被 c003 支配 |
| c005 | 50% | 91.460 dB | CFA 实采点超限 | 硬性拒绝，不参与取舍 |

**第一步先修复，不急于降标。** c002 保住 34% 目标还有 1 个百分点的面积余量。对每个必检帧或通道，令 `N` 为样本数，`P` 为满量程，`SSE` 为平方误差和。要严格大于 50 dB，整数 SSE 至多为 `floor((P² × N − 1) / 100000)`。报告根据最紧张的分项给出所需降幅。这个数字是修复目标，不保证算法能达到。优先把原精度加回误差集中、贡献最大的分支，再重测全部开发场景。若没有能接近目标的可用版本，保留严格版，转向能消除运算或状态的其他原理。搜索没有找到满足条件的候选，不能推出优化在数学上不可行。

**第二步按已批准的规则取舍。** 本例对 PSNR 预留两个可选档位。所有 Bayer 专项、覆盖要求和原 IP 否决条件在每一档都有效。两个可选档默认为关闭。各数值是策略初值，需由项目在启动前确定。

| 请求的 `profile` | 每个必检 PSNR | 最低预测降幅 | 参与排名时扣除 | 默认 |
| --- | ---: | ---: | ---: | --- |
| `strict` | > 50 dB | 合格改进均可保留，达标另查 34% | 0 | 开启 |
| `near` | > 49.8 dB | ≥ 34% | 3 个百分点 | 只分析 |
| `stretch` | > 49.5 dB | ≥ 40% | 7 个百分点 | 只分析 |

- 要把 50 dB 当成硬约束就保持默认。可以研究越线版本，最终只会保留符合严格条件的改进或原版。
- 若产品只需要 34%，且项目认可 49.8 dB 的风险，可只开放 `near`。在本例开发记录上，c002 的排序净降幅为 35 − 3 = 32%，略高于严格版本的 31%。这一步是开发推算，未对 c002 做第三次盲验。
- 两档都开放时，c003 的排序净降幅为 42 − 7 = 35%，胜出。其实际预测值为 58，原版为 100，**实际预测降幅仍是 42%**。两次独立软件演示分别锁定 c001、c003，各验收一次。不能查看留出后再改变规则或从同一留出挑第二名。
- 若所有可分析的候选都达不到 34%，`target_best_quality_id` 为空。报告仍列出严格最佳、最大预测降幅和差额。缺少达标版时不会自动下调项目目标。质量失败不能用面积抵消。

排序成本为 `候选预测值 + 原版预测值 × reserve_pp / 100`。它表达项目愿为更好画质保留的面积余量，不代表预测器的不确定度。按 `selection=cheapest` 最小化排序成本，成本相同按开发 MAE 和候选编号排序。选择 `exact-preferred` 会优先锁定有收益的逐位一致候选，即使近似路线降幅更高。项目若掌握预测器的历史误差，应在正式运行前确定额外的面积余量和最低收益，避免根据预测噪声作出取舍。

**启用前置授权**时，在私有 task.json 的 `tradeoff.baseline_value_decimal` 填入预测器返回的原版 `value_decimal` 字符串，再将选中档位的 `authorized` 改为 true。预检会重测原版并核对数值。配置中的档位按 PSNR 严格递减、最低降幅不降、排序预留量严格递增排列，PSNR 支持 0.1 dB 步长。档位最低降幅不得低于任务目标。仅需严格版时可移除整个 `tradeoff`。每个候选在测量之前选择档位，未写则使用 `strict`。未知档位报错，未授权请求退回严格判断。原始质量证据始终保留 50 dB 的结果。

## 离线安装和演示

源码仓库已包含两个模块。使用 ZIP 时，将基础包、增补包和各自的校验文件放在同一目录。解压到一个新的共同父目录。增补包只增加示例和离线报告，不改变 4.1 运行时。需要 Python 3.10+、NumPy 和 pycparser。C 样例另需可用的 `cc`。依赖应从获准的内网介质安装。

```sh
shasum -a 256 -c ispopt-workflow.zip.sha256
shasum -a 256 -c ispopt-bayer-acceptance.zip.sha256
unzip -q ispopt-workflow.zip
unzip -q ispopt-bayer-acceptance.zip
cd ispopt-workflow
python3 -m pip install --no-index --only-binary=:all: --find-links "$WHEELHOUSE" -r requirements.txt
python3 -m examples.bayer_acceptance.demo .runs/bayer-choices --scenario portfolio-authorized
```

打开 `.runs/bayer-choices/bayer-report.html` 即可查看。另有 `portfolio`、`pass`、`area-shortfall` 和 `cfa-fail` 四个场景。每次演示用新目录。演示使用固定提案和受信的本机进程，能检验 C 编译、评测、排序、锁定、一次独立验收、回退和离线交付。它既不调用模型，也没有测量公司的算法收益。不要在真实任务中使用读取注释分数的演示预测器。

## 接公司面积工具

先确认一条脱敏命令和一份脱敏输出。核对版本、输出单位、工艺或映射库、目标频率、吞吐、图像宽度、缓存和 SRAM 是否计入、IP 边界。原版和候选使用同一套定义。公司源码、图像、路径、依赖和凭据均保存在受控环境。

1. 将 [predictor.company.example.json](predictor.company.example.json) 复制到私有目录。命令数组中的 `{cmodel}` 是一个真实 CModel 文件路径，`{report}` 是本次生成的 JSON 报告路径。命令在配置目录运行，不使用 shell。多文件工程可以让入口文件引用冻结的依赖，或由受信包装器展开文件清单。把所有影响结果的头文件、宏、库和包装器纳入项目依赖与身份检查。
2. 按[报告样例](company-report.example.json)配置 `value_path` 和 `report_identity_paths`。示例的 `["prediction","area","value"]` 读取嵌套数值，`unit` 使用工具原生单位。报告若只有数字、文本或 CSV，由本地包装器解析指定字段并写成 JSON。不要用第一条能匹配的数字或默认 0 兜底。样例的 `metadata.example=true` 只用于说明格式，真实模式会拒绝它。
3. 将模板中的工具名、版本、统计范围和约束 ID 全部替换成公司实际值。示例的 `abc` 是可替换的依赖占位，改为真实依赖及 SHA-256，没有此依赖时删去相应条目。报告没有提供的身份字段可以从映射中去掉，结果将区分配置声明和报告核对。不要把仅在配置中自报的版本当成独立验证。
4. 用同一原版作为两侧输入可先检查重复性。此时预计降幅为 0，命令返回 1。若两次预测不一致、命令超时、输出非法或身份漂移，返回 2。然后用一个已知候选检查口径和方向。目标比较使用报告中原始十进制数值，不靠展示舍入。

```sh
python3 -m examples.bayer_acceptance predict \
  --config private/predictor.json --baseline private/original.c \
  --candidate private/candidate.c --target-pct 34
```

查看 `baseline_area.value_decimal`、`candidate_area.value_decimal` 和 `area.passed`。这只检查预测，不产生画质或交付结论。工具应给同一输入稳定的预测。若原生流程有随机性，在包装器中冻结版本、种子和重复统计规则。开发和验收的预测不同会触发一致性检查。

## 把画质要求落实到每个样本

支持 8–16 位解包整数。RAW 位深由 task.json 的 `raw_bit_depth` 指定，线性输出位深由 quality.json 的 `bit_depth` 指定。可以使用 RAW12 → RGB10。完整去马赛克用 `operator=bayer_demosaic`、`mode=rgb`，数组为 H×W×3、RGB 顺序。独立绿通道插值用 `operator=bayer_green`、`mode=green`，数组为 H×W，伪色标记为不适用。对齐像素、裁切、黑白电平和数值域，不能把不同曝光、不同裁切或经过显示变换的图像直接比较。裁切后按左上角更新 CFA 相位。

**基础门槛**按原版线性输出逐帧计算 `10 log10(P² × N / SSE)`，满量程为 `2^bit_depth − 1`。严格 50 dB 由整数不等式判定，等于 50 失败。完全一致时 JSON 使用 `db=null, exact=true`。默认额外要求 R、G、B 三个通道分别过线，避免单色退化被联合 PSNR 掩盖。若产品只要求联合 PSNR，可以在冻结前关闭 `require_channel_psnr`，通道值仍保留。

**专项门槛**用原版建立掩膜，残差为候选减原版。码值按输出满量程折算到 10 位。P99 采用最近秩。每帧有覆盖就分别检查，汇总取各帧最差，不能用均值冲掉单帧错误。

| 检查 | 计算对象 | 示例 P99 / 峰值上限 |
| --- | --- | ---: |
| 中性边缘伪色 | 原版中性十字邻域的强边缘上，残差 RGB 最大值减最小值 | 2 / 6 |
| 拉链纹 | 原版 G 梯度确定边缘切向，沿水平、垂直及两种斜向算残差二阶差分绝对值的一半，取最大通道。斜向合并统计 | 2 / 6 |
| 纹理与细节 | 原版高频区域中，残差四邻域拉普拉斯绝对值的四分之一，取最大通道 | 3 / 8 |
| CFA 实采点 | 每种颜色和对应 2×2 相位上，与原版该颜色输出的绝对差，分别检查两种 G 相位 | 0 / 0 |
| 边界 | 有效图最外一圈的最大通道绝对差，角点只计一次 | 3 / 8 |

这些是**相对原版的工程守护指标**。它们无法单独证明相对真实场景的重建准确度。除了指定的 50 dB 和 34%，逐通道要求、掩膜、专项限值、档位及覆盖量都是建议初值。先用人工认可的正常样本和可见缺陷样本检验误报、漏报，再在启动前冻结。不可根据盲验结果回调门槛。如有线性 RGB 真值，可另外保留真值侧的质量检查。

开发集和留出集都应覆盖水平、垂直、双斜线、彩色周期细纹、中性硬边、暗光、高光、饱和、边界等场景。按独立拍摄批次隔离，不能把相邻连拍或同一张图的变换当成独立留出。演示的四张合成帧和 `min_support=8` 只检查接线。生产前修改 `required_patterns`、`required_scenes`、最低帧数和支持像素数。仅支持 RGGB 的 IP 可只声明 RGGB。场景要求与相位要求分别按集合检查，不会自动穷举二者的笛卡尔积。精确重复 RAW 可以检测，近重复、错误场景标签、IQ 一致性仍由项目数据治理和适配器负责。

已有成对输出时，按 [pairs.example.json](pairs.example.json) 准备相对路径的本机整数 `.npy` 文件。每条记录包含原始 RAW、原版、候选、去标识化帧号、场景和排列。预检按帧读取，禁用 pickle。

```sh
python3 -m examples.bayer_acceptance check-images --pairs private/pairs.json \
  --task private/task.json --quality private/quality.json \
  --json private/development-check.json
```

预检只反映开发图的原始严格质量，不调用预测器，也不能替代独立验收。

## 接到真实 IP 的自主闭环

先按[适配器契约](../../ispopt/workflow/CONTRACT.md)实现公司的 CModel 编译运行和候选合法性检查。[本地样例适配器](demo/adapter.py)展示了各方法的调用关系。它只运行预先审查的固定 C 文件。真实项目需要把候选图安全地映射到实际编译的代码，不能直接把演示的 C 文件白名单当成 AI 源码编辑器。

将 `__init__.py`、`gate.py`、`quality.py`、`predictor.py`、`tradeoff.py` 放到私有项目里的 `gate_bundle/`，在 `assets.dependencies` 登记这些文件、`task.json` 和全部工具、源码依赖。用 `assets.quality` 和 `assets.area_tool` 指向实际策略和预测器配置。[示例项目](demo/portfolio-project.json)展示了文件角色，正式项目应使用自己的资产、`intent=exploration` 和生成的研究配置。适配器装载项目内模块的方法见示例中的 `create_adapter`。

```python
# 在受信的项目适配器初始化中执行。gate_type 是项目冻结的 BayerGate 类。
self.gate = gate_type(root / assets["quality"], root / assets["area_tool"], root / "task.json")
bayer = self.gate.objective()
self.objective = {
    **ip_objective,
    "cost_model": bayer["cost_model"],
    "quality_limits": {**ip_objective.get("quality_limits", {}), **bayer["quality_limits"]},
    "quality_rules": {**ip_objective.get("quality_rules", {}), **bayer["quality_rules"]},
}

# 在 identity() 中保留原有编译器、开关和库身份，同时增加 gate。
return {**ip_identity, "gate": self.gate.identity()}
```

对每张图先执行原版与候选，再把原始数组交给统一评测。可传入生成器。每个图像记录包含 `id`、`scene`、`pattern`、`raw`、`reference` 和 `candidate`。这里最后三项是 NumPy 数组。原始画质检查通过 `existing` 合并，至少提供布尔值 `passes`、`exact`。旧面积工具的资源分解和置信度不会移植到新工具。若已有项目将 50 dB 硬编码在额外检查中，它仍有否决权，想按预授权放宽 PSNR 时应在冻结前统一这条规则的执行位置。

```python
evaluation = self.gate.measure(
    executed_cmodel_path, frames, stage=stage, existing=ip_checks,
    profile=normalized_graph.get("profile", "strict"),
)
```

| 适配器方法 | 调用及返回 |
| --- | --- |
| `normalize(graph)` | 校验可编辑范围并保留图顶层 `profile`。同一图和档位在开发、锁定和验收中保持不变 |
| `baseline()` | `stage="baseline"`，原版必须在固定开发输入上逐位复现黄金输出，返回原版图和评测 |
| `evaluate(graph)` | `stage="development"`，所有候选使用同批开发 RAW 和原版输出。返回评测，包括未过线的实测值 |
| `audit(graph_or_none, seed)` | `stage="audit"`，锁定后才读取独立样本。原版回退路径的图可能为空。返回评测和实测帧数 |

适配器必须确保预测器收到用于生成候选图像的同一份源文件。不得允许模型编辑评分器、策略、IQ、参考结果、候选档位授权或数据清单。研究策略可取得获准的开发数字，例如 CFA 峰值超差和 PSNR 缺口。详细帧记录、RAW 摘要和验收样本不会经此增补包的画质反馈发送给研究模型。对可见源代码、图和自有适配器的额外字段仍需按项目审核。控制数据规模，确保单次详细评测未超过工作进程的消息上限。

```sh
RUN=.runs/demosaic
PROJECT=private/project.json
python3 -m ispopt.workflow prepare "$RUN" "$PROJECT" \
  --provider openai-compatible --trust-local-adapter --format markdown
# 一次性确认资产、规则、档位、模型、可编辑范围及预算后启动
python3 -m ispopt.workflow auto "$RUN"
python3 -m examples.bayer_acceptance report "$RUN" \
  --json private/bayer-report.json --html private/bayer-report.html
```

已预授权例外、并且流水线明确接受此类交付时，在最后一条命令加 `--accept-authorized`。该开关只控制退出码，不会给未授权的版本补发许可，也不会修改 `target_met`。不需要人工在搜索中途选版本。运行时或结束后可以在另一个终端执行以下命令，读取当前开发记录中所有已成功测量的方案。该命令不发模型请求，不运行评测，不打开留出文件，结果标记为 `development_only`。

```sh
python3 -m examples.bayer_acceptance frontier "$RUN" --json private/frontier.json
```

`portfolio.frontier_ids` 按面积降幅从小到大排列。前沿只考虑未违反硬条件、位于配置的 PSNR 探索范围、相对基线有改进的候选。若一个方案在最差必检 PSNR 与降幅上都不优于另一个，就不再占用前沿位置。其他画质指标保持硬性约束。相同观测点按 MAE 和编号选代表。前沿可以包含未授权候选，`eligible` 才说明是否可进入当前选择。相邻两点的 `steps` 记录额外降幅和 PSNR 损失。逐位一致对应无穷 PSNR，与有限值的差记为 null。

### 如何读取最终结论

| 字段 | 含义 |
| --- | --- |
| `target_met` | 原始 50 dB、专项和额外 IP 检查在开发与独立验收均通过，且保留版本达到原预测降幅目标 |
| `approval_met` | 原要求通过，或严格按照冻结的预授权档位达标 |
| `decision=authorized_tradeoff` | 例外档通过，原始目标仍为 false。报告同时展示原始失败项 |
| `decision=area_shortfall` | 画质合格并保留改进，降幅未达目标。不可当作达标交付 |
| `locked_id`、`retained_id` | 独立验收对象和最终保留版本。拒绝后保留 original，`retained_saving_pct` 为 0 |
| `area.saving_pct`、`ranking_cost` | 前者为锁定版本的原预测降幅，后者为 Workflow 排名用成本。开启预留量后，通用工作台的 cost 和 saving_pct 只能按排序口径解释 |
| `quality`、`strict_quality_passed` | 前者为锁定版本独立样本上的原始 Bayer 证据，后者还合并额外 IP 检查。两者都不代表全域等价 |

`predict`、`check-images`、`report` 的退出码 0 表示对应检查通过，1 表示有效测量未达条件，2 表示输入、执行或证据有误。`predict` 和 `report` 对演示预测默认返回 3，演示测试显式传 `--allow-fixture` 后再按结果判定。不要在生产使用该开关。只读的 `frontier` 成功返回 0，不表示通过验收。

`report` 使用私有运行目录和已封存的同级 `RUN-delivery`。移动了交付包可传 `--delivery`。多组选定 `--group`。可用 `--expected-sha256` 固定由独立保管人取得的原始 Workflow SHA256SUMS 摘要。重新生成报告只核对既有记录，不重跑盲验。公开交付摘要没有签署新增的全部私有逐帧数据。私有 JSON 的 `report_sha256` 是去掉该字段后按排序键紧凑序列化的摘要，若需防止整体替换，应在受控系统单独留存该摘要和原始工具报告。输出到已存在的私有目录，用新文件名，放在封存目录以外。

**部署边界。** 受信 process 示例使用 NumPy、公司外部程序或 C 编译器。4.1 原生沙箱需要部署方提供审查过的可用依赖、隔离和执行环境。样例没有取得生产隔离或芯片签核资格。不要在无隔离的受信插件内执行任意模型生成的本机程序。详见[隔离说明](../../docs/isolation.md)与[生产接入手册](../../docs/production-workflow.md)。
