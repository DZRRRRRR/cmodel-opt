# 结构假设与开发反馈

自主模式的 direct 和 system 组使用同一候选格式。每个候选可在 `parent`、`hypothesis` 和 `graph` 或 `edits` 之外附上 `design`。冻结 `assurance.requireDesign: true` 时两组都必须提交该字段，工程试点要求启用它。只有系统组接收额外的规划建议。原有 `hypothesis` 承载机制解释、待检查的假设和对设计新颖性的说明。`design` 让工程人员核对受影响的路径、预期变化和能证伪预测的实测条件。

```json
{
  "version": 1,
  "structure_family": "cache",
  "affected_paths": [["pyramid_l1", "history_l1", "out"]],
  "expected_delta": {
    "logic": 120,
    "memory": -8900,
    "traffic": null,
    "total": -8780
  },
  "preserved_invariants": ["interface", "border", "phase", "temporal_state"],
  "falsifier": {"metric": "total_delta", "op": "ge", "threshold": -3000}
}
```

这里的节点名和读数用于说明字段格式。提交时，影响路径按上下游顺序列出实际节点 ID，路径中的每条相邻边须在父图或候选图的同一条路径上。局部修改可填写一个节点。能识别节点的图至少需要一条路径。适配器提供不透明结构时可用空数组。声明路径是图上的连接关系，其功能影响仍需设计分析或受控实验确认。

`expected_delta` 的分项是逻辑、存储、流量和总代理成本，统一采用候选值减实际父版值。负值表示成本下降。总成本须给出有限数值，缺少可预测分项时填 `null`。优先使用当前项目冻结的代理度量，不将代理节省解释为芯片面积或真实带宽收益。机制族和不变量使用请求中列出的枚举。未知方向可用 `other` 并在原有 `hypothesis` 中说明。

证伪条件使用一个开发指标与明确阈值。可选指标包括 `logic_delta`、`memory_delta`、`traffic_delta`、`total_delta`、`mae`、`p99`、`max`、`passes` 和 `exact`。比较符为 `lt`、`le`、`gt`、`ge`、`eq` 和 `ne`。布尔结果 `passes` 和 `exact` 用 0 或 1，并采用 `eq` 或 `ne`。条件成立即记录为 `falsified`。例如总成本差大于或等于 −3000 时，上述假设的最低预期节省未实现。

## 公开证据

评估后，证据保留模型预测、来自开发读数的相对实测差值和独立计算出的证伪状态。未测的分项为 `null`，证伪指标缺失时状态是 `unmeasured`。条件未命中时状态是 `not_falsified`，其适用范围限于当前候选的开发读数。记录附带完整设计对象和各条路径的摘要，便于在授权账本中追溯。公开投影使用枚举、数值和摘要，原始机制解释和节点名留在原有提案上下文。

离线验证器从公开的候选与父版测量独立重算实测差值和证伪判定。设计摘要绑定私有账本中的原提案。公开包本身提供预测、观测和结论的内部一致性检查，原始内容完整性由可信摘要校验。模型预测和证伪状态用于分析下一轮方向，候选排序和锁定继续使用冻结的开发测量与验收规则。
