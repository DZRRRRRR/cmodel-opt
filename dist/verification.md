# ISP 自主优化工作流 3.1.0 发布验收

2026-12-19，在 macOS 26.6.2 arm64 上从干净解包目录验收 [3.1.0 离线流程包](ispopt-workflow.zip)。本版为主导研究项目加入离线模型接入约束和可复核的程序试验。[研究手册](../docs/lead-research.md) · [离线演示](../docs/studio/lead-demo.html) · [交互工作台](../docs/studio/lead-research.html) · [3.0.0 验收记录](verification-v3.0.0.md)

| 检查 | 结果 |
| --- | --- |
| [SHA-256](ispopt-workflow.zip.sha256) | `a91b9a7d2cd6fd0afcf65ca4f27ac5a09313a056e156df32c9f2e0eb2bc7a66b` |
| 归档与源码一致性 | 276 个普通文件，2,459,703 字节。成员清单、解压内容、CRC 和旁置摘要校验通过 |
| 打包单测 | 3 项通过，0 项跳过。覆盖重复构建、相对链接、离线资产、重压缩后内容一致性，以及拒绝路径穿越和符号链接 |
| 干净解包后的 Python 验收 | 指定 56 个模块共 441 项，439 项通过、2 项跳过、0 项失败。跳过项依赖未随包发布的本地私有开发账本和已验收的 A/B 工作归档 |
| Node.js 验收 | 26 项通过，0 项跳过。覆盖程序试验与验证范围、跨轮引用、工程候选与实际父图、画质读数和输入解析 |
| 原生隔离与交付 | 强制 macOS Seatbelt 验收通过。已封存的软件夹具通过摘要验证，发布门槛和晋级检查按预期阻断不满足条件的夹具 |
| Sol 独立禁网验证 | 宿主对照可绑定 `127.0.0.1`，应用 Seatbelt `(deny network*)` 后同一操作被拒绝，errno 为 1。固定响应演示在该策略下完成两轮交接，12 条 N4 动作均使用本地命令，两份网页均已生成 |
| Python 静态与格式检查 | 22 个新增或改动的 Python 文件通过 Ruff 检查 |
| 工具版本 | Python 3.14.3、Node.js 24.18.0、NumPy 2.4.2、pycparser 3.0、jsonschema 4.26.0、Ruff 0.15.12 |

## 验证范围

- **离线网关。** 在 `doctor`、基线前 `prepare`、`auto` 恢复和实际派发前核查主研、审查和工程提供方。允许受信任的宿主命令、回环 HTTP(S)、以及 RFC 1918 和 IPv6 ULA 字面地址的 HTTPS。夹具覆盖公网地址、域名、URL 歧义和重定向拒绝，检查了直连不经 DNS 或代理，以及私网 HTTPS 保留证书验证。本地假网关分别核对角色模型名和鉴权。
- **程序试验。** 对两路输入各取 0 至 63 的固定整数问题，平台从原版返回式计算独立参考。首次程序对负数向零截断，4,096 个输入对中 1,474 个超差。修订在同一输入集和容差下执行，修复 1,474 处，新增超差 0 处，两版均通过 2,622 处。受限解释器与配对比较还检查了范围变更时不生成误导性的可比读数。
- **部署边界。** 本次使用离线预写响应、本地假网关及合成开发和独立验收数据。真实 IP 与真实模型能力尚未评估。宿主命令和内网推理服务仍需按离线环境部署，并由机器的网络策略限制转发或外联。

## 复核命令

```sh
python3 -m scripts.package_workflow
python3 -m scripts.check_workflow_release --check-committed dist/ispopt-workflow.zip
python3 -m unittest discover -s tests -p test_package_workflow.py -v
python3 -m scripts.check_workflow_release --archive dist/ispopt-workflow.zip --require-native-sandbox
```

在 macOS 上单独复核本机禁网演示，输出保留在临时目录中。此命令只隔离演示进程及其子进程。运行前需准备好本地依赖。

```sh
scratch="$(mktemp -d)"
PYTHONDONTWRITEBYTECODE=1 /usr/bin/sandbox-exec -p '(version 1)(allow default)(deny network*)' python3 -m scripts.lead_demo "$scratch/demo.html" --studio-output "$scratch/studio.html"
```

[GitHub 发布检查](../.github/workflows/workflow-release.yml)包含 Linux 与 macOS 的归档源码一致性和原生隔离验收。
