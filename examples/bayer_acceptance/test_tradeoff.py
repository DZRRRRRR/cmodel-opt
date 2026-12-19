"""Check explicit gain profiles against the original Bayer quality evidence."""

from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from examples.bayer_acceptance import quality as quality_module
from examples.bayer_acceptance.demo.adapter import _scenes
from examples.bayer_acceptance.gate import read_json
from examples.bayer_acceptance.tradeoff import (
    assess_profile,
    portfolio,
    validate_tradeoff,
)


HERE = Path(__file__).resolve().parent


def _task(*, authorized=True):
    task = read_json(HERE / "task.json")
    task["tradeoff"] = {
        "baseline_value_decimal": "100" if authorized else None,
        "profiles": [
            {
                "id": "near",
                "psnr_gt_db": 49.8,
                "min_saving_pct": 34,
                "reserve_pp": 3,
                "authorized": authorized,
            },
            {
                "id": "stretch",
                "psnr_gt_db": 49.5,
                "min_saving_pct": 40,
                "reserve_pp": 7,
                "authorized": False,
            },
        ],
    }
    return task


def _area(value):
    return {"value": float(value), "value_decimal": str(value)}


def _images(*, near=False, strict_boundary=False):
    iq = read_json(HERE / "demo/iq.json")
    if strict_boundary:
        iq["raster"] = [400, 250]
    split = read_json(HERE / "demo/development.json")
    frame = next(_scenes(iq, split, split["seed"]))
    reference = np.repeat(frame["raw"][..., None], 3, axis=2)
    candidate = reference.copy()
    if near:
        candidate += 3
        candidate[: candidate.shape[0] // 4] += 1
    if strict_boundary:
        # Each channel has 100000 samples and SSE=1023**2, exactly 50 dB.
        difference = np.full(reference.shape[:2], 3, dtype=np.uint16)
        difference.flat[:20937] = 4
        difference.flat[20937:20943] = 2
        candidate += difference[..., None]
    return {**frame, "reference": reference, "candidate": candidate}


def _quality(
    *, near=False, enforce_cfa=False, insufficient=False, strict_boundary=False
):
    policy = read_json(HERE / "quality.json")
    if near or strict_boundary:
        policy["border"]["p99_limit_10bit"] = 4
    if (near or strict_boundary) and not enforce_cfa:
        policy["cfa_site"].update(p99_limit_10bit=4, max_limit_10bit=4)
    if insufficient:
        policy["min_support"] = 100_000_000
    return quality_module.assess(
        [_images(near=near, strict_boundary=strict_boundary)], policy
    )


def test_old_task_uses_strict_quality_and_raw_cost():
    task = read_json(HERE / "task.json")
    task.pop("tradeoff", None)
    validate_tradeoff(task)
    result = assess_profile(task, _quality(), _area("65"))
    assert result["passes"]
    assert result["strict_passes"]
    assert result["hard_passes"]
    assert result["cost"] == 65
    assert result["active_profile"]["id"] == "strict"


def test_profile_requires_explicit_request_and_keeps_strict_quality_evidence():
    task = _task()
    validate_tradeoff(task)
    result = _quality(near=True)
    before = deepcopy(result)
    joint = result["frames"][0]["metrics"]["psnr"]
    assert 49.8 < joint["db"] < 50
    assert not result["passes"]
    assert not assess_profile(task, result, _area("66"))["passes"]
    accepted = assess_profile(task, result, _area("66"), profile="near")
    assert accepted["active_profile"]["id"] == "near"
    assert accepted["hard_passes"]
    assert accepted["passes"]
    assert not accepted["strict_passes"]
    assert accepted["psnr_violations"] == 0
    assert accepted["cost"] == 69
    assert result == before


def test_area_floor_is_exact_before_float_rounding():
    report = _quality(near=True)
    task = _task()
    assert assess_profile(task, report, _area("66"), profile="near")["passes"]
    large = _area("66.000000000000000000000000000001")
    assert large["value"] == 66
    assert not assess_profile(task, report, large, profile="near")["passes"]


def test_exact_psnr_boundary_uses_strict_greater_than():
    report = _quality(strict_boundary=True)
    channel = report["frames"][0]["metrics"]["psnr.R"]
    assert channel["required"]
    assert channel["samples"] == 100_000
    assert channel["sse"] == 1023**2
    assert channel["db"] == 50
    result = assess_profile(_task(), report, _area("60"))
    assert not result["passes"]
    assert result["psnr_violations"] == 4
    assert assess_profile(_task(), report, _area("60"), profile="near")["passes"]


def test_profile_applies_frame_threshold_to_required_channels():
    frame = _images()
    frame["candidate"][..., 0] += 4
    policy = read_json(HERE / "quality.json")
    for name in ("border", "cfa_site", "false_color"):
        policy[name]["p99_limit_10bit"] = 4
        policy[name]["max_limit_10bit"] = 4
    report = quality_module.assess([frame], policy)
    required = assess_profile(_task(), report, _area("60"), profile="near")
    assert report["metrics"]["psnr"]["db"] > 50
    assert report["metrics"]["psnr.R"]["db"] < 49.8
    assert required["hard_passes"]
    assert not required["passes"]
    assert required["psnr_violations"] == 1
    policy["require_channel_psnr"] = False
    optional = quality_module.assess([frame], policy)
    assert assess_profile(_task(), optional, _area("60"), profile="near")["passes"]


@pytest.mark.parametrize("veto", ["specialist", "coverage", "existing"])
def test_hard_vetoes_are_never_waived(veto):
    result = _quality(
        near=True, enforce_cfa=veto == "specialist", insufficient=veto == "coverage"
    )
    if veto == "specialist":
        assert any(
            key.startswith("cfa_site.")
            for key in result["failures"]["frames"][result["frames"][0]["id"]]
        )
    if veto == "coverage":
        assert result["failures"]["coverage"]
    assessment = assess_profile(
        _task(), result, _area("60"), profile="near", existing_passes=veto != "existing"
    )
    assert not assessment["hard_passes"]
    assert not assessment["passes"]


@pytest.mark.parametrize(
    "which,overrides",
    [
        (0, {"id": "bad id"}),
        (1, {"id": "near"}),
        (0, {"psnr_gt_db": 49.85}),
        (0, {"psnr_gt_db": 50}),
        (1, {"psnr_gt_db": 49.9}),
        (0, {"min_saving_pct": 33}),
        (1, {"min_saving_pct": 33}),
        (0, {"reserve_pp": 0}),
        (1, {"reserve_pp": 3}),
        (1, {"reserve_pp": 41}),
        (0, {"authorized": 1}),
    ],
)
def test_rejects_invalid_profiles(which, overrides):
    task = _task()
    task["tradeoff"]["profiles"][which].update(overrides)
    with pytest.raises(ValueError):
        validate_tradeoff(task)


@pytest.mark.parametrize("baseline", [None, 100, "NaN", "-100", "0"])
def test_authorized_profile_requires_positive_finite_string_baseline(baseline):
    task = _task()
    task["tradeoff"]["baseline_value_decimal"] = baseline
    with pytest.raises(ValueError):
        validate_tradeoff(task)


def test_explicit_unauthorized_profile_falls_back_to_strict():
    task = _task(authorized=False)
    report = _quality(near=True)
    for profile in ("near", "stretch"):
        fallback = assess_profile(task, report, _area("60"), profile=profile)
        assert fallback["active_profile"]["id"] == "strict"
        assert not fallback["passes"]
        assert assess_profile(task, _quality(), _area("60"), profile=profile)["passes"]
    with pytest.raises(ValueError):
        assess_profile(task, report, _area("60"), profile="unknown")


def test_baseline_remains_strict_and_matches_frozen_predictor():
    report = _quality()
    task = _task()
    measured = assess_profile(task, report, _area("100"), stage="baseline")
    assert measured["passes"]
    assert measured["active_profile"]["id"] == "strict"
    with pytest.raises(ValueError):
        assess_profile(task, report, _area("100"), stage="baseline", profile="near")
    with pytest.raises(ValueError):
        assess_profile(
            task, report, _area(Decimal("100.0000000000000000000001")), stage="baseline"
        )


def _portfolio_candidate(report, area, profile="strict", *, existing_passes=True):
    return {
        "quality": report,
        "area": _area(area),
        "profile": profile,
        "existing_passes": existing_passes,
    }


@pytest.mark.parametrize(
    ("strict_area", "near_area", "advice", "target_best", "strict_shortfall"),
    [
        ("66", "63", "strict_target_available", "strict", 0),
        ("70", "66", "repair_psnr_first", "near", 4),
        ("70", "67", "seek_new_structure", None, 4),
    ],
)
def test_portfolio_advice_depends_on_area_headroom(
    strict_area, near_area, advice, target_best, strict_shortfall
):
    original = {"task": _task(), "area": _area("100")}
    attempts = [
        ("strict", _portfolio_candidate(_quality(), strict_area)),
        ("near", _portfolio_candidate(_quality(near=True), near_area, "near")),
        ("vetoed", _portfolio_candidate(_quality(), "20", existing_passes=False)),
    ]
    result = portfolio(original, attempts, selected_id="strict")
    assert result["development_advice"] == advice
    assert result["strict_best_id"] == "strict"
    assert result["target_best_quality_id"] == target_best
    assert result["strict_shortfall_pp"] == strict_shortfall
    assert result["max_saving_id"] == "near"
    rows = {row["id"]: row for row in result["candidates"]}
    assert rows["near"]["area_headroom_pp"] == 66 - int(near_area)
    assert rows["strict"]["area_headroom_pp"] == 66 - int(strict_area)
    assert rows["strict"]["strict_sse_repair_pct"] == 0
    assert rows["near"]["strict_sse_repair_pct"] > 0
    assert rows["vetoed"]["area_headroom_pp"] == 46
    assert not rows["vetoed"]["frontier"]


def test_portfolio_exact_50_db_requires_at_least_one_sse_repair():
    quality = _quality(strict_boundary=True)
    channel = quality["frames"][0]["metrics"]["psnr.B"]
    joint = quality["frames"][0]["metrics"]["psnr"]
    assert channel["db"] == joint["db"] == 50
    assert joint["sse"] == 3 * channel["sse"]
    result = portfolio(
        {"task": _task(), "area": _area("100")},
        [("boundary", _portfolio_candidate(quality, "66", "near"))],
        selected_id=None,
    )
    assert result["development_advice"] == "repair_psnr_first"
    row = result["candidates"][0]
    assert row["area_headroom_pp"] == 0
    assert row["psnr_deficit_db"] == 0
    # A one-unit correction in the individual channel is a larger fraction
    # of its SSE than the same correction to the joint, three-channel SSE.
    assert row["strict_sse_repair_pct"] == 100 / 1023**2
