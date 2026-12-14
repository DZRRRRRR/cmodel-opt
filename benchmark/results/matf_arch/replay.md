# MATF 全架构验收档案

本目录保存三轮各两份候选的完整原始图、提交台账、唯一锁定图，以及四组统一留出的一次正式输出。参赛组全部锁定后才兑现种子。留出覆盖 40 条独立三帧序列，共 80 对帧和 103,514 个像素。场景和尺寸计数见 [数据摘要](data-summary.json)。

| 文件或目录 | 用途 |
|---|---|
| [frozen.json](frozen.json) | 冻结的代码哈希、运行环境、成本模型和质量门槛 |
| [seed.json](seed.json) | 正式验收后公开的合成数据种子与赛前承诺 |
| [original.json](original.json) | 基准 MATF 图 |
| [candidates/](candidates/) | 四组共 24 份候选原始 JSON，含无效与未通过者 |
| [ledgers/](ledgers/) | 开发结果、顺序、候选哈希及锁定记录 |
| [locked/](locked/) | 四组唯一锁定图 |
| [audit.json](audit.json) | 官方评分、独立留出探针、分场景质量、保留成本与回退状态 |
| [audit_frames.npz](audit_frames.npz) | 同一输入上的原版与锁定候选结果、干净帧、移动掩膜 |
| [SHA256SUMS](SHA256SUMS) | 官方档案文件校验 |

从仓库根目录运行以下命令，复核全部 24 份候选和四个锁定图的哈希、锁定排序、种子承诺与已有输出的逐场景外部质量。该命令从存档数组重算统计，无需编译候选。

```sh
(cd benchmark/results/matf_arch && shasum -a 256 -c SHA256SUMS)
PYTHONPATH=. python3 benchmark/results/matf_arch/replay.py
```

需要从源码重建归档图像时，可在冻结环境使用以下复现命令。它在内存构建原版图和已有输出的锁定图，重生输入并逐像素与存档比对。它只读档案，不更新台账、选择、评分或正式输出。

```sh
PYTHONPATH=. python3 benchmark/results/matf_arch/replay.py --rerun-locked
```

NPZ 使用三位帧对编号。例如，000_current、000_reference、000_clean、000_previous_clean、000_moving、000_original 和 000_system1 对应同一帧对。十位图像和掩膜的数值完整保存。留出种子是公开的合成数据参数，以十进制字符串 UTF-8 编码计算 SHA-256，不含尾随换行。

资源分数是固定 1920×1080 调度假设下的全链代理。图像质量用小尺寸合成样本测得。逐像素相等描述冻结试验样本，整输入域等价与实际硬件占用仍需独立验证。
