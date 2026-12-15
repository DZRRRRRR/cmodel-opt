# 策略晋级与回退

`promote` 从外部可信摘要已校验的 v2 对照交付生成离线决策。候选和回退策略分别通过同一门禁。已有合格回退策略且候选达标时，决策是 `promote`。只有回退策略达标时，决策是 `rollback`。缺少已验证回退时，决策是 `blocked`，并列出各策略缺失的证据。命令只返回决策与选中的策略身份。输出可供发布流程读取。

```bash
python3 -m ispopt.workflow promote promotion-matrix.json
```

退出码 0 表示晋级，1 表示回退或阻塞，2 表示输入矩阵无法解析。矩阵版本为 1，提供 `candidate` 和 `fallback` 两个策略对象，每个对象有 `strategyHash`、`providerFingerprint` 和 `deliveries`。交付数组中的每项只有 `path` 与 `sha256`。相对路径以矩阵所在目录为基准。`sha256` 是从受信的独立渠道收到的 `SHA256SUMS` 文件的 SHA-256。矩阵中的收益、质量和失败率全部由通过校验的交付重算，手填指标不是合法字段。可先用空交付数组检查覆盖缺口。

## 冻结工况声明

可信适配器在初始化前通过 `objective.qualification` 登记工况。v1 允许以下字段。

| 字段 | 值 |
| --- | --- |
| `version` | 整数 1 |
| `moduleId` | `matf`、`denoise`、`sharpen`、`color`、`resize`、`motion` 或 `other` |
| `originalFamilyHash` | 同一真实模块跨尺寸和位深共享的固定 SHA-256 家族身份 |
| `tier` | `real-isp` 或 `fixture` |
| `bitDepth` | 8、10 或 12 |
| `width`、`height` | 正整数像素尺寸 |
| `resolutionClass` | `primary` 或 `unaligned` |
| `alignment` | 2–256 的原有块对齐要求。非整倍数工况至少有一维无法整除 |
| `dataSplit` | `unseen-module` 或 `development-module` |
| `independentHoldout` | 是否独立留出的布尔声明 |
| `scenes` | 零个或多个 `flat`、`texture`、`edge`、`low_light`、`noise`、`motion`、`scene_cut`、`boundary`、`extreme` |
| `holdoutSplits` | 零个或多个 `scene`、`device`、`version`、`time` |

审批人应按已冻结的数据划分核实声明。工况只有枚举、数字和摘要，交付无需暴露原始帧或数据集标识。适配器给出独立的位深和代理栅格时，门禁也检查它们与声明的一致性。

## 决策门槛

- 交付必须是 `exploration`、具有完整配对并通过外部摘要验证的 v2 交付。比较两臂使用相同的实验协议与预算，工况必须是未用于调参的真实模块，执行模式须为 `sandbox`。
- 至少两种不同模块类别参与验证。同一模块类别的多个家族哈希只计为一种。每个模块至少有两个位深，且这两个位深各自覆盖同两种主尺寸和一个不同的非整倍数尺寸。场景和留出切分也须覆盖各自列出的维度。每个参加晋级统计的冻结工况协议须有至少两个独立交付。重复提交同一交付或在同一策略内复用留出承诺会阻塞晋级。
- 两臂每对均须通过独立验收，且系统臂的留出 MAE、P99 和最大误差均不能高于配对的 direct 臂。按模块比较评估失败率、无效提案率、评估 worker 基础设施失败率和 provider 失败率，要求系统臂均无上升。worker 的失败率包含重试后恢复的失败，分母为 worker 调用次数。有完整证据的结构指纹覆盖不能下降，系统应有至少两个不同结构指纹。
- 每个交付内多个同一留出的配对先求平均，随后以独立交付为样本，报告系统相对 direct 的保留代理节省差值、样本均值、样本方差、最差模块和双侧 95% Student t 区间。每个模块平均差值和合并区间下限均须大于零。区间依赖交付级独立和均值近似正态，保留成本采用各实验冻结的代理单位。

示例夹具可验证门禁逻辑。真实跨模块晋级仍需要预注册工况下的独立对照交付。
