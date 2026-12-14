# 三个固定窗 ISP 模块的等预算对照

每组每模块 3 轮 × 2 个候选，四组共 72 个候选。独立审核重放了所有提案，检查冻结文件、候选头文件与反馈，然后在读取留出内容前锁定唯一候选。均以相同的代理口径、质量门槛和固定探针评估。误差单位为 10 位 LSB。每次留出验收包含 15,360 个合成窗口，每场景 1,536 个。

| 模块 | 组 | 开发合格 / 尝试 | 锁定 → 保留 | 原版 → 锁定 → 保留代理分 | 留出 MAE / P99 / 最大 | 有效降幅 |
| --- | --- | ---: | --- | --- | --- | ---: |
| gauss5 | direct1 | 4 / 6 | [c006](direct1/gauss5/engine/kernels/c006.h) (Q) → [c006](direct1/gauss5/engine/optimized.h) | 285 → 261 → 261 | 0.72487 / 5 / 8 | 8.42% |
| gauss5 | system1 | 5 / 6 | [c005](system1/gauss5/engine/kernels/c005.h) (Q) → [c005](system1/gauss5/engine/optimized.h) | 285 → 257 → 257 | 0.97207 / 5 / 9 | 9.82% |
| gauss5 | direct2 | 5 / 6 | [c006](direct2/gauss5/engine/kernels/c006.h) (Q) → B | 285 → 261 → 285 | 1.28945 / 6 / 12 | 0.00% |
| gauss5 | system2 | 3 / 6 | [c003](system2/gauss5/engine/kernels/c003.h) (Q) → [c003](system2/gauss5/engine/optimized.h) | 285 → 257 → 257 | 0.97207 / 5 / 9 | 9.82% |
| bayer-green | direct1 | 5 / 6 | [c004](direct1/bayer-green/engine/kernels/c004.h) (E) → [c004](direct1/bayer-green/engine/optimized.h) | 293 → 265 → 265 | 0.00000 / 0 / 0 | 9.56% |
| bayer-green | system1 | 5 / 6 | [c006](system1/bayer-green/engine/kernels/c006.h) (Q) → [c006](system1/bayer-green/engine/optimized.h) | 293 → 277 → 277 | 0.24655 / 1 / 1 | 5.46% |
| bayer-green | direct2 | 5 / 6 | [c005](direct2/bayer-green/engine/kernels/c005.h) (E) → [c005](direct2/bayer-green/engine/optimized.h) | 293 → 273 → 273 | 0.00000 / 0 / 0 | 6.83% |
| bayer-green | system2 | 6 / 6 | [c006](system2/bayer-green/engine/kernels/c006.h) (Q) → [c006](system2/bayer-green/engine/optimized.h) | 293 → 261 → 261 | 0.24655 / 1 / 1 | 10.92% |
| median3 | direct1 | 4 / 6 | [c005](direct1/median3/engine/kernels/c005.h) (E) → [c005](direct1/median3/engine/optimized.h) | 261 → 233 → 233 | 0.00000 / 0 / 0 | 10.73% |
| median3 | system1 | 6 / 6 | [c003](system1/median3/engine/kernels/c003.h) (E) → [c003](system1/median3/engine/optimized.h) | 261 → 227 → 227 | 0.00000 / 0 / 0 | 13.03% |
| median3 | direct2 | 3 / 6 | [c004](direct2/median3/engine/kernels/c004.h) (E) → [c004](direct2/median3/engine/optimized.h) | 261 → 233 → 233 | 0.00000 / 0 / 0 | 10.73% |
| median3 | system2 | 4 / 6 | [c006](system2/median3/engine/kernels/c006.h) (Q) → [c006](system2/median3/engine/optimized.h) | 261 → 228 → 228 | 0.01777 / 1 / 1 | 12.64% |

高斯低通第二次直接组的锁定候选最大误差为 12 LSB，超过 10 LSB 门槛，按协议回退原版并计零收益。Bayer 两个直接组候选在留出样本逐位一致，两个系统组候选最大误差均为 1 LSB；两臂平均代理降幅相同。

| 模块 | 直接组两次等权 | 系统组两次等权 | 系统−直接，第 1 / 第 2 次 | 每对结果 |
| --- | ---: | ---: | ---: | --- |
| gauss5 | 4.21% | 9.82% | +1.40 / +9.82 pp | 系统胜 / 系统胜 |
| bayer-green | 8.19% | 8.19% | -4.10 / +4.10 pp | 直接胜 / 系统胜 |
| median3 | 10.73% | 12.84% | +2.30 / +1.92 pp | 系统胜 / 系统胜 |

直接组开发合格 26/36 个候选，6/6 次锁定优化版，5/6 个锁定版通过留出，最终 5/6 次保留优化版。六次等权平均降幅 7.71%。状态计数为合格 26、拒绝 9、重复 0、错误 1。

系统组开发合格 29/36 个候选，6/6 次锁定优化版，6/6 个锁定版通过留出，最终 6/6 次保留优化版。六次等权平均降幅 10.28%。状态计数为合格 29、拒绝 7、重复 0、错误 0。

系统组平均多降 +2.57 pp，逐对为系统胜 5、直接胜 1、平 0。

## 行存储权重敏感性

固定主权重选出的候选与原版，按行存储权重 2、4、8 重计。三个模块的交付版分别仍需 40、40 和 20 位/列的逻辑行存储。所观察的降幅来自加权 IR 运算与控制项。

| 行存储权重 | 直接组平均有效降幅 | 系统组平均有效降幅 | 系统−直接 | 系统胜 / 直接胜 / 平 |
| ---: | ---: | ---: | ---: | --- |
| 2 | 9.93% | 13.36% | +3.43 pp | 5 / 1 / 0 |
| 4 | 7.71% | 10.28% | +2.57 pp | 5 / 1 / 0 |
| 8 | 5.40% | 7.14% | +1.74 pp | 5 / 1 / 0 |

## 审核边界

- 固定预算按提交候选数约束。提案文本、推理时间和 token 数未统一计量。两臂的差异包含系统诊断与结构探索工作流的共同效应。
- 合成窗口相同且审核结果可重放。每臂只有两次独立上下文，结论限于本次模块、误差标准、模型和预算。
- LLVM 算术分项使用通用权重，行存储以逻辑位/列计。物理面积、时序、吞吐量和功耗需独立实现验证。权重敏感性只重新计算已锁定方案的分数。
- 实验通过包装 CLI 限制反馈和隔离留出文件。共享主机账号没有独立的系统文件访问隔离，工具重放核对提交内容和反馈。
- 固定探针超限时评估器提前拒绝，该候选无后续开发和资源分项，仍完整占用名额。

[冻结清单](manifest.json) · [锁定清单](locked.json) · [完整审计](audit.json)
