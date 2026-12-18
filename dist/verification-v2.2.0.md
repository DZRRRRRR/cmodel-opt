# ISP 自主优化工作流 2.2.0 发布验收

2026-12-17，GPT-6.2-Sol 在 macOS 26.6.2 arm64 上完成[离线流程包](https://github.com/DZRRRRRR/cmodel-opt/blob/workflow-v2.2.0/dist/ispopt-workflow.zip)的本地验收。本版将研究假设、实现记录和实际代码父图分开。详见[算法研究手册](../docs/algorithm-research.md)与[上一版 2.1.0 验收记录](verification-v2.1.0.md)。

| 检查 | 结果 |
| --- | --- |
| [SHA-256](https://github.com/DZRRRRRR/cmodel-opt/blob/workflow-v2.2.0/dist/ispopt-workflow.zip.sha256) | `c8353cf2f2933300b11ee6059dd913e5522bb2d5e161de5cfc6c0c1d0b4b120e` |
| 发行包与源码一致性 | 229 个普通文件，2,035,143 字节。已核对成员、每项解压内容、CRC 及旁置摘要 |
| 可复现构建与安全解包 | 另有 3 项通过，覆盖重复构建、成员与文档链接闭包、压缩方式变化、路径与符号链接拒绝 |
| 干净解包后的 Python 软件测试 | 38 个模块，304 项通过，2 项跳过。跳过项需要未随包提供的私有开发账本和已审计的图像归档 |
| Node.js 工作台、画质与输入 | 19 项通过，含假设来源、重试、候选跳转与无读数状态 |
| 原生隔离 | 要求使用 macOS Seatbelt，验证私有文件与主机网络隔离，以及合成适配器的准备、自动运行与离线验收 |
| 开发环境 | Python 3.14.3、Node.js 24.18.0、NumPy 2.4.2、pycparser 3.00、Ruff 0.15.12。22 个新增或改动的 Python 文件通过格式与静态检查 |

## 研究流程核对

- 使用静态原图核对 `cut → spatial_motion_1` 和 `spatial_motion_1 → history_0` 的端口与汇合位置。无 pycparser 时仍可运行标准库入口，报告会说明已省略源码端口追踪。
- 使用固定软件夹具核对合法父图、单次重试、互补判据、数值预测核验、同组早轮来源、预算耗尽、只读回放与交付脱敏。旧的[九文件软件样例](../examples/workflow/verified-delivery/report.md)保留原有可信摘要。
- 使用已有 MATF 开发账本刷新[离线工作台](../docs/studio/index.html)。在浏览器中核对 B / system1 / c006 的拓扑失败说明、无读数状态、实际代码父图及窄屏布局。此轮没有追加候选。
- 本次只验证软件行为与历史证据归档。没有调用优化模型生成新候选、运行新的 MATF 测量、重开独立留出或进行硬件综合。尚无新策略的等预算收益结论。

## 复核命令

```sh
git switch --detach workflow-v2.2.0
python3 -m pip install -r requirements.txt 'jsonschema>=4,<5'
python3 -m scripts.check_workflow_release --check-committed dist/ispopt-workflow.zip
python3 -m unittest discover -s tests -p test_package_workflow.py -v
python3 -m scripts.check_workflow_release --archive dist/ispopt-workflow.zip --require-native-sandbox
```

[GitHub 发布检查](https://github.com/DZRRRRRR/cmodel-opt/actions/workflows/workflow-release.yml)分别在 Linux 和 macOS 上核对已提交 ZIP，随后从源码独立重建并验证原生隔离。
