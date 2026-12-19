"""Fail closed when Bayer findings diverge from frozen Workflow evidence."""

import json
from pathlib import Path
import shutil

import pytest

from examples.bayer_acceptance.gate import digest
from examples.bayer_acceptance.report import from_run


@pytest.fixture
def clone(sealed_run, tmp_path):
    output = tmp_path / "smoke"
    shutil.copytree(sealed_run, output)
    return output / "workflow"


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path, data):
    path.write_text(json.dumps(data, allow_nan=False), encoding="utf-8")


def _ledger(run):
    return run / "groups" / "single-01"


def _reseal(data):
    data["sha256"] = digest({key: val for key, val in data.items() if key != "sha256"})


def _edit_audit_evidence(run: Path, mutate):
    ledger = _ledger(run)
    audit = _read(ledger / "audit.json")
    state = _read(ledger / "state.json")
    data = audit["evaluation"]["diagnostics"]["bayer_evidence"]
    mutate(audit, data)
    _reseal(data)
    state["audit"] = audit
    _write(ledger / "audit.json", audit)
    _write(ledger / "state.json", state)


def _change_input(audit, data, key):
    data["inputs"] = sorted([key, *data["inputs"][1:]])
    audit["evaluation"]["diagnostics"]["sample_set_hash"] = digest(data["inputs"])


def _change_model(_audit, data):
    data["area"]["cmodel_sha256"] = "1" * 64


def _change_metric(_audit, data):
    data["quality"]["frames"][0]["metrics"]["cfa_site.R.00"]["max_10bit"] = 7


def _change_existing(_audit, data):
    data["existing_passes"] = False


def test_correct_trusted_digest_and_missing_group(sealed_run):
    run = sealed_run / "workflow"
    trusted = _read(run / "autonomy.json")["deliveryDigest"]
    assert from_run(run, expected_sha256=trusted)["target_met"]
    with pytest.raises(ValueError, match="unexpected delivery digest"):
        from_run(run, expected_sha256="0" * 64)
    with pytest.raises(ValueError, match="missing or ambiguous workflow group"):
        from_run(run, group="single-99")


def test_corrupted_delivery_is_rejected(clone):
    summary = clone.with_name("workflow-delivery") / "summary.json"
    summary.write_bytes(summary.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="delivery verification failed"):
        from_run(clone)


def test_frozen_area_target_cannot_be_weakened(clone):
    state_path = _ledger(clone) / "state.json"
    state = _read(state_path)
    state["objective"]["cost_model"]["target_reduction_pct"] = 10
    _write(state_path, state)
    with pytest.raises(ValueError, match="do not match the frozen task"):
        from_run(clone)


def test_private_lock_cannot_drift_from_the_audit(clone):
    state_path = _ledger(clone) / "state.json"
    state = _read(state_path)
    state["locked"]["cost"] = 65
    _write(state_path, state)
    with pytest.raises(ValueError, match="inconsistent independent audit"):
        from_run(clone)


def test_mixing_development_raw_with_audit_invalidates_published_evidence(clone):
    state = _read(_ledger(clone) / "state.json")
    key = state["baseline"]["evaluation"]["diagnostics"]["bayer_evidence"]["inputs"][0]
    _edit_audit_evidence(clone, lambda audit, data: _change_input(audit, data, key))
    with pytest.raises(ValueError, match="delivery and private audit disagree"):
        from_run(clone)


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (_change_model, "locked CModel or prediction changed"),
        (_change_metric, "specialist reading conflicts with its limit"),
        (_change_existing, "measurements disagree with IP checks"),
    ],
)
def test_valid_low_error_retained_decision_does_not_override_hidden_mismatches(
    clone, mutation, message
):
    _edit_audit_evidence(clone, mutation)
    with pytest.raises(ValueError, match=message):
        from_run(clone)


def test_resigned_profile_cannot_disagree_with_the_locked_graph(
    bayer_smoke_runs, tmp_path
):
    from examples.bayer_acceptance.tradeoff import assess_profile

    original, _ = bayer_smoke_runs("portfolio")
    output = tmp_path / "smoke"
    shutil.copytree(original, output)
    run = output / "workflow"

    def forge_profile(_audit, evidence):
        # Both disabled profiles fall back to strict. Only the declared tier
        # changes, so the sealed public numerical measurements still agree.
        evidence["profile"] = "stretch"
        evidence["profile_decision"] = assess_profile(
            evidence["task"],
            evidence["quality"],
            evidence["area"],
            stage="audit",
            profile="stretch",
        )

    _edit_audit_evidence(run, forge_profile)
    with pytest.raises(ValueError, match="locked quality profile changed"):
        from_run(run)
