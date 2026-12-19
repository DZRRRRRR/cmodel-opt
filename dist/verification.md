# ISP 自主优化工作流 3.0.0 发布验收

2026-12-19，在 macOS 26.6.2 arm64 上从干净解包目录验收 [3.0.0 离线流程包](ispopt-workflow.zip)。本版支持主研究员自主安排试验、复核和工程交接，并在后续研究请求中提供相对实际父图的工程读数与预测偏差。[研究手册](../docs/lead-research.md) · [离线演示](../docs/studio/lead-demo.html) · [交互工作台](../docs/studio/lead-research.html) · [2.3.0 验收记录](verification-v2.3.0.md)

| 检查 | 结果 |
| --- | --- |
| [SHA-256](ispopt-workflow.zip.sha256) | `da9ffb5ced9e618adb80830f415f48bf49de9969f6e981906cf3b66e60d5bf0f` |
| 归档与源码一致性 | 271 个普通文件，2,430,919 字节。成员清单、解压内容、CRC 和旁置摘要校验通过 |
| 打包单测 | 3 项通过，0 项跳过。覆盖重复构建、相对链接、离线资产、重新压缩后的内容一致性，以及拒绝路径穿越和符号链接 |
| 干净解包后的 Python 验收 | 指定 53 个模块共 418 项，416 项通过、2 项跳过、0 项失败。跳过项依赖未随包发布的本地私有开发账本和已验收的 A/B 工作归档 |
| Node.js 验收 | 25 项通过，0 项跳过。覆盖研究动作与跨轮引用、同轮工程候选及实际父图、画质读数和输入解析 |
| 原生隔离与交付 | 强制 macOS Seatbelt 验收通过。已封存的软件夹具通过摘要验证，发布门槛和晋级检查按预期阻断不满足条件的夹具 |
| Python 静态与格式检查 | 23 个新增或改动的 Python 文件通过 Ruff 检查 |
| 工具版本 | Python 3.14.3、Node.js 24.18.0、NumPy 2.4.2、pycparser 3.0、jsonschema 4.26.0、Ruff 0.15.12 |

## 验证范围

托管 CLI 使用离线预写响应、合成开发数据和合成独立验收数据。本地回环假网关核对了主研究与独立审查调用的模型名和鉴权，工程子进程与公开证据通过了角色信息隔离检查。合成点域试验覆盖了反例驱动修正、独立审查、跨轮引用和失败后不重复派发。第一轮预设工程成本从 100 降至 84，未达到下降 20 的预测。第二轮从原版 100 降至 62，达到下降 30 的预测。私有研究报告核验了两轮工程读数，篡改末轮读数会阻断私有报告。

真实模型研究能力、真实 MATF 工程收益与物理面积仍未评估。

## 复核命令

```sh
python3 -m scripts.package_workflow
python3 -m scripts.check_workflow_release --check-committed dist/ispopt-workflow.zip
python3 -m unittest discover -s tests -p test_package_workflow.py -v
python3 -m scripts.check_workflow_release --archive dist/ispopt-workflow.zip --require-native-sandbox
```

[GitHub 发布检查](../.github/workflows/workflow-release.yml)包含 Linux 与 macOS 的归档源码一致性和原生隔离验收。
