"""Exercise the real Workflow 4.1 lock, audit and Bayer acceptance outcomes."""

import json
from pathlib import Path
import shutil
import stat

import pytest

from examples.bayer_acceptance.demo.__main__ import run_smoke, stage_project
from ispopt.workflow.project import Project
from ispopt.workflow.verification import verify_delivery


pytestmark = pytest.mark.skipif(
    shutil.which("cc") is None, reason="requires a C compiler"
)


def _state(path: Path):
    return json.loads(
        (path / "workflow" / "groups" / "single-01" / "state.json").read_text()
    )


@pytest.mark.parametrize(
    ("scenario", "decision", "retained", "saving"),
    [
        ("pass", "target_met", "c001", 34),
        ("cfa-fail", "quality_failed", "original", 34),
        ("area-shortfall", "area_shortfall", "c001", 25),
    ],
)
def test_autonomous_bayer_acceptance(
    bayer_smoke_runs, scenario, decision, retained, saving
):
    output, report = bayer_smoke_runs(scenario)
    assert report["fixture"] is True
    assert report["scope"] == "fixture"
    assert report["locked_id"] == "c001"
    assert report["retained_id"] == retained
    assert report["decision"] == decision
    assert report["target_met"] == (scenario == "pass")
    assert report["area"]["saving_pct"] == saving
    assert report["area"]["passed"] is (saving >= 34)
    assert report["retained_saving_pct"] == (saving if retained != "original" else 0)
    assert report["quality"]["metrics"]["psnr"]["db"] > 50

    state = _state(output)
    baseline = state["baseline"]["evaluation"]
    assert baseline["exact"] and baseline["cost"] == 100
    candidate = state["attempts"][0]["evaluation"]
    assert candidate["passes"] and not candidate["exact"]
    development = candidate["diagnostics"]["bayer_evidence"]
    audit = state["audit"]
    assert audit["status"] == "complete" and audit["frame_pairs"] == 4
    independent = audit["evaluation"]["diagnostics"]["bayer_evidence"]
    assert development["policy_sha256"] == independent["policy_sha256"]
    assert development["task_sha256"] == independent["task_sha256"]
    assert set(development["inputs"]).isdisjoint(independent["inputs"])
    assert {row["id"] for row in development["quality"]["frames"]}.isdisjoint(
        row["id"] for row in independent["quality"]["frames"]
    )

    for evidence in (development, independent):
        assert evidence["policy"]["diagonal_edges"] is True
        for frame in evidence["quality"]["frames"]:
            diagonal = frame["metrics"]["zipper.diagonal"]
            assert diagonal["support"] >= evidence["policy"]["min_support"]
            assert diagonal["passes"] is True

    if scenario == "cfa-fail":
        assert audit["reason"] == "holdout quality failed"
        assert not audit["evaluation"]["passes"]
        failures = report["quality"]["failures"]["frames"]
        assert len(failures) == 4
        assert all(
            name.startswith("cfa_site.")
            for frame_failures in failures.values()
            for name in frame_failures
        )
    else:
        assert audit["evaluation"]["passes"]
    assert verify_delivery(output / "workflow-delivery")["valid"]
    assert stat.S_IMODE(output.stat().st_mode) == 0o700
    assert json.loads((output / "bayer-report.json").read_text()) == report
    html = (output / "bayer-report.html").read_text()
    assert html.startswith("<!doctype html>")
    assert "专项画质" in html and "CFA 实采位置" in html
    for private_value in (
        str(output),
        audit["decimal_seed"],
        audit["seed_commitment"],
        *independent["inputs"],
        independent["golden_sha256"],
        "FIXTURE_AREA_SCORE",
        state["attempts"][0]["hypothesis"],
    ):
        assert private_value not in html


def test_staged_project_freezes_compiler_inputs_and_evaluators(tmp_path):
    manifest = stage_project(tmp_path / "project")
    project = Project.load(manifest)
    frozen = project.frozen()
    assert set(project.paths.values()) >= {
        manifest.parent / asset
        for asset in (
            "kernel.h",
            "pass.c",
            "gate_bundle/gate.py",
            "fixture_predictor.py",
        )
    }
    header = manifest.parent / "kernel.h"
    header.write_bytes(header.read_bytes() + b"\n")
    assert project.frozen() != frozen


def test_plugin_rejects_unreviewed_graphs_and_keeps_holdout_out_of_development(
    tmp_path,
):
    project = Project.load(stage_project(tmp_path / "project"))
    assert project.paths["holdout"].is_file()
    project.paths["holdout"].unlink()
    adapter = project.load_adapter(trust_plugin=True)
    with pytest.raises(ValueError, match="allowlisted"):
        adapter.normalize({"variant": "../untrusted.c"})
    assert adapter.baseline()[1]["passes"]
    assert adapter.evaluate({"variant": "cfa-fail"})["passes"]


def test_existing_output_directory_is_untouched(tmp_path):
    marker = tmp_path / "bayer-report.json"
    marker.write_text("existing file")
    with pytest.raises(FileExistsError):
        run_smoke(tmp_path, "pass")
    assert marker.read_text() == "existing file"


@pytest.mark.parametrize(
    ("scenario", "locked", "decision", "passed", "saving", "ranking_cost"),
    [
        ("portfolio", "c001", "area_shortfall", False, 31, 69),
        ("portfolio-authorized", "c003", "authorized_tradeoff", True, 42, 65),
    ],
)
def test_preregistered_portfolio_has_one_independent_acceptance(
    bayer_smoke_runs, scenario, locked, decision, passed, saving, ranking_cost
):
    output, report = bayer_smoke_runs(scenario)
    assert report["locked_id"] == report["retained_id"] == locked
    assert report["decision"] == decision
    assert report["area"]["saving_pct"] == saving
    assert report["target_met"] is False
    assert report["approval_met"] is passed
    assert report["strict_quality_passed"] is (not passed)
    assert report["ranking_cost"] == ranking_cost
    portfolio = report["portfolio"]
    assert portfolio["strict_best_id"] == "c001"
    assert portfolio["target_best_quality_id"] == "c002"
    assert portfolio["max_saving_id"] == "c003"
    assert portfolio["frontier_ids"] == ["c001", "c002", "c003"]
    assert "dominated" in portfolio["candidates"][3]["reasons"]
    assert not portfolio["candidates"][4]["hard_passes"]
    assert not portfolio["candidates"][3]["eligible"]

    state = _state(output)
    assert len(state["rounds"]) == 1
    assert len(state["attempts"]) == 5
    assert state["audit"]["frame_pairs"] == 4
    assert state["audit"]["evaluation"]["cost"] == ranking_cost
    assert state["audit"]["evaluation"]["passes"]
    assert verify_delivery(output / "workflow-delivery")["valid"]

    raw_area, worst_psnr = [], []
    for attempt in state["attempts"]:
        score = attempt["evaluation"]
        evidence = score["diagnostics"]["bayer_evidence"]
        assert attempt["graph"]["profile"] == evidence["profile"]
        raw_area.append(evidence["area"]["value"])
        metrics = evidence["quality"]["metrics"]
        worst_psnr.append(
            min(
                row["db"]
                for key, row in metrics.items()
                if key.startswith("psnr") and row["required"] and row["db"] is not None
            )
        )

    assert raw_area == [69, 65, 58, 63, 50]
    assert worst_psnr[0] > 50
    assert 49.8 < worst_psnr[1] < 50
    assert 49.5 < worst_psnr[2] < 49.8
    assert worst_psnr[2] == worst_psnr[3]
    assert worst_psnr[4] > 50
    cfa = state["attempts"][4]["evaluation"]
    assert cfa["passes"] is False
    assert any(
        problem.startswith("cfa_site")
        for problem in cfa["diagnostics"]["bayer_evidence"]["profile_decision"][
            "hard_failures"
        ]
    )
