"""Validate isolated HTML rendering and the public fields of the private report."""

from html.parser import HTMLParser

from examples.bayer_acceptance.view import render_html


class Markup(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.tags = []
        self.text = []
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text.append(data)


def _metric(value, frame="edge-rggb"):
    return {
        "p99_10bit": value,
        "max_10bit": value,
        "p99_frame": frame,
        "max_frame": frame,
        "support": 2048,
        "coverage": "covered",
        "passes": False,
    }


def _psnr(value, **overrides):
    return {
        "scope": "rgb_joint",
        "db": value,
        "passes": True,
        "exact": False,
        "required": True,
        "worst_frame": "edge-rggb",
        **overrides,
    }


def _report():
    return {
        "scope": "fixture",
        "fixture": True,
        "decision": "quality_failed",
        "target_met": False,
        "locked_id": "c001",
        "retained_id": "original",
        "retained_saving_pct": 0,
        "area": {"target_pct": 34, "saving_pct": 36.25, "passed": True},
        "baseline_area": {
            "unit": "score",
            "value": 100,
            "tool": "synthetic-score-fixture",
            "tool_version": "1",
        },
        "candidate_area": {
            "unit": "score",
            "value": 63.75,
            "tool": "synthetic-score-fixture",
            "tool_version": "1",
        },
        "policy": {
            "bit_depth": 10,
            "psnr_gt_db": 50,
            "min_support": 8,
            "cfa_site": {"p99_limit_10bit": 0, "max_limit_10bit": 0},
        },
        "quality": {
            "bit_depth": 10,
            "count": 4,
            "passes": False,
            "metrics": {
                "psnr": _psnr(64.23),
                "psnr.R": _psnr(60.5, scope="R"),
                "psnr.G": _psnr(None, scope="G", exact=True, worst_frame=None),
                "psnr.B": _psnr(49.8, scope="B", passes=False, required=False),
                "cfa_site.R.00": _metric(7),
                "zipper.diagonal": _metric(8),
            },
            "frames": [
                {
                    "id": "edge-rggb",
                    "pattern": "RGGB",
                    "scene": "neutral_edge",
                    "exact": False,
                    "passes": False,
                    "metrics": {"psnr": _psnr(64.23)},
                },
                {
                    "id": "flat-gbrg",
                    "pattern": "GBRG",
                    "exact": True,
                    "passes": True,
                    "metrics": {"psnr": _psnr(None, exact=True)},
                },
            ],
            "failures": {
                "frames": {"edge-rggb": {"cfa_site.R.00": ["max_10bit exceeds 0"]}}
            },
        },
    }


def test_fixture_report_discloses_prediction_and_rollback():
    source = render_html(_report())
    visible = " ".join(Markup(source).text)
    header = " ".join(Markup(source.split("</header>", 1)[0]).text)
    assert "CFA 实采位置峰值 7，允许 0，1 帧受影响。已保留原版。" in header
    for reading in (
        "合成样本（fixture）",
        "未经过实际布局布线（P&R）验证",
        "画质未通过",
        "34%",
        "36.25%",
        "0%",
        "c001",
        "original",
        "63.75 score",
        "候选预测降幅达标",
        "synthetic-score-fixture",
        "主 PSNR · RGB 联合",
        "64.23 dB",
        "R 通道 PSNR",
        "G 通道 PSNR",
        "B 通道 PSNR",
        "∞",
        "未达参考值",
        "2,048",
        "CFA 实采位置 · R（行 0／列 0）",
        "拉链纹 · 斜向切向",
        "edge-rggb",
        "RGGB",
        "峰值超过 0（10 位码值）",
    ):
        assert reading in visible
    assert source.startswith("<!doctype html>")
    assert '<html lang="zh-CN">' in source


def test_exact_requirement_and_ip_check_failure_are_explicit():
    report = _report()
    report["decision"] = "exact_required"
    report["ip_checks_passed"] = False
    report["task"] = {"raw_bit_depth": 12}
    report["quality"].update(exact=False, passes=True, failures={})
    report["candidate_area"].update(
        scope="demosaic core", report_identity_source="partially_verified"
    )
    report["baseline_area"]["report_identity_source"] = "configured"
    source = render_html(report)
    visible = " ".join(Markup(source).text)
    for reading in (
        "Bayer 优化验收",
        "未达到逐位一致要求",
        "原 IP 的额外检查未通过",
        "RAW 12 位 → 输出 10 位",
        "预测统计范围",
        "demosaic core",
        "原版报告身份来源",
        "来自配置",
        "候选报告身份来源",
        "由预测报告部分验证",
        "展开验收样本",
        "Bayer 相位",
        "GBRG",
        "逐位一致",
        "存在像素差异",
    ):
        assert reading in visible
    assert "Bayer 近似优化验收" not in visible
    assert "<details>" in source


def test_cost_mismatch_is_distinct_from_area_shortfall():
    report = _report()
    report["decision"] = "cost_mismatch"
    report["ip_checks_passed"] = True
    visible = " ".join(Markup(render_html(report)).text)
    assert "复核预测成本不一致" in visible
    assert "预测降幅未达目标" not in visible
    assert "原 IP 的额外检查未通过" not in visible
    assert "锁定时与独立复核得到的预测成本不一致。已保留原版。" in visible


def test_report_with_green_mode_and_missing_metric_support():
    report = _report()
    report["fixture"] = False
    report["scope"] = "cmodel_prediction"
    report["decision"] = "area_shortfall"
    report["area"].update(passed=False, saving_pct=25)
    report["retained_saving_pct"] = 25
    report["retained_id"] = report["locked_id"]
    report["quality"]["metrics"] = {
        "psnr": _psnr(65, scope="green"),
        "false_color": {"status": "not_applicable"},
        "zipper.y": {
            "support": 0,
            "coverage": "insufficient",
            "p99_10bit": None,
            "max_10bit": None,
            "passes": False,
        },
    }
    report["quality"]["failures"] = {
        "coverage": {"zipper.y": ["insufficient support (0 < 8)"]}
    }
    source = render_html(report)
    visible = " ".join(Markup(source).text)
    header = " ".join(Markup(source.split("</header>", 1)[0]).text)
    assert "候选预测降幅比目标少约 9 个百分点。已保留锁定候选。" in header
    for reading in (
        "CModel 面积预测",
        "预测降幅未达目标",
        "绿色单平面",
        "中性边缘伪色",
        "不适用",
        "Y 切向",
        "覆盖不足（0 个，要求至少 8 个）",
    ):
        assert reading in visible
    assert "合成样本" not in visible
    assert "R 通道 PSNR" not in visible
    assert "Infinity" not in visible


def test_untrusted_labels_are_text_and_private_fields_are_excluded():
    report = _report()
    label = '<img src=x onerror="alert(1)"> & 候选'
    report.update(
        {
            "locked_id": label,
            "audit_path": "/sensitive/company/audit.json",
            "decimal_seed": "secret-holdout-seed",
            "raw": "secret-image-payload",
        },
    )
    report["quality"]["metrics"]["psnr"]["worst_frame"] = label
    report["candidate_area"]["tool"] = "/sensitive/company/internal_predictor"
    report["quality"]["failures"]["frames"]["edge-rggb"]["cfa_site.R.00"].append(
        "/sensitive/stack.py"
    )
    source = render_html(report)
    parsed = Markup(source)
    assert label in parsed.text
    assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in source
    assert all(tag not in {"img", "script", "iframe", "link"} for tag, _ in parsed.tags)
    assert all(
        not (attrs.keys() & {"src", "href", "onerror", "onclick"})
        for _, attrs in parsed.tags
    )
    assert "default-src 'none'" in source
    for secret in ("/sensitive/", "secret-holdout-seed", "secret-image-payload"):
        assert secret not in source


def test_report_without_audit_renders_unavailable_values():
    visible = " ".join(Markup(render_html({"decision": "retained_original"})).text)
    assert "保留原版" in visible
    assert "暂无 PSNR 数据" in visible
    assert "暂无专项指标数据" in visible
    assert "暂无可显示的验收记录" in visible
    assert "None" not in visible


def test_highlight_uses_actual_frame_failures_and_counts_each_frame_once():
    report = _report()
    report["quality"]["metrics"]["cfa_site.G.10"] = _metric(9)
    report["quality"]["failures"]["frames"] = {
        "edge-rggb": {
            "cfa_site.R.00": ["max_10bit exceeds 0"],
            "cfa_site.G.10": ["max_10bit exceeds 0"],
        },
        "flat-gbrg": {"cfa_site.R.00": ["max_10bit exceeds 0"]},
    }
    source = render_html(report)
    header = " ".join(Markup(source.split("</header>", 1)[0]).text)
    assert "CFA 实采位置峰值 9，允许 0，2 帧受影响。" in header
    assert "斜向切向" not in header


def test_highlight_uses_psnr_failure_and_coverage_when_present():
    report = _report()
    report["quality"]["metrics"]["psnr"] = _psnr(49.5, passes=False)
    report["quality"]["failures"] = {
        "frames": {"edge-rggb": {"psnr": ["rgb_joint PSNR must be > 50 dB"]}}
    }
    header = " ".join(Markup(render_html(report).split("</header>", 1)[0]).text)
    assert "PSNR 最差 49.5 dB，要求严格大于 50 dB，1 帧受影响。" in header
    report["quality"]["failures"] = {
        "coverage": {"zipper.diagonal": ["insufficient support (0 < 8)"]}
    }
    header = " ".join(Markup(render_html(report).split("</header>", 1)[0]).text)
    assert "1 项画质检查覆盖不足，例如拉链纹 · 斜向切向。" in header


def _candidate(candidate_id, **overrides):
    return {
        "id": candidate_id,
        "profile": "strict",
        "eligible": True,
        "strict_passes": True,
        "hard_passes": True,
        "saving_pct": 31.0,
        "extra_vs_strict_pp": 0.0,
        "worst_psnr_db": 50.42,
        "worst_psnr_metric": "psnr.G",
        "psnr_deficit_db": 0.0,
        "reserve_pp": 0.0,
        "net_saving_pct": 31.0,
        "frontier": True,
        "reasons": [],
        **overrides,
    }


def test_authorized_tradeoff_keeps_development_and_single_audit_separate():
    report = _report()
    report.update(
        decision="authorized_tradeoff",
        target_met=False,
        approval_met=True,
        audit_passed=True,
        strict_quality_passed=False,
        locked_id="c002",
        retained_id="c002",
        retained_saving_pct=35.5,
        active_profile={
            "id": "near",
            "authorized": True,
            "psnr_gt_db": 48,
            "min_saving_pct": 34,
            "reserve_pp": 1,
        },
    )
    report["area"]["saving_pct"] = 35.5
    report["quality"]["metrics"] = {
        "psnr": _psnr(52),
        "psnr.G": _psnr(49, scope="G", passes=False),
    }
    report["quality"]["failures"] = {
        "frames": {"edge-rggb": {"psnr.G": ["G PSNR must be > 50 dB"]}}
    }
    report["portfolio"] = {
        "candidates": [
            _candidate("c001", worst_psnr_db=None, worst_psnr_metric=None),
            _candidate(
                "c002",
                profile="near",
                strict_passes=False,
                saving_pct=35.5,
                extra_vs_strict_pp=4.5,
                worst_psnr_db=49.3,
                psnr_deficit_db=0.7,
                reserve_pp=1,
                net_saving_pct=34.5,
                reasons=["psnr.G"],
            ),
            _candidate(
                "c003",
                profile="stretch",
                eligible=False,
                strict_passes=False,
                saving_pct=37,
                extra_vs_strict_pp=6,
                worst_psnr_db=47,
                psnr_deficit_db=3,
                net_saving_pct=37,
                reasons=["not_authorized"],
            ),
            _candidate(
                "c004",
                eligible=False,
                strict_passes=False,
                hard_passes=False,
                saving_pct=41,
                net_saving_pct=41,
                frontier=False,
                reasons=["cfa_site.R.00", "coverage", "ip_checks", "dominated"],
            ),
        ],
        "strict_best_id": "c001",
        "target_best_quality_id": "c002",
        "max_saving_id": "c002",
        "frontier_ids": ["c001", "c002"],
        "selected_id": "c002",
        "target_pct": 34,
    }
    source = render_html(report)
    audit, portfolio = source.split('<section class="portfolio">', 1)
    audit_visible = " ".join(Markup(audit).text)
    portfolio_visible = " ".join(Markup(portfolio).text)
    for expected in (
        "授权例外通过，原标准未达",
        "通过预授权档位的独立盲验（PSNR > 48 dB）",
        "本次审批档位",
        "锁定候选独立盲验",
        "原标准画质",
        "已预授权",
        "原标准失败帧与覆盖缺口",
        "PSNR 必须严格大于 50 dB",
        "35.5%",
    ):
        assert expected in audit_visible
    for expected in (
        "列表仅使用开发集",
        "一次独立盲验只用于实际锁定候选",
        "严格代表",
        "面积达标中画质优选",
        "硬约束内最大预测降幅",
        "实际锁定",
        "帕累托前沿",
        "档位可选",
        "放宽已获预授权",
        "未获预授权",
        "硬拒绝",
        "档位 stretch",
        "原标准未达",
        "CFA 实采位置 · R（行 0／列 0）",
        "专项覆盖不足",
        "原 IP 检查未通过",
        "被其他方案支配",
        "排序净值",
        "相对严格代表 +4.5 个百分点",
        "低于原门槛 0.7 dB",
        "预留量 1 个百分点",
        "34.5%",
        "35.5%",
        "∞",
    ):
        assert expected in portfolio_visible
    assert "c003" not in audit_visible and "c004" not in audit_visible
    assert "34.5%" not in audit_visible
    assert "49.3 dB" not in audit_visible


def test_comparison_appears_only_on_a_synthetic_report():
    report = _report()
    report["fixture_comparison"] = {
        "locked_id": "c001",
        "retained_saving_pct": 31,
        "target_pct": 34,
        "worst_psnr_db": 50.246,
    }
    visible = " ".join(Markup(render_html(report)).text)
    assert "配对合成对照" in visible
    assert "最差 PSNR 为 50.246 dB，最终预测降幅 31%，低于 34% 目标。" in visible
    report.update(fixture=False, scope="cmodel_prediction")
    assert "配对合成对照" not in render_html(report)


def test_frontier_steps_and_strict_profile_show_distinct_thresholds():
    report = _report()
    report["active_profile"] = {
        "id": "strict",
        "min_saving_pct": 0,
        "reserve_pp": 0,
        "psnr_gt_db": 50,
        "authorized": True,
    }
    report["portfolio"] = {
        "target_pct": 34,
        "candidates": [
            _candidate(
                "c001",
                profile="near",
                authorized=False,
                strict_passes=True,
                reasons=["not_authorized", "insufficient_saving"],
            ),
        ],
        "strict_shortfall_pp": 3,
        "steps": [
            {
                "from_id": "c001",
                "to_id": "c002",
                "extra_saving_pp": 4,
                "psnr_loss_db": 0.37574,
            },
            {
                "from_id": "c002",
                "to_id": "c003",
                "extra_saving_pp": 7,
                "psnr_loss_db": 0.25662,
            },
            {
                "from_id": "c003",
                "to_id": "c004",
                "extra_saving_pp": 1,
                "psnr_loss_db": None,
            },
        ],
    }
    visible = " ".join(Markup(render_html(report)).text)
    for text in (
        "严格档无额外面积门槛，项目目标以页首为准",
        "按严格标准可选",
        "严格代表距原目标 3 个百分点",
        "各步相对上一候选",
        "c001 → c002  · +4 个百分点 · PSNR 变化 −0.376 dB",
        "c002 → c003  · +7 个百分点 · PSNR 变化 −0.257 dB",
        "c003 → c004  · +1 个百分点 · 逐位一致 → 有限 PSNR",
    ):
        assert text in visible
    assert "最低预测降幅 0%" not in visible
    assert "无适用预授权" not in visible
    del report["portfolio"]["steps"]
    assert "前沿边际变化" not in render_html(report)


def test_development_advice_uses_candidate_evidence_and_disappears_without_it():
    report = _report()
    portfolio = {
        "target_pct": 34,
        "target_best_quality_id": "c002",
        "candidates": [
            _candidate("c002", area_headroom_pp=1, strict_sse_repair_pct=2.927),
        ],
        "development_advice": "repair_psnr_first",
    }
    report["portfolio"] = portfolio
    visible = " ".join(Markup(render_html(report)).text)
    assert "可先修复  c002" in visible
    assert "达到 34% 仍有 1 个百分点的预测面积余量" in visible
    assert "至少降低约 2.93%。修复后仍需逐帧、逐通道复测。" in visible
    del portfolio["candidates"][0]["strict_sse_repair_pct"]
    assert "开发建议" not in render_html(report)
    portfolio["development_advice"] = "seek_new_structure"
    assert "可先保留严格版本，再探索不同的算法结构。" in render_html(report)
    portfolio["development_advice"] = "other"
    assert "开发建议" not in render_html(report)
