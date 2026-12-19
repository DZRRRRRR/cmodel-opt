"""Exercise published module commands and their process exit codes."""

import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys

import pytest


_EXAMPLE = Path(__file__).resolve().parent
_ROOT = _EXAMPLE.parents[1]
_DEMO = _EXAMPLE / "demo"


def _command(*args):
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "examples.bayer_acceptance",
            *(str(arg) for arg in args),
        ],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _predict(candidate, *args):
    return _command(
        "predict",
        "--config",
        _EXAMPLE / "predictor.example.json",
        "--baseline",
        _DEMO / "original.c",
        "--candidate",
        _DEMO / candidate,
        *args,
    )


@pytest.mark.parametrize(
    ("candidate", "saving", "status"),
    [("pass.c", 34, 0), ("area-shortfall.c", 25, 1)],
)
def test_predict_exit_codes_and_readings(candidate, saving, status):
    result = _predict(candidate, "--allow-fixture")
    assert result.returncode == status, result.stderr
    report = json.loads(result.stdout)
    assert report["area"] == {
        "saving_pct": saving,
        "target_pct": 34,
        "passed": status == 0,
    }
    assert report["baseline_area"]["value"] == 100
    assert report["candidate_area"]["value"] == 100 - saving
    assert report["fixture"] is True and report["scope"] == "fixture"


def test_predict_explicit_target_and_error_statuses():
    tighter = _predict("pass.c", "--allow-fixture", "--target-pct", "35")
    assert tighter.returncode == 1
    assert json.loads(tighter.stdout)["area"]["target_pct"] == 35
    unlabeled = _predict("pass.c")
    assert unlabeled.returncode == 3
    assert json.loads(unlabeled.stdout)["fixture"] is True
    assert _predict("pass.c", "--allow-fixture", "--target-pct", "NaN").returncode == 2
    assert _predict("missing.c", "--allow-fixture").returncode == 2


def test_report_from_anchored_delivery_and_no_overwrite(sealed_run, tmp_path):
    run = sealed_run / "workflow"
    json_path = tmp_path / "bayer.json"
    html_path = tmp_path / "bayer.html"
    trusted = json.loads((run / "autonomy.json").read_text())["deliveryDigest"]
    args = (
        "report",
        run,
        "--delivery",
        sealed_run / "workflow-delivery",
        "--group",
        "single-01",
        "--expected-sha256",
        trusted,
        "--json",
        json_path,
        "--html",
        html_path,
    )
    assert _command(*args).returncode == 3
    assert not json_path.exists() and not html_path.exists()
    result = _command(*args, "--allow-fixture")
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    full_report = json.loads(json_path.read_text())
    assert summary["decision"] == full_report["decision"] == "target_met"
    assert full_report["quality"]["count"] == 4
    assert "quality" not in summary and summary["quality_passed"] is True
    assert stat.S_IMODE(json_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(html_path.stat().st_mode) == 0o600
    html = html_path.read_text()
    assert html.startswith("<!doctype html>")
    assert "专项画质" in html and "CFA 实采位置" in html
    assert str(sealed_run) not in html
    contents = (json_path.read_bytes(), html_path.read_bytes())
    assert _command(*args, "--allow-fixture").returncode == 2
    assert contents == (json_path.read_bytes(), html_path.read_bytes())


@pytest.mark.parametrize(
    ("scenario", "decision"),
    [("cfa-fail", "quality_failed"), ("area-shortfall", "area_shortfall")],
)
def test_report_returns_nonzero_after_independent_rejection(
    bayer_smoke_runs, scenario, decision
):
    output, _ = bayer_smoke_runs(scenario)
    result = _command("report", output / "workflow", "--allow-fixture")
    assert result.returncode == 1, result.stderr
    assert json.loads(result.stdout)["decision"] == decision


def test_report_bad_anchor_and_unknown_group(sealed_run):
    run = sealed_run / "workflow"
    assert (
        _command(
            "report", run, "--allow-fixture", "--expected-sha256", "0" * 64
        ).returncode
        == 2
    )
    assert (
        _command("report", run, "--allow-fixture", "--group", "single-99").returncode
        == 2
    )


def test_outputs_cannot_use_protected_or_duplicate_paths(sealed_run, tmp_path):
    run = sealed_run / "workflow"
    protected = [
        run / "new-report.json",
        sealed_run / "workflow-delivery" / "new-report.json",
    ]
    for path in protected:
        result = _command("report", run, "--allow-fixture", "--json", path)
        assert result.returncode == 2
        assert not path.exists()
    duplicate = tmp_path / "once"
    result = _command(
        "report", run, "--allow-fixture", "--json", duplicate, "--html", duplicate
    )
    assert result.returncode == 2 and not duplicate.exists()


def test_brief_and_project_fragment_use_frozen_defaults():
    brief = _command("brief")
    assert brief.returncode == 0, brief.stderr
    assert "Bayer" in brief.stdout and "34%" in brief.stdout and "50" in brief.stdout
    assert "CFA" in brief.stdout
    fragment = _command("brief", "--project-fragment")
    assert fragment.returncode == 0, fragment.stderr
    config = json.loads(fragment.stdout)
    assert config["mode"] == "single" and config["strategy"] == "research"
    leadership = config["leadResearch"]
    assert leadership["version"] == 2 and leadership["depth"] == "deep"
    assert leadership["brief"] == brief.stdout.strip()
    assert "34" in fragment.stdout and "CFA".lower() in fragment.stdout.lower()


def test_brief_matches_explicit_config_files_and_reports_invalid_paths(tmp_path):
    explicit = _command(
        "brief",
        "--task",
        _EXAMPLE / "task.json",
        "--quality",
        _EXAMPLE / "quality.json",
    )
    assert explicit.returncode == 0, explicit.stderr
    assert explicit.stdout == _command("brief").stdout
    assert _command("brief", "--task", tmp_path / "missing.json").returncode == 2


def test_check_images_rejects_missing_arguments_and_manifest(tmp_path):
    missing_args = _command("check-images")
    assert missing_args.returncode == 2
    assert "--pairs" in missing_args.stderr
    output = tmp_path / "output.json"
    result = _command(
        "check-images", "--pairs", tmp_path / "no-pairs.json", "--json", output
    )
    assert result.returncode == 2 and not output.exists()


@pytest.mark.parametrize(
    ("scenario", "accepted"),
    [("portfolio", False), ("portfolio-authorized", True)],
)
def test_explicit_accept_authorized_does_not_create_an_authorization(
    bayer_smoke_runs, scenario, accepted
):
    output, _ = bayer_smoke_runs(scenario)
    args = ("report", output / "workflow", "--allow-fixture")
    strict = _command(*args)
    assert strict.returncode == 1, strict.stderr
    explicit = _command(*args, "--accept-authorized")
    assert explicit.returncode == (0 if accepted else 1), explicit.stderr
    assert json.loads(strict.stdout) == json.loads(explicit.stdout)
    report = json.loads(explicit.stdout)
    assert report["target_met"] is False and report["approval_met"] is accepted


def test_frontier_uses_only_sealed_development_without_audit(
    bayer_smoke_runs, tmp_path
):
    output, _ = bayer_smoke_runs("portfolio")
    run = tmp_path / "development-only"
    shutil.copytree(output / "workflow", run)
    ledger = run / "groups" / "single-01"
    audit_path = ledger / "audit.json"
    audit = json.loads(audit_path.read_bytes())
    audit_path.unlink()
    state_path = ledger / "state.json"
    state = json.loads(state_path.read_bytes())
    state["audit"] = None
    state_path.write_text(json.dumps(state))
    (run / ".holdout.seed").unlink(missing_ok=True)
    meta_path = run / "experiment.json"
    meta = json.loads(meta_path.read_bytes())
    meta["phase"] = "locked"
    meta_path.write_text(json.dumps(meta))
    output_path = tmp_path / "frontier.json"

    command = _command("frontier", run, "--group", "single-01", "--json", output_path)
    assert command.returncode == 0, command.stderr
    result = json.loads(command.stdout)
    assert json.loads(output_path.read_text()) == result
    assert result["stage"] == "development_only" and result["fixture"] is True
    assert result["portfolio"]["frontier_ids"] == ["c001", "c002", "c003"]
    steps = result["portfolio"]["steps"]
    assert [
        (row["from_id"], row["to_id"], row["extra_saving_pp"]) for row in steps
    ] == [("c001", "c002", 4), ("c002", "c003", 7)]
    assert [row["psnr_loss_db"] for row in steps] == pytest.approx(
        [50.246562 - 49.870822, 49.870822 - 49.614202], abs=2e-6
    )
    assert "target_met" not in result and "audit_passed" not in result
    held = audit["evaluation"]["diagnostics"]["bayer_evidence"]
    for secret in (
        audit["decimal_seed"],
        audit["seed_commitment"],
        *held["inputs"],
        held["golden_sha256"],
        *(frame["id"] for frame in held["quality"]["frames"]),
    ):
        assert secret not in command.stdout
    assert not audit_path.exists()
    assert not run.with_name(run.name + "-delivery").exists()
    assert _command("frontier", run, "--group", "single-99").returncode == 2
    assert _command("frontier", run, "--json", output_path).returncode == 2

    state["locked"] = None
    state_path.write_text(json.dumps(state))
    meta["phase"] = "search"
    meta_path.write_text(json.dumps(meta))
    before_lock = _command("frontier", run)
    assert before_lock.returncode == 0, before_lock.stderr
    portfolio = json.loads(before_lock.stdout)["portfolio"]
    assert portfolio["selected_id"] is None
    assert portfolio["frontier_ids"] == ["c001", "c002", "c003"]
