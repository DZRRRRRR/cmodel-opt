# 评估器隔离

自主运行在 `prepare` 时固定隔离模式和单次操作时限，任务卡记录相应身份。默认使用 `--isolation process --worker-timeout 180`。严格环境可在 `prepare` 时显式指定 `--isolation sandbox`。现有运行继续使用已冻结的模式和时限。

## Process

每个适配器操作在新建的本机子进程中执行。父进程通过有限大小的 JSON 请求和响应交换数据。工作进程的环境只包含工作所需的 PATH、临时目录、locale 和线程限制。工作器限制文件描述符、CPU 时间、可写单文件大小和子进程运行时间。在 Linux 上也限制单进程虚拟地址空间。超时后终止工作进程组。

Process 依赖本机代码信任。适配器及其派生进程拥有当前用户的文件和网络权限。适配器使用清单提供的项目路径，工具链从冻结的 PATH 解析。自行切换会话的进程属于操作系统层的管理范围。内置 MATF 和带第三方依赖的本地插件可使用此模式。

## Sandbox

Sandbox 在 macOS 使用 Seatbelt 和 `/usr/bin/sandbox-exec`，在 Linux 使用 bubblewrap 的隔离命名空间。默认拒绝访问外部文件和网络。工作目录只提供声明的项目文件、必要的系统和 Python 运行文件，以及独立可写的临时目录。准备阶段先执行无插件的隔离探针。缺少后端或宿主禁止应用沙箱时返回 `sandbox_unavailable`，运行停止。

- 除验收外，每次操作的工作目录省略留出角色。验收进程接收留出文件和锁定后交给它的种子。临时工作目录按操作创建和清理。工作器启动前会用复制过程中的实际字节核对每个暂存角色的冻结摘要。源文件漂移后返回 `sandbox_source_changed`，不会用不同的输入运行适配器。
- 工作流拒绝将原项目或私有运行目录置于沙箱可读的系统运行树内。声明的开发角色与留出文件共用路径或硬链接时拒绝准备。样本切分是否独立依然由项目所有者确认。
- 沙箱使用标准库运行启动入口。插件应通过 `dependencies` 声明并随项目提供其他所需文件。自定义系统包、任意本机安装目录、工具链服务和内置 MATF 预设需要专门的沙箱适配后才能使用。同一生成器的内置 MATF 预设目前使用 Process。
- Sandbox 约束文件、进程和网络访问。受信适配器的结果仍按运行协议检查，数值正确性依赖评估器契约和验收。路径与种子不属于对外报告。

当 macOS 的上层应用已套用沙箱，系统可能禁止再次应用 Seatbelt。可以在普通终端运行预检，或按组织指定的可信隔离运行环境执行。Linux 主机须安装系统 `bwrap` 并允许它创建所需命名空间。

## 边界与故障

工作器不自行重试。开发运行层可对 `worker_timeout`、`worker_crashed` 和 `worker_unavailable` 重试一次。验收运行一次，失败按既有协议处理。适配器错误使用 `adapter_error`，验收错误不附带原始诊断。JSON 尺寸、格式与隔离配置错误为阻断或候选执行错误，具体取决于发生的阶段。

临时软件夹具可以检查本机隔离工作情况。普通 CI 中无法套用原生沙箱时记录跳过；已有适当系统权限时可要求原生测试成功。

```sh
ISPOPT_TEST_REQUIRE_SANDBOX=1 python3 -m unittest discover -s tests \
  -p test_workflow_worker.py -k native_sandbox -v
```

## 完整软件验收路线

[打开同一次原生隔离验收生成的离线 Studio](studio/workflow-v2.html)。

`tests/test_workflow_isolated_delivery.py` 用临时标准库适配器和固定 JSON 提案，实际调用 `prepare --isolation sandbox`、`auto` 和 `verify --expected-sha256`。它检查开发阶段无法读取原始留出、暂存留出、运行种子和其他组的私有文件，确保验收进程可以读取专用留出。夹具安排开发得分改善但独立质量门槛失败，核对交付记录回退到原实现，并用回放检查验收只登记一次。公开证据同时记录结构预测差值 −30、开发测得差值 −20、触发证伪条件，以及合格的回归与预测不确定性。它只用手写软件指标，无真实 CModel、编译器、模型或样本。

```sh
ISPOPT_TEST_REQUIRE_SANDBOX=1 python3 -m unittest discover -s tests \
  -p test_workflow_isolated_delivery.py -v
```

不设置环境变量时，不支持原生沙箱的主机会明确显示该测试已跳过。
