# 在独立模型上验证 CModel 源码探索

源码模式把工作分成两部分。规划模型读取源码、提出功能假设、设计探针、写代码并诊断失败。评测程序负责复现原版、生成和编译 C++、测量资源及误差、维护反例、锁定验收。规划器没有给自己填写分数的接口。

## 1. 怎样做一次独立验证

建议将本节的操作交给一个没有看过案例答案的独立模型。规划时只给它本次运行的 `brief.json` 和必要的操作说明。不要把其他实验报告、历史提案、候选代码或验收数据放入上下文。

在仓库根目录准备 Python 3.10 以上、NumPy、pycparser 3.0 和支持 C++17 及未定义行为检查的 Clang 或 GCC。依赖列在 [requirements.txt](requirements.txt)。

~~~sh
python3 -m ispopt innovate init --out .runs/trial --max-mae 0.5 --max-error 60
python3 -m ispopt innovate step --out .runs/trial --proposals proposal-01.json
python3 -m ispopt innovate step --out .runs/trial --proposals proposal-02.json
python3 -m ispopt innovate finish --out .runs/trial
~~~

初始化时原版独立运行两次，必须与提供的原输出对齐。每次 step 前规划模型读取新的 `.runs/trial/brief.json`，自己创建一份 JSON。它可以先只提交定向实验，再提交函数体。默认内置数据采用 10 位 5×5 窗口和 T=12，示例误差限值仅供演示。真实任务的限值在启动前固定。

验证关注三件事。模型是否依据源码提出可被推翻的行为解释，是否根据上一轮实际测量修改算法，以及最终候选能否同时降低成本、满足预先设定的误差上限。要比较与单轮写代码的差异，保留首轮不加提示的结果，其他轮次使用相同门槛。一次成功不代表跨模块泛化，也不能推断相对其他搜索策略的加速比。

## 2. 让规划器自动执行多轮

如果有合规的本地模型服务或自有推理程序，可以让系统逐轮调用规划器。下面的命令使用已安装模型的本机名称，需要由实际执行验证的环境提供。

~~~sh
python3 -m ispopt innovate run --out .runs/auto-source \
  --planner "python3 -m ispopt.ollama MODEL_NAME" --rounds 6
~~~

也可以把 `--planner` 换成项目自己的可信命令。stdin 接收一份 JSON，stdout 只返回一个提案对象，日志走 stderr。模型名称由外部服务或客户端指定。若模型在独立对话中工作，使用第一节的 init、step、finish 协议即可，模型执行过程与本地 Ollama 适配器相互独立。

自动运行遇到候选解析错误、编译失败、批量执行异常或数值不合格时，会把诊断留给规划器，继续评测同批其他候选。模型回复格式错误也会进入下一轮反馈。若最终没有任何完成数值评估的候选，实验保持开放。工具或文件系统故障应先修复，再继续 step。每轮至多 4 个版本、2 个新探针。模型可通过同时提交空的 edits 和 tests 提前结束。

## 3. 模型实际能修改什么

原始头文件提供独立函数 `int reference(const int *p, int t)`。其中 p 为行优先的单通道窗口，t 为本次冻结的 IQ 整数。模型返回 `int candidate(const int *p, int t)` 的函数体，不携带签名。它可以自行决定读取哪些像素、计算哪些统计量、如何分支以及输出什么整数。无需登记滤波器、算子名称或候选结构类型。

| JSON 字段 | 含义 |
|---|---|
| understanding | 本轮功能推断、证据及失败诊断 |
| tests | 可选的定向输入。每项含 hypothesis、patch、predicted，patch 是完整二维整数窗口 |
| edits | 每项含 parent、track、hypothesis、body。程序依次编号 c001、c002 等 |
| parent | B 表示原版。也可以指定上一轮已生成头文件的候选编号 |
| track | E 要求已评样本逐位一致，Q 使用冻结的误差限值 |
| hypothesis | 该改动如何减少硬件资源、需要新增什么、最可能在哪个场景出错 |
| body | 整数 C 语句组成的完整替换函数体。系统按父版生成对应差异文件 |

支持带初值的局部 int、整数算术、关系与位运算、条件表达式、if/else、常量起止且步长为 1 的 for 循环、只读像素索引及 return。程序按允许的语法树重建代码，检查下标、循环预算与有符号整数异常。禁用任意函数调用、外部头文件、额外指针、静态状态和模型提交的任意命令。只运行可信的原始 C++、面积工具和外部规划器。进程超时和语法检查不能替代通用操作系统沙箱。

## 4. 真实模块接入

~~~sh
python3 -m ispopt innovate init --out .runs/module \
  --reference original.h --dataset windows.npz --bits 12 --threshold 16 \
  --area-tool "python3 my_area_adapter.py" --max-error 2 --max-mae 0.1
~~~

自定义参数是接口示意。沿用[输入数据和面积工具合同](getting-started.md)，将三组输入改为任意共同尺寸的非空整数 [N,H,W]，每个窗口至多 4096 个像素，输入输出位深 1～16。三个场景名数组使用 Unicode。输出为单个像素，无须等于中心或均值。请按独立拍摄场景划分样本。多文件 ISP 工程需要先封装成自包含窗口函数。当前不处理跨帧历史、整图调度、额外控制端口和多输出。模型上下文包含源码和少量实际像素，使用外部服务前确认数据权限。

初始化会对校准样本逐行反转亮度，记录输出变化，另提供极值、阶跃、脉冲和棋盘格探针。对模型新设计的探针，程序先计算原版输出，保留预测偏差，复测已入围版本，并把它们加入后续回归。新实验先做探针，再看校准集和开发集。规划上下文包含近期候选函数体、面积明细、逐场景误差、最大误差窗口和父子关系，不含验收集。文件权限独立管理，进程本身仍需受信任。

面积工具的 stdin 包含 entry、header、threshold 和 logical_line_bits_per_column。源码模式下 reference 和 candidate 都接收相同的 t。对于没有静态分析结果的原版，逻辑存储提示为 null。没有外部工具时只比较原始像素读取的首末行差乘位深。对动态索引按全窗保守估计。对于无法解读的原始 C++ 仍可做数值实验，缺少成本依据时不能宣告有收益。静态操作统计按循环次数展开并覆盖所有分支，不能直接当作并行单元数量。实际项目必须确认缓存独占性、端口、逻辑、吞吐和时序。

## 5. 交付与复核

每轮保留 `kernels/cNNN.h`、相对父版的 `.diff`、`state.json`、下一轮的 `brief.json` 及可读的 `report.md`。入围者要同时满足数值门槛和成本严格下降。先按成本、MAE、最大误差及 P99 建立非支配集合，再按同序选择。finish 先锁定单个版本，再使用原函数签名重新编译，对照开发结果后运行独立验收。验收通过才输出 `optimized.h` 和 `optimized.diff`，否则保留原版。原文件不会被覆盖。

历史提案可以通过 `--planner "python3 examples/innovation/replay.py" --rounds 3` 复现，仅供核对工具链。它重放三轮已存回答，不具备实时推理能力，不能计作独立模型实验。
