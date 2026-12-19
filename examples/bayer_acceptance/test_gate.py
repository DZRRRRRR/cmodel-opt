"""Check composition and frozen-input invariants at the Bayer evaluator boundary."""

import json

import numpy as np
import pytest

from examples.bayer_acceptance.demo.__main__ import stage_project
from examples.bayer_acceptance.demo.adapter import _scenes
from examples.bayer_acceptance.gate import BayerGate
from ispopt.workflow.model_context import model_state


@pytest.fixture
def setup_gate(tmp_path):
    directory = stage_project(tmp_path / "project").parent
    iq = json.loads((directory / "iq.json").read_text())
    split = json.loads((directory / "development.json").read_text())
    frames = list(_scenes(iq, split, split["seed"]))
    for frame in frames:
        rgb = np.repeat(frame["raw"][..., None], 3, axis=2)
        frame.update(reference=rgb, candidate=rgb.copy())
    return directory, frames


def _load(directory):
    return BayerGate(
        directory / "quality.json",
        directory / "predictor.example.json",
        directory / "task.json",
    )


def test_existing_veto_survives_perfect_quality_and_preserves_evidence(setup_gate):
    directory, frames = setup_gate
    gate = _load(directory)
    old_margin = {
        "measure": "old_ip_check",
        "scope": "overall",
        "direction": "max",
        "observed": 11,
        "limit": 10,
        "margin": -1,
    }
    existing = {
        "passes": False,
        "exact": False,
        "diagnostics": {
            "quality_margins": [old_margin],
            "quality_failures": [old_margin],
            "resource_components": {"logic": 123},
        },
    }
    evaluation = gate.measure(directory / "original.c", frames, existing=existing)
    assert evaluation["passes"] is False and evaluation["exact"] is False
    diagnostics = evaluation["diagnostics"]
    assert diagnostics["bayer_evidence"]["quality"]["passes"] is True
    assert diagnostics["bayer_evidence"]["quality"]["exact"] is True
    assert old_margin in diagnostics["quality_margins"]
    assert old_margin in diagnostics["quality_failures"]
    assert "resource_components" not in diagnostics
    assert existing["diagnostics"]["quality_margins"] == [old_margin]


@pytest.mark.parametrize("alias_pattern", ["RGGB", "BGGR"])
def test_duplicate_raw_cannot_inflate_sample_count(setup_gate, alias_pattern):
    directory, frames = setup_gate
    duplicate = {
        **frames[0],
        "id": "same-raw-new-id",
        "pattern": alias_pattern,
        "raw": frames[0]["raw"].copy(),
    }
    with pytest.raises(ValueError, match="duplicate RAW"):
        _load(directory).measure(directory / "original.c", [*frames, duplicate])


def test_raw_and_output_depths_are_validated_independently(setup_gate):
    directory, frames = setup_gate
    high_raw = [{**frame, "raw": 4 * frame["raw"]} for frame in frames]
    high_raw[0]["raw"][0, 0] = 4095
    with pytest.raises(ValueError, match="within bit depth"):
        _load(directory).measure(directory / "original.c", high_raw)

    task_path = directory / "task.json"
    task = json.loads(task_path.read_text())
    task["raw_bit_depth"] = 12
    task_path.write_text(json.dumps(task))
    gate = _load(directory)
    result = gate.measure(directory / "original.c", high_raw)
    assert result["passes"] and result["exact"]

    high_raw[0]["raw"][0, 0] = 4096
    with pytest.raises(ValueError, match="within bit depth"):
        gate.measure(directory / "original.c", high_raw)


@pytest.mark.parametrize(
    ("part", "key", "changed"),
    [("policy", "min_support", 9), ("task", "target_reduction_pct", 35)],
)
def test_in_memory_configuration_drift_stops_evaluation(setup_gate, part, key, changed):
    directory, frames = setup_gate
    gate = _load(directory)
    getattr(gate, part)[key] = changed
    with pytest.raises(ValueError, match="policy changed"):
        gate.measure(directory / "original.c", frames)


def test_task_without_explicit_raw_depth_uses_quality_depth(setup_gate):
    directory, frames = setup_gate
    task_path = directory / "task.json"
    task = json.loads(task_path.read_text())
    task.pop("raw_bit_depth", None)
    task_path.write_text(json.dumps(task))
    gate = _load(directory)
    assert gate.measure(directory / "original.c", frames)["passes"]
    frames[0]["raw"][0, 0] = 1024
    with pytest.raises(ValueError, match="within bit depth"):
        gate.measure(directory / "original.c", frames)


def test_model_projection_shares_only_declared_development_readings(setup_gate):
    directory, frames = setup_gate
    gate = _load(directory)
    baseline = gate.measure(directory / "original.c", frames, stage="baseline")
    frames[0]["candidate"][100, 100, 0] += 7  # R at this even RGGB photosite.
    failure = gate.measure(directory / "cfa-fail.c", frames)
    assert not failure["passes"]
    private = failure["diagnostics"]["bayer_evidence"]
    state = {
        "task": "bayer-cmodel-smoke",
        "objective": gate.objective(),
        "baseline": {"id": "original", "status": "baseline", "evaluation": baseline},
        "attempts": [
            {"id": "c001", "status": "scored", "round": 1, "evaluation": failure}
        ],
        "rounds": [{"attempts": ["c001"]}],
        "limits": {"rounds": 1, "batch": 1},
    }
    projected = model_state(state, research=True)
    readings = projected["attempts"][0]["evaluation"]["diagnostics"]
    expected = {
        "measure": "bayer_cfa_site_max",
        "observed": 7,
        "limit": 0,
        "margin": -7,
        "scope": "overall",
        "direction": "max",
    }
    assert expected in readings["quality_margins"]
    assert expected in readings["quality_failures"]

    payload = json.dumps(projected)
    for secret in (
        "bayer_evidence",
        "golden_sha256",
        private["golden_sha256"],
        *private["inputs"],
        *(frame["id"] for frame in frames),
    ):
        assert secret not in payload
