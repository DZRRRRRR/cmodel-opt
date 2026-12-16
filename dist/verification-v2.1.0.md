# ISP 自主优化工作流 2.1.0 发布验收

2026-12-16，GPT-6.2-Sol 在 macOS 26.6.2 arm64 验收[优化流程包](https://github.com/DZRRRRRR/cmodel-opt/blob/workflow-v2.1.0/dist/ispopt-workflow.zip)。本次新增 [算法研究](../docs/algorithm-research.md)、开发回放和研究视图。可查阅[上一版 2.0.0 记录](verification-v2.0.0.md)。

| 检查 | 结果 |
| --- | --- |
| [SHA-256](https://github.com/DZRRRRRR/cmodel-opt/blob/workflow-v2.1.0/dist/ispopt-workflow.zip.sha256) | `aa8920cfccf6c43c26e2f53f57be9d04449dc5f8c8a8c15868df39a24f48fe30` |
| 清单与字节一致性 | 223 个普通文件，1,995,205 字节。归档成员、解压字节、CRC 与旁置校验文件均核对通过 |
| 可重复构建与安全解包 | 独立 3 项通过，覆盖两次构建、成员与链接闭包、路径与符号链接拒绝、压缩方式变化 |
| 干净目录解包的 Python 白名单 | 277 项通过，2 项因私有开发账本和审计图像归档未随包发布而跳过 |
| Node.js 工作台、画质与输入 | 18 项通过 |
| 原生隔离 | 要求 macOS Seatbelt，包含隔离访问限制、合成端到端交付及工程试点门禁 |
| 离线入口 | 只用标准库读取原版 MATF 图和 21 行合成轨迹。项目 `doctor` 另使用已安装的项目依赖 |
| 封存与脱敏 | 九文件 [2.0 软件夹具](../examples/workflow/verified-delivery/report.md) 保留原字节，核对可信摘要。研究组与直接组的合成配对核对了请求隔离、精确优先、回放只读及交付不含原始轨迹行 |

本地使用 Python 3.14.3、Node.js 24.18.0、NumPy 2.4.2、pycparser 3.0 和 Ruff 0.15.12。38 个改动的 Python 文件通过格式和静态检查。仓库内的历史预览刷新脚本额外核对 12 组共 72 条提交，与发行包的白名单检查分别计数。原有私有归档不在发行包中。

```sh
python3 -m pip install -r requirements.txt 'jsonschema>=4,<5'
python3 -m scripts.check_workflow_release --check-committed dist/ispopt-workflow.zip
python3 -m unittest discover -s tests -p test_package_workflow.py -v
python3 -m scripts.check_workflow_release --archive dist/ispopt-workflow.zip --require-native-sandbox
```

[GitHub 发布检查](https://github.com/DZRRRRRR/cmodel-opt/actions/workflows/workflow-release.yml)对 Linux 和 macOS 分别核对已提交 ZIP，独立重建后要求原生隔离可用。已交付的应用由外部可信摘要约束，普通文件校验通过不表示符合工程试点或策略晋级要求。

本次验证范围为静态源分析、数学穷举、合成适配器、固定提案、历史开发记录的只读复盘和发布检查。未调用真实提案模型、运行新 MATF 候选、开启真实留出、执行 RTL 或物理实现。没有新的等预算胜率或芯片面积收益结论。
