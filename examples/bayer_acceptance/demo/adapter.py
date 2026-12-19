"""Trusted smoke adapter for fixed, locally compiled Bayer fixture variants."""

from ctypes import CDLL, POINTER, c_size_t, c_uint, c_uint16
from hashlib import sha256
from importlib import import_module
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np


_PORTFOLIO_PROFILES = {
    "portfolio-strict": "strict",
    "portfolio-near": "near",
    "portfolio-cheap": "stretch",
    "portfolio-dominated": "stretch",
    "portfolio-cfa": "stretch",
}
_VARIANTS = {"original", "pass", "cfa-fail", "area-shortfall", *_PORTFOLIO_PROFILES}
_U16_PTR = POINTER(c_uint16)
_COMPILER_FLAGS = ("-std=c11", "-O2", "-shared", "-fPIC")


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _scenes(iq, split, seed):
    rng = np.random.default_rng(seed)
    width, height = iq["raster"]
    row, col = np.indices((height, width))
    lower, upper = split["base_interval"]
    first_base = rng.integers(lower, upper - len(iq["patterns"]) + 1)
    for index, pattern in enumerate(iq["patterns"]):
        base = first_base + index
        # Separate tiles contain edges with x, y and diagonal normals and texture.
        signal = np.full(row.shape, base, dtype=np.uint16)
        signal[(row < 96) & (col >= rng.integers(42, 55)) & (col < 96)] += 94
        signal[(row < 96) & (row >= rng.integers(42, 55)) & (col >= 128)] += 142
        signal[(row >= 128) & (col < 96) & (row - 128 > col)] += 197
        reverse = (row >= 128) & (col >= 104) & (col < 192) & (row + col > 346)
        signal[reverse] += 167
        detail = (row >= 128) & (col >= 208) & ((row + col) % 2 == 0)
        signal[detail] += 61
        rgb = np.repeat(signal[..., None], 3, axis=2)
        raw = np.empty_like(signal)
        for site, channel in enumerate(pattern):
            y, x = divmod(site, 2)
            raw[y::2, x::2] = rgb[y::2, x::2, "RGB".index(channel)]
        yield {
            "id": f"{split['identifier']}-{pattern}",
            "scene": "axis_edges_diagonal_texture",
            "raw": raw,
            "pattern": pattern,
        }


class SmokeAdapter:
    name = "bayer-cmodel-smoke"

    def __init__(self, config, directory, gate_type):
        self.directory = directory
        self.assets = config["assets"]
        self.variants = {"original"} | {
            name for name in _VARIANTS if f"{name}.c" in self.assets["dependencies"]
        }
        self.iq = _read_json(directory / self.assets["iq"])
        self.gate = gate_type(
            directory / self.assets["quality"],
            directory / self.assets["area_tool"],
            directory / "task.json",
        )
        self.compiler = shutil.which("cc")
        if self.compiler is None:
            raise ValueError("Bayer CModel smoke requires a C compiler named cc")
        self.objective = {
            "purpose": "A Bayer demosaic acceptance plumbing smoke with fixed fixtures.",
            "graph": {
                "variant": "Name of one preregistered CModel fixture",
                "profile": "Required preregistered profile for portfolio variants",
            },
            "audit_sample_unit": "samples",
            **self.gate.objective(),
        }

    def identity(self):
        compiler = subprocess.check_output([self.compiler, "--version"], timeout=10)
        return {
            "gate": self.gate.identity(),
            "compiler_version_sha256": sha256(compiler).hexdigest(),
            "compiler_flags": list(_COMPILER_FLAGS),
            "numpy_version": np.__version__,
        }

    def normalize(self, graph):
        if not isinstance(graph, dict):
            raise ValueError("graph must select a fixed, allowlisted Bayer fixture")
        variant = graph.get("variant")
        if not isinstance(variant, str) or variant not in self.variants:
            raise ValueError("graph must select a fixed, allowlisted Bayer fixture")
        profile = _PORTFOLIO_PROFILES.get(variant)
        required = {"variant", "profile"} if profile is not None else {"variant"}
        if graph.keys() != required or graph.get("profile") != profile:
            raise ValueError("candidate must declare its preregistered quality profile")
        return dict(graph)

    def _source(self, variant):
        return self.directory / (
            self.assets["original"] if variant == "original" else f"{variant}.c"
        )

    def _compile(self, source, output):
        subprocess.run(
            [self.compiler, *_COMPILER_FLAGS, str(source), "-o", str(output)],
            check=True,
            timeout=20,
            capture_output=True,
        )
        library = CDLL(str(output))
        kernel = library.bayer_fixture
        kernel.argtypes = [_U16_PTR, _U16_PTR, c_size_t, c_size_t, c_uint]
        kernel.restype = None
        return kernel

    @staticmethod
    def _run(kernel, raw, pattern):
        rgb = np.empty((*raw.shape, 3), dtype=np.uint16)
        phase_channels = sum(
            "RGB".index(channel) << (2 * phase) for phase, channel in enumerate(pattern)
        )
        kernel(
            raw.ctypes.data_as(_U16_PTR),
            rgb.ctypes.data_as(_U16_PTR),
            raw.shape[1],
            raw.shape[0],
            phase_channels,
        )
        return rgb

    def _measure(self, graph, stage, split, seed):
        variant = graph["variant"]
        source = self._source(variant)
        with TemporaryDirectory(prefix="bayer-cmodel-smoke-") as work:
            work = Path(work)
            reference = self._compile(self._source("original"), work / "original.so")
            candidate = (
                reference
                if variant == "original"
                else self._compile(source, work / "candidate.so")
            )
            frames = list(_scenes(self.iq, split, seed))
            for frame in frames:
                raw, pattern = frame["raw"], frame["pattern"]
                frame["reference"] = self._run(reference, raw, pattern)
                frame["candidate"] = self._run(candidate, raw, pattern)
            profile = {"profile": graph["profile"]} if "profile" in graph else {}
            return self.gate.measure(source, frames, stage=stage, **profile), len(
                frames
            )

    def _development(self, graph, stage):
        split = _read_json(self.directory / self.assets["development"])
        return self._measure(graph, stage, split, split["seed"])[0]

    def baseline(self):
        graph = {"variant": "original"}
        return graph, self._development(graph, "baseline")

    def evaluate(self, graph):
        return self._development(self.normalize(graph), "development")

    def audit(self, graph, seed):
        graph = self.normalize(graph) if graph is not None else {"variant": "original"}
        split = _read_json(self.directory / self.assets["holdout"])
        return self._measure(graph, "audit", split, seed)


def create_adapter(config, project_dir):
    # The project-specific package name keeps manual loaders from reusing another
    # project's copy of these dependencies within the same Python process.
    package = project_dir / "gate_bundle"
    name = f"_bayer_gate_{sha256(str(project_dir).encode()).hexdigest()}"
    spec = spec_from_file_location(
        name, package / "__init__.py", submodule_search_locations=[str(package)]
    )
    module = module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    gate_type = import_module(f"{name}.gate").BayerGate
    return SmokeAdapter(config, project_dir, gate_type)
