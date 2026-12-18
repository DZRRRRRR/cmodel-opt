# 交付 ISP 优化流程

Workflow 2.3 的[工程接入手册](production-workflow.md)覆盖启动前确认、隔离评估、自动锁定、独立验收和九文件交付。选择 [research 策略](algorithm-research.md)后，源码算式、原版信号的冲突和实际父子对照会进入研究组的提案流程。首次评审也可以先[复核已封存的软件样例](industrial-acceptance.md)，无需执行编译器或请求模型。需要先建模、反驳和比较多种原理时，启用[七步深研](ip-research.md)。下文保留研究示例及手工排障接口。

目标是把一次结构优化做成可以接入项目、恢复运行、审核决策和重复验证的流程。工程师提供 CModel、IQ、数据和验收工具。AI 根据原版、资源热点和开发反例提出可评测的结构改动。流程交付冻结条件、实验轨迹、画质和资源证据、验收结论，以及可在浏览器打开的复盘视图。

## 默认使用自主模式

将人工决策一次性放在开搜前。工程师定义适配器能接受的修改范围、画质与资源约束、精确优先级、模型数据边界和候选预算。可先通过 `prepare` 查看任务卡，再执行 `auto RUN`。已经确认项目清单时可以直接执行 `auto RUN PROJECT --provider …`。系统自动推进全部组、锁定、验收和出包，工作台仅供观察，不承担逐轮审批。[自主模式与故障处置](autonomous-workflow.md)

单组 MATF 的三轮六槽已用真实模型完成端到端功能实测。受控脚本示例用于检查流程；暂停的配对未形成效果对照。 [单组实测记录](autonomy-validation.md)

## 跑通离线示例

在 macOS 或 Linux 的仓库根目录准备 Python 3.10+ 和 PATH 上可用的 clang++，然后执行以下命令。使用新运行目录，避免覆盖已有账本。

~~~sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
clang++ --version

bash examples/workflow/auto-smoke.sh "$PWD/.runs/workflow/auto-demo"
~~~

打开 `.runs/workflow/auto-demo-delivery/studio.html` 查看自主流程。下面保留逐阶段接口，适合定位单步故障或复现旧实验。

### 逐阶段接口

~~~sh

RUN="$PWD/.runs/workflow/demo"
bash examples/workflow/smoke.sh "$RUN"
python3 -m ispopt.workflow report "$RUN" --format markdown
python3 -m ispopt.studio --run "$RUN" --html "$RUN-studio.html"
~~~

示例模块处理一维整数窗口，使用预写本地提案脚本、真实的 C++ 编译和评测，适合验证安装、恢复和交付。脚本会把此次流程的脱敏报告写到 **demo-export**。它的结果属于流程验收。真实算法探索请替换提供方和项目清单。复现双臂路径时，使用另一个目录运行 **bash examples/workflow/smoke.sh "$RUN-comparison" comparison**。 [离线示例清单](../examples/workflow/project.json) · [对照示例清单](../examples/workflow/comparison.json)

公开 MATF 实验可以直接使用现成的架构图适配器。该清单配置两次配对，每组 3 轮，每轮 2 个槽位，共 24 次提交，使用 released 系统策略。初始化与运行命令如下。

~~~sh
RUN="$PWD/.runs/workflow/matf"
python3 -m ispopt.workflow init "$RUN" examples/workflow/matf-arch.json
python3 -m ispopt.workflow status "$RUN"
python3 -m ispopt.workflow ask "$RUN" --group direct-01 > direct-01-request.json
# 用独立模型上下文生成 direct-01-response.json
python3 -m ispopt.workflow tell "$RUN" direct-01-response.json --group direct-01
~~~

对 **direct-01**、**system-01**、**direct-02** 和 **system-02** 分别循环提交。配置适配器后可用 **python3 -m ispopt.workflow run "$RUN" --group system-01 --provider local --max-rounds 1** 单轮试跑，去掉末尾限制后继续至预算耗尽。默认没有联网调用。需要远程服务时，显式选择 **openai-compatible**，并按模型接入指南配置端点、模型和密钥。模型收到请求中的开发材料与可编辑源码，发送前按项目数据边界核对适配器。 [MATF 项目清单](../examples/workflow/matf-arch.json) · [模型接入协议和环境变量](exploration-loop.md#自动调用模型)

## 接入真实项目

先在本地用现有 CModel 复现可信参考，再写一个由工程师控制的适配器。项目清单声明每项实际使用的输入。初始化会记录文件哈希，后续修改这些输入需要新建实验。清单的策略与预算取初始化时保存的配置。

| 项目资料 | 接入工作 |
| --- | --- |
| 原 CModel 与模块边界 | 明确 C/C++ 入口和编译参数，以及帧、邻域、位深、边界规则、状态、时域依赖和输出。选择一份可校验的候选表示，例如已定义整数图或受限内核表达式 |
| 输入与原版输出 | 固定传感器和场景标签、原输入、参考输出、初始状态以及对齐规则。按独立场景或序列划分训练、开发和盲验，保留原版回放依据 |
| IQ 与实现约束 | 固定 IQ、配置范围、允许误差、吞吐、时钟、时延、带宽，以及存储口径。依赖外部数据或文件清单时，适配器核对被引用数据的身份 |
| 画质评测 | 对相同条件的原版和候选计算整图、逐场景和局部反例。对时域模块加入运动、闪光、切场与状态检查。预先确定所有硬门槛 |
| 面积工具 | 绑定工具版本、约束和评分配置，用实际命令产生分项或总代价。目标工艺综合与 LLVM 代理可各自记录，但在一次实验中保持同口径 |

适配器负责安全地验证候选对象、编译与运行声明的任务，并实现开发和独立盲验入口。通用 CLI 提供编排、账本、预算、模型通信、锁定和验收顺序。新增模块时，项目所有者审核本地 Python 适配器并在初始化时显式授权。任意 CModel 的结构化表示和正确评测仍需要适配工程，示例没有从任意 C 源码自动推导可编辑算法结构。 [适配器上手与接口](workflow-adapter.md) · [工程契约](../ispopt/workflow/CONTRACT.md)

## 组织探索与对照

工程师决定优化目标、应用范围和数据边界，并校准评分工具。先测原版的资源分项和质量，再挑需要改变的活跃计算路径。AI 应说明每个候选的父版本、替代机制、要减少和新增的资源、可能失败的场景，以及足以否证假设的实测结果。下一轮使用开发结果决定保持、回退、修复或改走其他结构。提交由完整图或局部编辑表达，模型不会指定评测分数。

单次搜索可选 **single**。团队需要判断反馈机制带来的差异时，选 **comparison**，用多个彼此独立的配对上下文。直接臂得到中立的执行、误差和成本结果，系统臂额外得到结构与反例证据。**released** 是公开的默认系统策略。MATF 可在新清单中显式选择 **planner-b** 或 **planner-c**，分别复用对应的实验规划策略。先按相同模型、同一开发评测和候选槽位控制对照条件，并记录实际调用成本和耗时。相同提交数只约束候选预算。每轮的无效、重复或画质失败也计入后续实验记录及预算。

以有限样本逐像素一致为优先时，用 **exact-preferred**。先看样本零差分支，并要求锁定的这类分支在留出也逐像素一致。以最小合格成本为目标时，用 **cheapest**，在同一预定画质门槛下选择最低成本。观察到零差属于样本证据，交付要求全域等价时需要另行证明。画质门槛对每轮保持固定。 [A、B、C 对照与局限](../benchmark/results/explore_ab/report.md)

## 手动模式下的冻结、恢复和盲验

本节仅适用于 `init` 创建的手动运行。自主任务保持同一套配置，恢复时使用 `auto RUN`，不要混用两套写入流程。

同一个运行目录承载各组的请求、候选谱系与失败证据。**ask** 返回已冻结的待提交请求，**tell** 消耗本轮槽位，包括坏格式和缺项。提供方传输失败不占槽，修复后可再次运行或用已保存请求手动提交。若已接收提案但评测中断，用 **resume RUN --group GROUP** 继续。**status** 显示阶段和进度。已经锁定的运行只继续验收或复盘。代码或数据发生变更时，用新路径初始化。

等预算对照要求全部组先完成同样的候选预算，再统一锁定每组唯一候选。独立验收使用同实验共享的盲测抽样，各组搜索请求不会得到盲测种子和原始盲测数据。需要隔离同机操作者时，把真实留出及验收动作交给相应的受控环境或独立验收方。同一用户能访问的本机目录属于工作区权限范围。

~~~sh
python3 -m ispopt.workflow lock "$RUN"
python3 -m ispopt.workflow audit "$RUN"
python3 -m ispopt.workflow report "$RUN" --format markdown
python3 -m ispopt.workflow export "$RUN" "$RUN-share"
~~~

未通过验收时，报告保留该决定并回退原版。已经完成的验收可重新读取。需要根据失败证据调策略时，在新项目清单标出策略变化，并用新实验目录和新的独立留出完成复验。常见改动包括增加整数预检、避开不可行行缓存、检查粗级信号是否参与融合、把近似误差限制在保有余量的路径。用于改方案的反例归入下一轮开发证据。分析结果时应同时看合格率、最佳成本、实际失败门槛、时域画质和种子独立性。

## 复盘与分享

打开离线 MATF 工作台，可切换 A、B、C、组别及候选，观察资源与画质曲线、算法 DAG 和父代变更，查看公开归档保留的独立验收合成帧。自己项目的视图可用 **ispopt.studio** 从本地账本生成。开发和盲验视图分开，只有完成验收的锁定项有相应读数。私有工作台导出使用化名拓扑及数值，省去原始图像和源码。缺失的数据会保留为缺失。结构和指标仍有业务敏感度，分享前请按项目约定核对。 [离线工作台 HTML](studio/index.html) · [工作台使用说明](studio.md)

**workflow export** 生成可分享的 **summary.json**、**report.md** 和 **SHA256SUMS**。其中有预算、策略、基准、候选结果、配对汇总和最终保留决定。原始 CModel、候选源码、模型文本、项目本地路径、私有输入和盲测种子留在工作目录。导出的资源代理与合成样本结果适用于本次冻结口径。物理面积、时序收敛、真实成像质量和全域等价仍各有相应验收。
