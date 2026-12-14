# 可插拔面积工具契约

`ispopt.workflow.area` 公开 v1 的请求构造、响应校验和相对基准比较。受信适配器可以在独立的报告步骤构造请求、调用团队自己的工具，再把输出映射为响应。此模块不启动工具、不读写报告、不修改冻结状态或搜索排序。现有 `assets.area_tool` 和 `evaluate()` 的代理评分照常工作。硬件结果进入独立证据记录。

- 请求的 `candidate_hash` 与 `baseline_hash` 是两版冻结资产 SHA-256。测量基线时两者都填基线的哈希。`input_ref` 是原始输入的逻辑引用，`input_hash` 标识比较两版共用的输入集合。约束、工具配置分别有 SHA-256，`scope` 标识工况和测量边界。基线和候选使用同一 run 和 group。
- 响应必须与请求的完整 `request_id` 一致，同时保留候选、基线与配置的标识。`tool` 提供名称和版本。报告引用含逻辑引用与报告内容 SHA-256。模块只校验引用格式，调用方负责校验文件内容和权限。
- `resource_proxy` 使用 `score`，`physical_area` 使用 `um2` 或 `mm2`。比较要求同量类型、同单位、同工具版本、同工况、同配置以及同一基准。接口不会自动换算单位。可比较时有符号变化为候选减基准；基准为零时百分比为空。
- 状态为 `not_configured`、`timeout`、`invalid`、`failed` 或 `success`。非成功响应的值与不确定性均为 null，并附诊断。已知工具身份继续记录，未配置时可以为空。有效的零与缺失不同。
- 成功响应需要报告引用。绝对不确定性以同一单位提供，未提供时填写原因，例如工具仅给出点估计。置信水平、方法和测量边界可在引用报告中说明。

以下可直接在仓库根目录运行。各哈希和值为接口夹具，不属于硬件或 MATF 测量。

```sh
python3 - <<'PY'
from hashlib import sha256
from ispopt.workflow.area import compare_to_baseline, make_request, make_response

def digest(label):
    return sha256(label.encode()).hexdigest()

base = digest("fixture baseline")
common = dict(
    run="interface-fixture", group="single-01", baseline_hash=base,
    input_hash=digest("shared inputs"), input_ref="artifact:interface-fixture",
    constraints_hash=digest("frozen constraints"), config_hash=digest("tool config"),
    quantity="physical_area", unit="um2", scope="fixture top module",
)
baseline = make_request(candidate_hash=base, **common)
candidate = make_request(candidate_hash=digest("fixture candidate"), **common)

def result(request, value, label):
    return make_response(
        request, status="success", tool={"name": "interface-fixture", "version": "1"},
        value=value, uncertainty_reason="fixture has no uncertainty estimate",
        report={"ref": f"artifact:{label}", "sha256": digest(label)},
    )

print(compare_to_baseline(candidate, result(candidate, 80, "candidate-report"),
                          baseline, result(baseline, 100, "baseline-report")))
PY
```

受信适配器可在自己的报告方法中调用 `validate_request` 后提交冻结工况，映射工具超时或无效返回，并用 `validate_response` 检查外部提供的响应。不要把独立面积证据写入 `evaluate()` 的 `cost` 字段。
