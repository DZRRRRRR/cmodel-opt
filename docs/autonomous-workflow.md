# AI 自主优化

工程师在开始前定好可修改的范围和判断好坏的规则。模型负责读原始算法、提出替代结构和解释失败，程序负责执行候选、计算指标、选择版本、盲验和交付。运行中不需要人挑父版本、修改提案、逐个确认候选或解锁留出集。

首次审阅可先[离线复核九文件交付](industrial-acceptance.md)。以下点核和内置 MATF 依赖本机受信子进程。工程项目请按[接入手册](production-workflow.md)完成 `doctor`、`prepare --isolation sandbox --require-pilot` 和 `auto RUN --require-pilot`。启动前检查不过时直接阻断。沙箱后端不可用时，程序不会自动换成受信子进程。

## 先跑一次

在仓库根目录准备 Python 3.10+、`requirements.txt` 中的依赖和支持 C++17、LLVM IR、UBSan 的 Clang。先用本地夹具检查环境，全程不调用外部模型。

```sh
bash examples/workflow/auto-smoke.sh .runs/auto-demo
```

打开 `.runs/auto-demo-delivery/studio.html`。该示例使用预写提案，执行真实的代码生成、编译、评测和留出。它用于检查流程。要让 AI 设计新算法，请使用下面的探索项目和模型提供方。

### 用模型自主探索 MATF

在已有模型配置的终端运行。OpenAI 兼容入口使用 `ISPOPT_OPENAI_URL`、`ISPOPT_OPENAI_MODEL` 和 `ISPOPT_OPENAI_API_KEY`。端点指向支持 chat completions 和 JSON 输出的完整地址。把密钥留在运行环境，项目清单和提案都不需要密钥。

```sh
RUN="$PWD/.runs/matf-auto"
python3 -m ispopt.workflow prepare "$RUN" examples/workflow/matf-autonomous.json \
  --provider openai-compatible --format markdown
python3 -m ispopt.workflow auto "$RUN"
```

`prepare` 冻结配置并复现基线，不发出模型请求。核对任务卡后执行第二条命令即启动。若清单已经审核过，可以跳过单独的预览，直接在**新目录**执行一条命令。

```sh
python3 -m ispopt.workflow auto .runs/matf-ready examples/workflow/matf-autonomous.json \
  --provider openai-compatible
```

两种写法任选其一。每次新建目录都代表一次独立实验，模型调用可能产生费用。使用本地模型时，把提供方换成 `--provider local`，将 `ISPOPT_PROVIDER_COMMAND` 设为 JSON 参数数组，例如 `["python3", "my_model_adapter.py"]`。程序每次从标准输入读一份请求，只向标准输出写一个符合请求中 `response_schema` 的 JSON 对象。模型可以自行选择新图或相对父图的编辑。完整接线见 [模型协议](exploration-loop.md#自动调用模型)。

提供方身份在准备时固定。本机身份涵盖命令、可识别的程序文件、启动目录和超时，远程身份涵盖端点、模型名和超时。恢复搜索须使用同一配置。报告公开提供方类型和指纹，原始端点、命令、密钥及模型往返记录留在运行环境。远程服务自身在同一模型名下的更新不由本机指纹控制。

| 启动清单 | 预算和用途 |
| --- | --- |
| [单组 MATF](../examples/workflow/matf-autonomous.json) | 3 轮，每轮 2 槽，共 6 次候选尝试。建议先用它检查算法如何迭代。 |
| [配对 MATF](../examples/workflow/matf-arch.json) | 两次独立配对，每次有 direct 和 system，共 24 槽。每组仅接收自己的开发证据。 |
| [自有 CModel](workflow-adapter.md) | 在受信适配器中实现候选规范化、代码生成、开发评测和独立验收，配置 `intent: exploration`。首次运行可信本机适配器时加 `--trust-local-adapter`。 |

## 启动前只决定这几件事

| 需要工程师确认的内容 | 运行中由谁判断 | MATF 中的实例 |
| --- | --- | --- |
| 原版、IQ、输入输出语义、允许变更的范围 | 适配器验证接口、拓扑、取样和整数范围 | 当前帧和参考帧为 10 位，输出维持原始栅格。模型可重构金字塔、运动判别、融合、整数函数体和缓存，不能重写评测器。 |
| 质量门、精确优先级、资源计量 | 固定评测器与选择规则 | 整图 MAE ≤ 1.65，P99 ≤ 11，最大误差 ≤ 36。固定图像探针最大差 ≤ 12。还要满足分场景、运动、闪光和粗层干预门槛。 |
| 允许发送的数据、模型或本机程序、可信边界 | 调用器按组构造请求并检查身份 | 模型能看到原图与可编辑源码、选定父图和开发证据。已提交的留出结果和留出种子不进入搜索请求。 |
| 预算、失败处理、终点 | 编排器控制组别、轮次、重试和锁定 | 无效、重复、不可测和画质越界均占槽。无合格改进时保留原版。盲验失败后不拿该批留出重新训练或搜索。 |

任务卡是冻结信息的摘要。影响产品判断的条件须先写成适配器或评测器可以执行的检查。仅写在备注中的要求不会自动成为门槛。自有项目的源文件、原始 IQ 和额外检查以项目清单与适配器为准。主观画质、设备实拍或真实工艺面积若未接入，交付时保持未验证。

## 每轮如何决定下一步

AI 接收带有有序端口和整数函数体的算法图，从输出反推依赖、边界行为和必须保持的观测。系统给出候选父版、成本分项、实际变更、最紧的质量门和开发反例。每个槽位要求模型说明改动机制、预计节省、需要保护的行为及能够否证假设的观测。程序规范化候选、编译执行并回传新证据。

| 开发证据 | 给下一轮的任务 | 需要观察的变化 |
| --- | --- | --- |
| 还没有省成本的零差版本 | 保留一条精确路线，同时给其他槽位探索新结构的空间 | 开发输出是否仍逐像素一致，目标成本项是否下降 |
| 总分明显更低，只有少数门槛轻微越界 | 从失败版本定位并修复，保留产生收益的机制 | 同一场景、探针和其他门槛是否全部回到允许范围 |
| 编译或存储调度失败且位置可识别 | 检查相关算子的位宽、端口和实际消费者 | 原因是否消失，修复后资源代价是否仍值得采用 |
| 同一门槛反复失败，或近期无效/重复比例高 | 针对不同依赖路径更换机制 | 新版本的计算、数据流或缓存使用是否发生有效变化 |
| 已有合格结果，剩余预算少或质量余量小 | 在可信父版上收敛 | 分项收益、最弱门槛和最坏样本是否仍满足约定 |

这些是选实验的策略。可用的算子、整数表达式和图结构由适配器定义，模型不必从固定优化模板中挑选。原始规划器建议、自动任务分配和模型实际选用的父图分别记录。自动引导只用于系统臂，direct 臂继续使用中性反馈。旧版 A/B/C 对照验证的是当时的规划策略，不能代替对新决策逻辑的对照。

`exact-preferred` 先选开发集上逐位一致且低于基线成本的合格项。没有这类改进时才考虑合格的受控近似。锁定精确轨后，盲验也要求样本逐位一致。`cheapest` 在通过冻结门槛且低于基线的候选中选择最低成本。若项目禁止任意误差，应在适配器中将允许误差设为零。样本零差不能替代全输入域的等价证明。

## 运行、恢复和交付

在另一终端执行 `python3 -m ispopt.studio.watch .runs/matf-auto` 可选看进度。关闭网页不会中止优化。对照任务按组推进，各组完成相同槽位后才统一锁定。所有锁定完成后按承诺打开一次独立留出。验收完成后流程终止，模型不再参与选择。

| 情况 | 自动处置 |
| --- | --- |
| 模型返回了一批错误或缺项提案 | 记失败、扣槽，并在下一轮调整。 |
| 提供方传输失败 | 在同一轮复用请求，最多 3 次尝试。耗尽标为 `provider_retries_exhausted`，再次执行仍受原上限约束。 |
| 进程退出或机器重启 | 在相同环境执行 `python3 -m ispopt.workflow auto RUN`。已保存的批次继续评测，已落盘的盲验不重新执行。若中断发生在独立评测已启动但结果尚未写入时，按中断回退处理。 |
| 冻结资产或提供方发生变化 | 阻止按新配置继续旧实验。要改变目标、模型或门槛时用新目录。 |
| 盲验失败或中断 | 按原版回退规则记录处置，保留失败证据。明确区分执行完成、验收通过和实际保留项。 |
| 已交付任务再次执行 | 核对已有交付包，不再次生成候选或测量。冲突目录不会被覆盖。 |

并发启动同一任务会返回 `already_running`。自主运行禁止用旧的 `ask`、`tell`、`run`、`resume`、`lock`、`audit` 补写。遇到重试耗尽、冻结配置变更或外部批次时，保留原运行记录，若需改变条件，审核后从新目录开始。

运行目录含有源码、模型提案、开发证据与受控验收材料，请留在授权环境。编排记录保存组别、轮次、实际发送的规划、尝试和结果；新运行还核对收到的批次与账本中的槽位。默认交付目录为同级的 `RUN-delivery/`，只输出脱敏证据。

| 文件 | 可以复核的内容 |
| --- | --- |
| `task-card.md`、`task-card.json` | 启动条件、模型接入方式、冻结门槛摘要、候选预算 |
| `nodes.json` | N0–N11 证据及父节点引用、提案调用、逐槽读数、回归、成本风险、前沿和验收身份 |
| `studio.html`、`studio.json` | 自主决策、候选谱系、算法 DAG、资源、画质和最后处置 |
| `report.md`、`summary.json` | 逐组过程与最终结论，配对模式下还包括可比性和未配对原因 |
| `delivery.json`、`SHA256SUMS` | 本次交付身份与内容校验 |

交付意味着已经写出结果和证据。是否有可采用的算法改进，要看 `acceptance.outcome`、`retained` 和 `saving_pct`。不同工具、配置或工况的面积读数按 [面积接口](area-interface.md) 单独检查。平台不会自动部署候选、替换工程源码或更新团队默认策略。

## 只读复核

```sh
python3 -m ispopt.workflow inspect "$RUN" --format markdown
python3 -m ispopt.workflow replay "$RUN" --group single-01 --format markdown
python3 -m ispopt.workflow status "$RUN"
python3 -m ispopt.workflow report "$RUN" --format markdown
python3 -m ispopt.workflow verify "${RUN}-delivery" --format markdown
python3 -m ispopt.workflow verify "${RUN}-delivery" --expected-sha256 "$TRUSTED_SHA256"
```

`inspect` 读取已保存的进度和恢复建议。`replay` 只基于本组每轮此前的开发证据重算建议，按实际组名替换 `single-01`。`status` 查看实验阶段和各组轮次。即使因机器重启未写入阻断事件，仍可用同一环境重入恢复。

仅有交付目录时可以单独执行 `verify`，无需模型、私有账本或评测器。`TRUSTED_SHA256` 来自生成端独立保存的 `sha256sums_sha256`。区分 `acceptance.status` 的执行状态与 `acceptance.outcome` 的验收结论。配对中另查 `comparison.unpaired`，缺少完整可比配对时不报告总体收益。

工程试点的接收作业需在最后一条命令加 `--require-pilot`，检查任务卡、外部摘要、所有组的独立验收和实际样本集身份，对照运行还要完整配对。另加 `--require-improvement` 可检查至少一组探索结果保留了更低成本的候选。两者都不能代替[策略晋级门禁](promotion.md)。[完整退出码与证据边界](verification.md)

旧版真实模型已完成一套三轮六槽 MATF 单组功能实测，记录包括候选、盲验和幂等重入。封存的旧版交付仍可按原版本核验，不会补写新版证据。脚本示例验证编排，暂停的配对未形成效果比较。 [MATF 自主流程单组功能实测](autonomy-validation.md)
