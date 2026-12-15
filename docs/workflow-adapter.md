# 接入新的 ISP 模块

下面的点核示例使用受信子进程。接入工程试点时，按[软件接入手册](production-workflow.md)在 `adapter.objective` 声明图语义、三项误差、样本数量与单位、必测开发回归、成本不确定度和实测工况。使用[强制沙箱](isolation.md)隔离开发与验收。开发阶段不能依赖留出文件，模型只能通过已批准的 JSON 网关接收授权材料。

`examples/workflow/` 提供一个 10 位黑电平校正、3/2 增益和饱和的点算子。它使用真实 C 编译和独立资源计费。离线提案由固定程序产生，用来验证实验流程。

在仓库根目录预装 `requirements.txt` 中的依赖，并让支持 C++17、LLVM IR 和 UBSan 的 `clang++` 在 PATH 上。从空白运行目录开始：

```sh
bash examples/workflow/smoke.sh /tmp/isp-point-single
bash examples/workflow/smoke.sh /tmp/isp-point-paired comparison
```

两条命令各自初始化、搜索、锁定、独立验收和导出。报告位于运行目录旁的 `*-export/report.md`。配对模式给两臂相同的预写提案，因而可验证配对和分组隔离。它无法度量模型或规划策略的相对效果。

也可以从仓库根目录使用放在仓库外的示例副本。保留清单中的相对资产路径，用第三个参数传入副本目录。

```sh
workspace="$(mktemp -d)"
cp -R examples/workflow "$workspace/my-isp-project"
bash examples/workflow/smoke.sh "$workspace/run" single "$workspace/my-isp-project"
python3 -m ispopt.studio --run "$workspace/run" \
  --html "$workspace/studio.html" --json "$workspace/studio.json"
```

示例适配器从仓库运行环境加载 `benchmark.resource`，在身份记录中冻结该实现的 SHA-256，并将同一模块的绝对路径传给副本里的 `area.py`。副本中的桥接脚本本身由项目清单冻结。团队接入自己的计费工具时，应将实际工具和版本纳入适配器身份或项目资产。

## 示例中的输入与执行

| 文件 | 作用 |
| --- | --- |
| `project.json` / `comparison.json` | 单次和配对 manifest，各组两轮，每轮一槽，使用 `exact-preferred` |
| `original.c` | 受限整数 C 函数体，`p[0]` 是原始像素，`t` 是 IQ 黑电平 |
| `iq.json` | 输入位深、IQ 黑电平和此算子支持的增益比 |
| `train.json` / `dev.json` | 互不重复的显式 `[输入, golden]`。训练用于检查原版，开发用于给候选评分 |
| `quality.json` | MAE、P99 和最大误差上限，均为零 |
| `holdout.py` | 锁定后用已承诺的种子从训练和开发之外抽取 256 个不同输入，生成独立 golden |
| `area.py` | 通过子进程调用仓库的独立计费脚本，接收 `-O2` LLVM 指令资源代理 |
| `adapter.py` | 检查图与数据，受限 AST 降低为 C，编译并运行原生子进程，按固定门槛返回实测 |
| `fake_provider.py` | 无网络的固定脚本，从请求中选择可用父图，返回 `patch_node` |

本地验证的代理分为 31 → 25，验收在 256 个点输入上逐值一致。该适配器将验收单位声明为 `samples`，报告记为点输入数。报告中的 `logic` 汇总该点核的加权运算和固定接口项，权重来自实际计费工具。数值随 Clang 版本和目标设置而变，计费代理需要用真实综合结果核对。

## 替换成团队自己的 CModel

1. 在受信任的项目目录写一个版本化 manifest。每个资产角色引用真实文件。多文件实现、工具配置和黄金清单可列在 `assets.dependencies`。将 `adapter` 指向项目内的 `trusted:adapter.py:create_adapter`，并在初始化时显式接受该本地插件。
2. 实现 `create_adapter(config, project_dir)`，返回具有 `name`、`objective`、`identity()`、`baseline()`、`normalize()`、`evaluate()` 和 `audit()` 的对象。先约定模型能够编辑的图或 C 表达形式，再让 `normalize()` 验证字段、输入范围、端口和代码边界。示例重用受限整数解析器。接入完整 C++ CModel 可将可信宿主与待提案函数隔离，并明确采用团队自己的编译和隔离体系。
3. 在 `baseline()` 确认原版复现开发 golden。候选使用同一个冻结 IQ、编译设置、质量阈值和独立计费命令。评估返回 `passes`、`exact`、正的 `cost` 和 `error`。保持 `identity()` 可复现，记录实际文件、编译器版本、工具配置和外部版本依赖。示例同时记录工作区外于 manifest 目录的仓库计费实现哈希。
4. `audit(graph_or_none, seed)` 按种子加载独立样本，多个组要从同一个种子得到同一批输入。收到 `None` 时验收原版。搜索和规划请求只接收当前运行的开发证据。在 `objective.audit_sample_unit` 指明验收单位。试点验收还需用实际输入计算 `diagnostics.sample_set_hash`，见[样本集身份](promotion.md#验收样本集身份)。实际产品若要求权限级隔离，可将留出数据和评估进程交给独立验收环境。
5. 替换脚本提案器时把项目的 `intent` 设为 `exploration`，用一套新目录初始化。可以通过 `ask` / `tell` 接收人工或 AI 提案，也可以显式配置 provider。冻结后若调整 IQ、门槛、工具或策略，使用独立的新运行。

启用自主模式时用 `prepare RUN PROJECT --provider local --trust-local-adapter` 复现基线并审阅任务卡，再以 `auto RUN` 确认启动。步骤只在最前面确认一次。适配器应以规范化器检查候选图接口、语义范围和允许的编辑，以冻结的开发和留出评测执行画质门槛。现有 CModel 需经适配器定义可编辑表示与执行路径；清单中的说明用于传达意图，实际约束由评测代码执行。配置模型前核对适配器公开的目标和开发证据，模型可收到原版、候选图及其中的表达式。独立验收样本和种子只供 `audit()` 使用。 [自主工作流](autonomous-workflow.md)

[适配器接口契约](../ispopt/workflow/CONTRACT.md)

## 可选面积证据

需要为已选版本保留独立工具报告时，使用 [面积工具契约](area-interface.md)构造和校验版本化请求、响应及同条件的相对基准比较。此接口独立于工作流搜索使用的代理 `cost`。
