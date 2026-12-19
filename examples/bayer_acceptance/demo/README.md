# Bayer 验收接线示例

在仓库根目录运行。需要 Python、项目的 `requirements.txt` 依赖和提供 `cc` 的 C 编译器。每次使用新的输出目录。

```sh
python3 -m examples.bayer_acceptance.demo .runs/bayer-pass
python3 -m examples.bayer_acceptance.demo .runs/bayer-cfa --scenario cfa-fail
python3 -m examples.bayer_acceptance.demo .runs/bayer-area --scenario area-shortfall
```

| 场景 | 预测降幅 | 独立验收 | 结果 |
| --- | ---: | --- | --- |
| `pass` | 34% | PSNR 113.13 dB，全部专项通过 | 保留候选并达到面积目标 |
| `cfa-fail` | 34% | PSNR 96.14 dB，CFA 实测点最大误差超限 | Workflow 回退原版 |
| `area-shortfall` | 25% | PSNR 113.13 dB，全部专项通过 | Workflow 保留候选，Bayer 项目面积目标未达成 |

示例会复制锚定的项目文件，调用 Workflow 4.1 的 `auto`，并生成 `bayer-report.html`（验收视图）、`bayer-report.json`（含逐帧验收细节）、`workflow/`（私有记录）和 `workflow-delivery/`（通用交付包）。通用交付包可以离线验证：

```sh
python3 -m ispopt.workflow verify .runs/bayer-pass/workflow-delivery
```

追加 `--runtime /path/to/extracted/ispopt-workflow` 可用解压后的 4.1 运行同一项目，示例入口仍从本仓库启动。插件只接受预注册 C 文件，原版和候选走同一个编译、Bayer RAW 输入和 RGB 输出接口。合成场景覆盖水平、垂直、两种斜向边缘和棋盘纹理。开发集与独立集使用不同亮度范围，独立集由锁定后打开的 Workflow 种子生成。夹具面积预测器读取预置分数，图像和预测结果仅用于演示接线。

## 同预算候选组合

```sh
python3 -m examples.bayer_acceptance.demo .runs/bayer-portfolio --scenario portfolio
python3 -m examples.bayer_acceptance.demo .runs/bayer-portfolio-authorized --scenario portfolio-authorized
```

两个场景都预先登记一轮五个变体。它们对同一开发集运行，随后只验收一个锁定版本。PSNR 最差值取本例要求的联合及通道读数中的最小值。

| 变体 | 预测降幅 | 开发联合／最差 PSNR | 开发专项 | 声明档位 |
| --- | ---: | ---: | --- | --- |
| `c001` | 31% | 50.364／50.247 dB | 通过 | `strict` |
| `c002` | 35% | 49.899／49.871 dB | 通过 | `near` |
| `c003` | 42% | 49.643／49.614 dB | 通过 | `stretch` |
| `c004` | 37% | 49.643／49.614 dB | 通过 | `stretch` |
| `c005` | 50% | 96.232／91.460 dB | CFA 实采位置失败 | `stretch` |

`portfolio` 使用默认严格门槛。`portfolio-authorized` 在冻结前开放合成示例的两个预设档位，包含排序所用的面积降幅保留量。默认场景锁定 c001，预测降幅 31%。预授权场景锁定 c003，预测降幅 42%，排序成本为 65（58 原始预测值与 7 保留量）。c003 通过预授权的独立验收，原始 PSNR 要求仍未满足。夹具在图像平坦带修改部分非实采色值来产生可复现的 PSNR 差异，两个斜向边缘、轴向边缘和纹理区域继续受专项检查。

只检查已有开发记录时可运行：

```sh
python3 -m examples.bayer_acceptance frontier .runs/bayer-portfolio/workflow
```

该命令列出开发集 Pareto 前沿，以及相邻方案的预测降幅增量与 PSNR 损失。已有独立验收结果由 `report` 读取，`--accept-authorized` 只改变已预授权验收的 CLI 退出状态。
