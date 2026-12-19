# ISP 自主优化工作流 2.3.0 发布验收

2026-12-19，GPT-6.2-Sol 在 macOS 26.6.2 arm64 上验收 [2.3.0 离线流程包](ispopt-workflow.zip)。本版新增独立前置研究和可跨 IP 使用的深入研究流程。 [跨 IP 研究手册](../docs/ip-research.md) · [深研交付软件夹具](../docs/studio/prestudy.html) · [2.2.0 验收记录](verification-v2.2.0.md)

| 检查 | 结果 |
| --- | --- |
| [SHA-256](ispopt-workflow.zip.sha256) | `3b3824019fad001b846056907d50580d4b38b9dad81b0cd754182cc22fce7a3d` |
| 归档与源码一致性 | 257 个普通文件，2,255,642 字节。已核对成员清单、解压内容、CRC 和旁置摘要 |
| 可复现构建与安全解包 | 3 项通过，覆盖重复构建、相对链接与离线资产、重压缩后的源码一致性、路径穿越及符号链接拒绝 |
| 干净解包后的 Python 软件测试 | 50 个模块，387 项通过，2 项跳过。两项依赖单独保管的私有开发账本和独立验收图像归档 |
| Node.js 软件测试 | 22 项通过，覆盖工作台研究阶段和失败状态、候选导航、画质读数及输入解析 |
| 原生隔离 | 强制 macOS Seatbelt 通过，覆盖隔离访问限制、合成适配器自动交付及工程接入门槛 |
| 代码和静态页面 | 37 个新增或改动的 Python 文件通过 Ruff 静态和格式检查。三份工作台例页通过重建检查 |
| 环境 | Python 3.14.3、Node.js 24.18.0、NumPy 2.4.2、pycparser 3.0、jsonschema 4.26.0、Ruff 0.15.12 |

本次重建更新了跨 IP 研究手册中的反例定义与解码器推导。其余 256 个归档成员与已验收版本逐字节一致，包括可执行代码和测试，因此沿用表中的软件测试结果。

## 深入研究夹具

- 点运算用四个固定整数输入验证七阶段顺序。只使用奇偶性时，两个原输出不同的输入得到相同表示，最坏绝对误差下界为 1。加入商数后，修复路线覆盖四点且误差下界为 0。流程检验了第二条路线后，才将入选路线交给候选生成。
- FIFO 占用计数夹具覆盖八组有效的先前计数和入队、出队组合。只保留净变化会丢失先前计数，补回该值后，已验证输入的误差下界从 1 降到 0。
- 强制中断与无入选结论均阻断候选派发。重复运行复用已记录的研究，私有记录篡改会阻断 `study` 和 `auto`，已封存的交付仍可独立核验。公开工作台、节点证据和默认 `study` 的深研记录一致，独立通过交付和节点两份 Draft 2020-12 JSON Schema。
- 私有 Markdown 笔记能追溯反例、修复和下一项工程验证。JSON 和 Markdown `replay` 复核了 8 步历史与最终入选路线，15 个运行文件及本地模拟模型的调用日志逐项保持一致。

本轮验证范围为固定软件夹具、本地预写响应和已有封存证据。夹具的整数域结论限于各自声明的局部数学问题。实际 MATF 的收益、跨 IP 的真实模型表现和物理面积仍需独立测量。

## 复核命令

```sh
python3 -m pip install -r requirements.txt 'jsonschema>=4,<5'
python3 -m scripts.check_workflow_release --check-committed dist/ispopt-workflow.zip
python3 -m unittest discover -s tests -p test_package_workflow.py -v
python3 -m scripts.check_workflow_release --archive dist/ispopt-workflow.zip --require-native-sandbox
python3 -m scripts.refresh_research_studio --prestudy-only --check
```

[GitHub 发布检查](../.github/workflows/workflow-release.yml) 还设有 Linux 与 macOS 的发布包源码和原生隔离验收。
