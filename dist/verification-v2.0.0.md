# ISP 自主优化工作流 2.0.0 发布验收

2026-12-15，在 macOS 上用 Python 3.14.3、Node.js 24.18.0 和 jsonschema 4.26.0 验收发布包。压缩包从冻结的源文件构建，并在新的临时目录解包后执行软件夹具。完整测试还需要 [requirements.txt](../requirements.txt) 中的 NumPy 和 pycparser，用于读取及校验原始图。仅复核已封存交付时，`ispopt.workflow verify` 只需 Python 标准库。

| 发布制品 | 结果 |
| --- | --- |
| [ispopt-workflow.zip](https://github.com/DZRRRRRR/cmodel-opt/releases/download/workflow-v2.0.0/ispopt-workflow.zip) | 192 个普通文件，1,822,854 字节 |
| [ispopt-workflow.zip.sha256](https://github.com/DZRRRRRR/cmodel-opt/releases/download/workflow-v2.0.0/ispopt-workflow.zip.sha256) | `cf4d35ae566e66e538bf1d798ff4938e24baf5989ee936c874127adf28188fae` |
| 可重复构建、路径与解包 | 3 项通过。两次本机构建的 ZIP 与旁置校验文件逐字节一致。最终制品的 SHA-256、CRC、成员集合和解压后每个成员的字节均通过检查。 |
| 干净解包后的 Python 软件测试 | 23 个测试模块，179 项通过，2 项跳过。两项分别依赖未随包提供的私有开发账本和审计图像归档。 |
| Node.js 画质与输入解析 | 10 项通过，0 项跳过。离线 Studio 的证据交互和 JSON Schema 检查计入 Python 测试。 |
| macOS 原生 Seatbelt | 三项通过。覆盖私有文件和主机回环访问阻断、严格沙箱从准备到核验的完整流程、试点门禁的正向流程。 |

包内保留已独立校验的九文件 [封存软件夹具](../examples/workflow/verified-delivery/report.md)。它的 `SHA256SUMS` 可信摘要为 `cdf4190d7e35cf7800e33cf26bc8a56415891b822f1e28d36110432696b7b5dd`。发行检查核对固定清单、摘要、公开字段和封存 Studio 的嵌入数据。普通核验通过，要求工程试点资格返回退出码 3。包内空证据晋级矩阵返回阻塞与退出码 1。

```sh
python3 -m pip install -r requirements.txt 'jsonschema>=4,<5'
python3 -m scripts.check_workflow_release --check-committed dist/ispopt-workflow.zip
python3 -m unittest discover -s tests -p test_package_workflow.py -v
python3 -m scripts.check_workflow_release --archive dist/ispopt-workflow.zip --require-native-sandbox
```

## 跨平台复核

[GitHub 双平台发布检查](https://github.com/DZRRRRRR/cmodel-opt/actions/runs/49592301904)在 Ubuntu / Python 3.10 和 macOS / Python 3.12 上分别核对了已提交归档、重新构建并解压验收。两个平台都得到上表的 192 个文件及相同的 ZIP 摘要。两端的三项原生隔离测试均实际执行并通过，分别使用 Linux bubblewrap 和 macOS Seatbelt。两个平台都只跳过了上述私有归档测试。发布作业在两个平台均要求原生隔离测试通过，后端不可用会使检查失败。

本次运行使用固定提案、标准库适配器和合成软件指标。实际 ISP 算法搜索、点核或 MATF 候选编译、真实独立留出、模型调用及 RTL 或物理实现均超出本次软件验收范围。
