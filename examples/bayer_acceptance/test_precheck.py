"""Exercise read-only Bayer quality preflight on synthetic image files."""

import json
from pathlib import Path

import numpy as np
import pytest

from examples.bayer_acceptance.demo.adapter import _scenes
from examples.bayer_acceptance.precheck import image_precheck


HERE = Path(__file__).resolve().parent


@pytest.fixture
def dataset(tmp_path):
    iq = json.loads((HERE / "demo/iq.json").read_text())
    split = json.loads((HERE / "demo/development.json").read_text())
    manifest = {"frames": []}
    for index, frame in enumerate(_scenes(iq, split, split["seed"])):
        raw = frame["raw"]
        original = np.repeat(raw[..., None], 3, axis=2)
        inputs = {"raw": raw, "reference": original, "candidate": original}
        record = {key: frame[key] for key in ("id", "scene", "pattern")}
        for role, array in inputs.items():
            relative = f"images/{index}-{role}.npy"
            path = tmp_path / relative
            path.parent.mkdir(exist_ok=True)
            np.save(path, array)
            record[role] = relative
        manifest["frames"].append(record)
    return manifest


def _precheck(directory, manifest, *, task=None):
    pairs_path = directory / "pairs.json"
    pairs_path.write_text(json.dumps(manifest))
    task_path = HERE / "task.json"
    if task is not None:
        task_path = directory / "task.json"
        task_path.write_text(json.dumps(task))
    return image_precheck(pairs_path, task_path, HERE / "quality.json")


def test_precheck_returns_full_image_evidence_without_writing(tmp_path, dataset):
    pairs_path = tmp_path / "pairs.json"
    pairs_path.write_text(json.dumps(dataset))
    initial = set(tmp_path.rglob("*"))
    result = image_precheck(pairs_path, HERE / "task.json", HERE / "quality.json")
    assert set(tmp_path.rglob("*")) == initial
    assert result.keys() == {"stage", "quality", "task", "policy"}
    assert result["stage"] == "quality_preflight"
    assert result["quality"]["passes"]
    assert result["quality"]["exact"]
    assert result["quality"]["count"] == 4
    assert "target_met" not in json.dumps(result)


def test_explicit_single_pattern_and_quality_failure(tmp_path, dataset):
    task = json.loads((HERE / "task.json").read_text())
    task.update(required_patterns=["RGGB"], min_development_frames=1)
    dataset["frames"] = dataset["frames"][:1]
    assert _precheck(tmp_path, dataset, task=task)["quality"]["passes"]
    candidate = tmp_path / dataset["frames"][0]["candidate"]
    array = np.load(candidate, allow_pickle=False).copy()
    array[..., 0] += 1
    np.save(candidate, array)
    result = _precheck(tmp_path, dataset, task=task)
    assert not result["quality"]["passes"]
    assert not result["quality"]["exact"]


@pytest.mark.parametrize(
    "kind", ["object", "floating", "out-of-bit-depth", "not-npy", "trailing"]
)
def test_precheck_rejects_invalid_arrays(tmp_path, dataset, kind):
    candidate = tmp_path / dataset["frames"][0]["candidate"]
    array = np.load(candidate, allow_pickle=False)
    if kind == "object":
        np.save(candidate, np.zeros(array.shape, dtype=object))
    elif kind == "floating":
        np.save(candidate, array.astype(float))
    elif kind == "out-of-bit-depth":
        array[0, 0, 0] = 1024
        np.save(candidate, array)
    elif kind == "not-npy":
        candidate.write_bytes(b"wrong file")
    else:
        with candidate.open("ab") as stream:
            stream.write(b"extra bytes")
    with pytest.raises(ValueError):
        _precheck(tmp_path, dataset)


@pytest.mark.parametrize("kind", ["absolute", "traversal", "link", "extra-field"])
def test_precheck_rejects_other_inputs(tmp_path, dataset, kind):
    row = dataset["frames"][0]
    target = tmp_path / row["candidate"]
    if kind == "absolute":
        row["candidate"] = str(target)
    elif kind == "traversal":
        row["candidate"] = "../input.npy"
    elif kind == "link":
        link = tmp_path / "link.npy"
        link.symlink_to(target)
        row["candidate"] = link.name
    else:
        row["unrecognized"] = "configuration"
    with pytest.raises(ValueError):
        _precheck(tmp_path, dataset)


def test_precheck_requires_task_coverage(tmp_path, dataset):
    dataset["frames"] = dataset["frames"][:1]
    with pytest.raises(ValueError, match="insufficient development frame count"):
        _precheck(tmp_path, dataset)


def test_precheck_rejects_duplicate_raw_despite_different_pattern_or_type(
    tmp_path, dataset
):
    rows = dataset["frames"]
    assert rows[0]["pattern"] != rows[1]["pattern"]
    original = np.load(tmp_path / rows[0]["raw"], allow_pickle=False)
    np.save(tmp_path / rows[1]["raw"], original.astype(">u4"))
    with pytest.raises(ValueError, match="duplicate RAW"):
        _precheck(tmp_path, dataset)
