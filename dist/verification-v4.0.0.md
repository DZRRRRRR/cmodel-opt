# ISP 自主优化工作流 4.0.0 发布验收

[4.0.0 离线包](https://github.com/DZRRRRRR/cmodel-opt/blob/workflow-v4.0.0/dist/ispopt-workflow.zip) · [4.0.0 SHA-256](https://github.com/DZRRRRRR/cmodel-opt/blob/workflow-v4.0.0/dist/ispopt-workflow.zip.sha256) · [接入手册](../docs/research-v4.md) · [离线讲解](../docs/studio/research-v4.html) · [研究工作台](../docs/studio/research-v4-studio.html#research) · [3.1.0 验收记录](verification-v3.1.0.md)

2026-12-19 在 macOS 26.6.2 arm64 上，由 GPT-6.2-Sol 使用预写模型响应、受控数值样例和合成适配器验收。验证覆盖离线研究、工程归因和策略选择流程。没有重新执行 MATF 或其他真实 IP，没有测量线上模型能力或实际芯片面积。

## 离线包

| 检查 | 结果 |
| --- | --- |
| ZIP | 302 个普通文件，2,668,292 字节 |
| SHA-256 | `27c42e488409dcacbeb05c32fd48f583679cec780e6a21c21e7db56e288d1d18` |
| 发布包一致性 | 3 项打包测试通过。解包内容与源码清单一致，校验相对链接、离线资产、归档安全及摘要 |
| 干净解包后的 Python 验收 | 63 个指定模块共 479 项，477 项通过，2 项依赖未发布的私有开发账本和已验收 A/B 工作归档而跳过，0 项失败 |
| Node.js 验收 | 27 项通过，0 项跳过。覆盖研究动作、候选关系、画质读数及输入处理 |
| 原生隔离 | macOS Seatbelt 下执行数值实验，独立检查私有文件、网络和派生进程限制。没有原生隔离时禁止退回宿主执行 |
| 静态检查 | 35 个新增或变更的 Python 文件通过 Ruff 检查和格式检查 |
| 本地工具 | Python 3.14.3、Node.js 24.18.0、NumPy 2.4.2、pycparser 3.00、jsonschema 4.26.0、Ruff 0.15.12 |

## 实验的判别力

- 三节点整数图的干预实验覆盖 192 个建模输入和 64 个不重叠挑战输入。两组最大效应误差均为 0。另有反例用例验证只在挑战子集失效时也会否决模型。两组都属于声明开发域。
- 受限数值原型执行矩阵、卷积、时序递推和 FFT。讲解样例的同域修订在 192 个局部输入中修复 96 个超差，新增 0 个。测试还覆盖超时、非法语法、输入绑定、数值异常和改动面板。
- 工程候选 c001 的预设总代价相对父图下降 15，却没有按约定修改 point。c003 在声明域匹配原型，实际改动了 point，相对父图下降 38，相对同父对照 c004 下降 20。该示例的成本和画质均由软件夹具指定。
- 在另一个经过封存的合成项目中，算法迁移回到原图时通过。改变目标节点表达式后出现反例。修改私有原型、伪造来源摘要或重复加入同一来源均被拒绝。
- 完整的 `evolve cycle` 命令从受信的合成开发记录生成两条算法经验和一份策略候选。候选和回退分别完成双组对照。两份交付均通过摘要验证，资格门槛返回 `blocked`，没有生成启用清单。用原工作区恢复，固定提供方调用计数保持 42，结果不变。正向启用、回退及配置冲突另有受控决策测试。没有真实工况通过资格验证的声明。
- 交互页面在本机 Chrome 390 像素视口下检查研究动作、组切换、N4 定位和横向溢出。公开工作台剔除受限实验源码、私有文本、反例输入及残差明细。讲解页只展示事先公开的合成样例。

## 在同类环境复核

```sh
python3 -m scripts.package_workflow
python3 -m scripts.check_workflow_release --check-committed dist/ispopt-workflow.zip
python3 -m unittest discover -s tests -p test_package_workflow.py -v
python3 -m scripts.check_workflow_release --archive dist/ispopt-workflow.zip --require-native-sandbox
```

[GitHub 发布检查](../.github/workflows/workflow-release.yml)分别在 Linux 和 macOS 验证归档一致性与原生隔离。部署前需准备好当地可用的模型、依赖和 IP 适配器。更多工况与准入要求见[资格评估](../docs/promotion.md)。
