# ISP 自主优化流程发布包验收

2026-12-15。从独立临时目录解压本次 ZIP，清除 `PYTHONPATH` 后执行软件验收。环境为 macOS、Python 3.14.3、NumPy 2.4.2、pycparser 3.0 和 Node.js 24.18.0。

| 制品 | 结果 |
| --- | --- |
| [ispopt-workflow.zip](ispopt-workflow.zip) | 137 个文件，1,397,651 字节。CRC 和 SHA-256 通过。两次独立构建的 ZIP 和校验文件逐字节一致。 |
| [ispopt-workflow.zip.sha256](ispopt-workflow.zip.sha256) | `736104f0d040c1df73d5878fb2e3b1b86a0e1f7e3fe33fb15cc810c3eb1e723b` |

包内 Markdown 的相对文件链接均可解析。按包内资源清单、模板和已嵌入的脱敏数据重建 Studio HTML，结果与包内及工作区字节一致。主 HTML 和三张截图均与工作区文件一致。历史结果目录只收录 A/B/C 汇总报告。离线页面的历史图像限于 24×24 中心裁切，自主案例不含原始像素。白名单与扫描排除私有路径、凭据、运行账本、私有留出种子和候选源码。

- 解压目录的自主编排夹具 10 项、Studio 自主证据夹具 5 项、Node 画质数学与 PGM 解析 10 项全部通过。
- Guidance 测试 7 项通过，历史开发账本只读回放 1 项因私有归档未随包提供而跳过。
- `python3 -m ispopt.workflow prepare --help` 和 `python3 -m ispopt.workflow auto --help` 均通过。
- 仓库的包完整性测试 1 项通过，覆盖冻结依赖哈希、白名单、相对链接、页面资源和可重复构建。

本次发布验收未运行点算子 smoke、MATF 初始化、候选编译、模型调用、硬件评测或真实独立留出。包内单组报告是此前的功能实测。配对按项目优先级停止，未形成有效策略对照。
