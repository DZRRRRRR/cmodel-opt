# ISP 优化流程包验收

验收日期为 2026-12-15（Asia/Shanghai）。

| 制品 | 验收结果 |
| --- | --- |
| [ispopt-workflow.zip](ispopt-workflow.zip) | 125 个文件，1,088,525 字节。两次独立构建的 ZIP 与校验文件逐字节一致。ZIP CRC 和 SHA-256 校验通过。 |
| [ispopt-workflow.zip.sha256](ispopt-workflow.zip.sha256) | `22c69ff61d58a2a039b1734eec6a6a14cf93ca2192a7ecd4c197182894efdc63` |

实测环境为 macOS，Python 3.14.3、NumPy 2.4.2、pycparser 3.0、Apple Clang 21.0.0（clang-2100.3.34.2）、Node.js 24.18.0 和 Chrome 159.0.8154.58。

## 独立解压验收

在新目录解压 ZIP，进入 `ispopt-workflow`，清除 `PYTHONPATH`，运行下列检查。包内 Markdown 的相对文件链接均可解析。将脱敏 JSON 与包内模板及 `ispopt/studio/web/assets.json` 所列全部资源重新内联，结果与仓库及 ZIP 中的 `docs/studio/index.html` 逐字节一致。预览和画质截图、面积接口、审查文档和 schema 均已收录。

| 检查 | 结果 |
| --- | --- |
| 单组及双臂点算子 | `bash examples/workflow/smoke.sh .runs/workflow/single` 与 `bash examples/workflow/studio-smoke.sh .runs/workflow/paired` 完成编译、搜索、锁定、独立验收及导出。双臂各从 31 降至 25 代理分，各 256 个点输入逐值一致。 |
| MATF 入口 | `python3 -m ispopt.workflow init .runs/workflow/matf examples/workflow/matf-arch.json` 与 `python3 -m ispopt.workflow status .runs/workflow/matf` 通过。原版代理分为 63,847，四组各 6 槽待执行。 |
| HTML、JSON 和专家画质 | Chrome 从本地文件打开 `docs/studio/index.html`，确认 80 对帧验收摘要与局部合成样本可见，绝对差异可切换，默认差分刻度为「自动·当前图」。浏览器成功打开本地 10 位 PGM 图对，并通过文件选择器导入本次双臂生成的 `.runs/workflow/paired-studio.json`，渲染方案演化图。单独打开生成的 `.runs/workflow/paired-studio.html` 也可显示两组和演化图，内嵌数据与 JSON 相同。 |
| 面积接口 | 执行 `docs/area-interface.md` 的示例，返回可比较、差值 −20、变化 −20%、单位 `um2`。这些数字来自接口夹具。 |
| Python 和 Node | `python3 -m unittest discover -v -s tests` 报告 65 项，跳过 2 项。历史归档测试需要保留在工作区的原始评估材料。实时追踪测试类因默认沙盒禁用本机端口而跳过。 `node --test tests/*.test.js` 的 10 项全部通过。 |
| 实时追踪补测 | 在允许本机回环监听的环境中，从同一解压目录运行 `python3 -m unittest discover -v -s tests -p test_studio_watch.py`，本机服务、增量账本、快照过滤、HTTP ETag 和 CLI 退出两项通过。 |

## 证据范围

原工作区只读运行了 `tests/test_studio_data.py` 的 7 项测试，全部通过，包含历史归档读取测试。此次未重新执行历史 MATF 留出或策略比较。ZIP 的 `benchmark/results` 只收录阶段汇总，公开页面附有合成图像的中心裁切。历史结果限于当次实验、合成样本和资源代理口径。点算子、PGM 和面积夹具用于检查软件流程或接口。目标工艺面积、时序、功耗和真实相机画质由实际项目另行验收。
