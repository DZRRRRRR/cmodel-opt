"""Read manifest-declared Bayer image pairs and assess development quality."""

from pathlib import Path

import numpy as np

from .gate import _frames, _require_coverage, read_json, validate_task
from .quality import PATTERNS, assess


_IMAGE_FIELDS = ("raw", "reference", "candidate")
_FRAME_FIELDS = {"id", "scene", "pattern", *_IMAGE_FIELDS}


def _load_array(directory, relative, role):
    if not isinstance(relative, str) or not relative or "\x00" in relative:
        raise ValueError(f"{role} must name a relative .npy file")
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or path.suffix != ".npy":
        raise ValueError(f"{role} must name a relative .npy file beneath the manifest")
    source = directory / path
    try:
        if source.resolve() != source or not source.is_file():
            raise ValueError(f"{role} must name a regular local .npy file")
        with source.open("rb") as stream:
            if stream.read(6) != b"\x93NUMPY":
                raise ValueError("invalid NumPy header")
            stream.seek(0)
            array = np.load(stream, allow_pickle=False)
            if not isinstance(array, np.ndarray) or array.dtype.kind not in "iu":
                raise ValueError("expected an integer NumPy array")
            if stream.read(1):
                raise ValueError("unexpected bytes after NumPy array")
    except (OSError, ValueError, EOFError, OverflowError) as error:
        raise ValueError(f"cannot load {role} as an integer .npy array") from error
    return array


def _load_frames(manifest, directory):
    if (
        not isinstance(manifest, dict)
        or manifest.keys() != {"frames"}
        or not isinstance(manifest["frames"], list)
    ):
        raise ValueError("pairs manifest must contain only a frames array")
    for row in manifest["frames"]:
        if not isinstance(row, dict) or row.keys() != _FRAME_FIELDS:
            raise ValueError(
                "each pair must declare only id, scene, pattern, raw, reference, candidate"
            )
        if not all(
            isinstance(row[field], str) and row[field].strip()
            for field in ("id", "scene")
        ):
            raise ValueError("pair id and scene must be nonempty strings")
        if row["pattern"] not in PATTERNS:
            raise ValueError("invalid Bayer pattern in pairs manifest")
        yield {
            **row,
            **{role: _load_array(directory, row[role], role) for role in _IMAGE_FIELDS},
        }


def image_precheck(pairs_path, task_path, quality_path):
    """Return quality preflight for existing images without running CModels."""
    task = read_json(task_path)
    policy = read_json(quality_path)
    validate_task(task, policy)
    path = Path(pairs_path).resolve(strict=True)
    frames = _frames(
        _load_frames(read_json(path), path.parent), policy, task, set(), []
    )
    quality = assess(frames, policy)
    _require_coverage(task, quality, stage="development")
    return {
        "stage": "quality_preflight",
        "quality": quality,
        "task": task,
        "policy": policy,
    }
