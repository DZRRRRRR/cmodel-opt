# ISP 结构探索 MVP 使用指南

本文说明保留的模板模式。要让模型直接编写算法函数体、探索全新的计算路径，请使用[源码探索模式](source-exploration.md)。

当前可执行的最小单元是一个无状态、单通道的 C++ 像素决策函数。每个输入是行优先的 5×5 窗口，像素范围 0～1023。输出在中心值和内 3×3 四舍五入均值之间二选一。默认 IQ 为整数阈值 T=12。原算法见 [reference.h](ispopt/reference.h)。AI 从窗口、统计量、行标记及保护规则中组合新结构，系统控制源码生成、编译、测量和验收。

## 1. 先跑通全流程

在仓库根目录执行。需要 Python 3.10 以上、NumPy 1.22 以上和支持 C++17 的 `c++`。缺少 NumPy 时运行 `python3 -m pip install -r requirements.txt`。

~~~sh
python3 -m ispopt run --out .runs/first --rounds 4
python3 -m unittest discover -s tests -v
~~~

`run` 从空目录开始，复现原版、评测逐位一致候选、运行最多四轮结构提案、锁定一个版本并独立验收。默认使用确定性规则，不需要模型、网络或 API 密钥。下一次新实验请换目录。已有实验用 `step` 继续，调用 `finish` 后不能追加搜索。命令行用 `python3 -m ispopt run --help` 查看配置。

| 实验目录中的文件 | 用途 |
|---|---|
| `report.md` | 审阅分轮假设、淘汰原因、成本、误差和最终结论，点击候选 ID 可看 C++ |
| `brief.json` | 当前轮交给 AI 的上下文。包括源码、探针、误差反例、决策规则、已试结构。结束后关闭 |
| `state.json` | 阈值、各轮来源、父子关系、探针预测和实测、资源分项、阈值校准结果、场景指标、最坏输入和锁定记录 |
| `kernels/*.h` | 每个候选一个独立头文件，调用 `candidate(const int *p)`。一次只包含一个候选 |
| `reference.h` 及 `*.npz` | 原版及数据的冻结副本，继续实验前核对哈希。不要直接修改 |

## 2. 让 AI 根据反例提出下一轮

### 在当前 Codex 会话中交互探索

~~~sh
python3 -m ispopt init --out .runs/session
python3 -m ispopt step --out .runs/session --proposals examples/round1.json
python3 -m ispopt step --out .runs/session --proposals examples/round2.json
python3 -m ispopt finish --out .runs/session
~~~

上面两份文件用于复现这次交互实验。[第一轮](examples/round1.json)尝试不同统计量并预测一个角点探针。[第二轮](examples/round2.json)基于第一轮的上下外缘失真，改动行标记和动作差保护。实际探索时，在每次 `step` 前读取最新的 `brief.json`，根据证据生成新的 JSON。可以给 Codex 以下指令。

> 读取 .runs/session/brief.json。根据源码列出一个可推翻的功能假设，针对当前损失最大的场景提出两个机制不同的结构和一个能区分它们的探针。只按 brief 里的格式生成新提案文件，运行 step，说明假设与实测是否一致。不要读验收集，不要修改评测器。先保留实验开放状态。

每轮提交 0～6 个结构，允许额外提交 0～2 个带预测值的定向测试。新增测试先由原版计算真实输出，旧入围者重新回放，后续候选也必须通过。只提交 tests 时仍须附空的 proposals 数组。测试使用与原版相同的 T。重复结构跳过，不合法的字段或结构直接报错。测试和假设只作为数据，不允许模型提交可执行代码。

结构字段 `window` 表示高×宽，支持 3x3、3x5、5x5。`metric` 支持绝对偏差和 sad、超阈偏差和 excess、极差 range、超阈点数 count、峰值偏差 peak。特殊的 centered_energy 在初始化时运行。`edge` 可选 none、one、any、vote、mixed。`guard` 为布尔值。允许的组合由 [kernel.py](ispopt/kernel.py) 限定。要加入全新原语，同时扩展生成器、成本描述、模型上下文和 C++ 对照测试。

### 自动调用模型

如已有 Ollama 服务和本机模型，将下面的 MODEL_NAME 替换为实际模型名。适配器只主动连接本机 11434，使用 [Ollama 的 JSON 对话接口](https://docs.ollama.com/api/chat)。请选用符合项目数据要求的本地模型。

~~~sh
python3 -m ispopt run --out .runs/local --planner "python3 -m ispopt.ollama MODEL_NAME" --rounds 3
~~~

也可指定自有规划器 `--planner "python3 my_planner.py"`。程序从 stdin 读取一份与 brief 相同的 JSON，从 stdout 返回一个提案对象，日志写 stderr。外部命令超时为 120 秒。失败时保留上一轮，可用 `step` 重新提交。仅运行自己信任的规划器、头文件和面积插件。上下文含参考源码和少量原始窗口，使用其他服务前检查数据流向。默认不会调用外部模型。

## 3. 替换真实输入

~~~sh
python3 -m ispopt init --out .runs/project --dataset windows.npz \
  --reference my_reference.h --threshold 12 --max-error 1 --max-mae 0.05 \
  --area-tool "python3 my_area_adapter.py"
~~~

上面是接入示例，文件和限值应按实际模块配置。若只换样本，省略 `--reference`。自定义头文件要能单独编译，提供 `int reference(const int *p, int t)`，满足同一窗口和输出定义；用独立数据确认无状态和位精度。若改变方差公式，等价变换和 guard 的证明不再自动成立。完整 ISP、视频历史、多通道和其他算子要先实现对应任务适配，当前代码不会自动转换任意模块。

NPZ 通过 `numpy.savez` 生成。对 `train`、`dev`、`holdout` 三组分别给出以下三个数组，共九个键。

| 键，以 train 为例 | 形状与内容 |
|---|---|
| train | [N,5,5] 整数窗口，允许 uint16，像素 0～1023 |
| train_gold | [N] 原版对应的中心输出 |
| train_scene | [N] Unicode 场景名，建议保留 outer_x、outer_y、impulse 等标签供离线策略识别 |

按独立拍摄场景或序列分组，避免相邻帧和相邻裁剪跨组。框架检查格式并两次重跑原版对齐输出，无法从窗口自动确认样本独立性。校准只使用 train，开发和诊断使用 dev 及定向探针，holdout 的候选结果仅在锁定后计算。模型输入不含 holdout。实验目录可由本机程序读取，这种分组用于实验管理，不提供进程隔离。

## 4. 接入分项面积工具

`--area-tool` 指定一个可信命令，stdin 输入一个 JSON 对象，含 `header` 完整头文件、`entry` 函数名 reference 或 candidate、`threshold` 当前 T、`logical_line_bits_per_column` 逻辑行存储提示。适配器应以相同的 IQ 固化策略、架构、吞吐、工艺和设计边界测量两个入口。只对候选固化系数会高估收益。stdout 输出如下格式，数值仅示意。

~~~json
{"unit":"cost_units","total":120,"breakdown":{"logic":50,"storage":60,"control":10}}
~~~

总量必须为正，各分项非负、有限且单位口径一致，工具失败或总量单位变化时停止本轮。不要把运行时间、逻辑 bit 和面积直接相加。默认代理只比较每列长行存储。三行窗口按 20 bit，有外行标记按 31 bit，五行按 40 bit。31 bit 假设三行 10 位原始值与一行预计算的标志；生成的是功能 CModel，实现这个行调度仍需硬件验证。

## 5. 如何判断输出

- 默认 MAE ≤ 0.5、最大绝对误差 ≤ 60 LSB 仅用于演示，逐位一致候选强制零误差。定向探针检查最大误差。开发集按所有窗口计算 MAE、最大值、P99，同时记录分场景 MAE。最大值及 MAE 是硬门槛，P99 用于比较。
- 入围要求成本相对 B 严格下降，等价版即使没有成本收益也会保留报告和代码。按成本、MAE、开发与探针中的最大误差、P99 构建非支配集合，并以同一顺序作字典序选择。
- `finish` 在读取候选验收结果前先锁定一个版本，重新编译固定阈值头文件。验收失败或无入围方案就保留 B，不用验收集改选其他候选。
- 当前系统验证的是窗口级数值行为。逻辑存储减少不等于面积减少。产品发布仍需完整场景的画质、时序、模式与真实成本复核。
