"""MATF architecture development and isolated holdout adapter."""

from hashlib import sha256
from itertools import islice, zip_longest
import json
from random import Random
import re
import sys

import numpy as np

from benchmark.matf.evaluate import LIMITS
from benchmark.matf.scenes import COUNTS, SCENES, SEEDS, samples
from benchmark.matf_arch import cli as arch
from benchmark.matf_arch.graph import (
    Executable,
    LIMITS as GRAPH_LIMITS,
    ancestors,
    validate,
    value_range,
)
from benchmark.matf_arch.quality import (
    PROBE_LIMITS,
    compare,
    fixed_probes,
    old_results,
)
from benchmark.matf_arch.resource import (
    CYCLES_PER_FINE_PIXEL,
    MAX_EXPANDED_POINTS,
    MAX_LANES,
    MAX_PHASE_POINTS,
    MEMORY_SCALE,
    READ_SUBCYCLES,
    WORD_BITS,
)
from benchmark.resource import INTRINSICS, compiler

from ispopt.explore.engine import fingerprint
from ispopt.workflow import development_panel


TASK = "matf-arch"


GRAPH_RULES = {
    "topology": (
        "Nodes are topological. map level L has ceil(H/2^L) by ceil(W/2^L); the terminal is a level-0 "
        "unsigned 10-bit frame map. For a port, shift the consumer coordinate into the source level, "
        "add source-coordinate dy/dx in [-4,4], and clip to replicate edges. "
        "phase_x/phase_y use the target coordinate modulo 2, 4 or 8."
    ),
    "global_barrier": (
        "sum evaluates its kernel per sample then accumulates in signed 64 bits; declare a result that fits "
        "the int32 ABI and correct range. scalar reads only reductions or pixel counts and can broadcast. "
        "A global cut decision is known after its reduction completes. A spatial map needed by both the "
        "reduction and another raster stage is shared across stages."
    ),
    "packing": (
        "Fix a bit allocation and prove each field's bounds before shifting or adding. Signed nodes must "
        "return [-2^(bits-1),2^(bits-1)-1]; unsigned nodes return [0,min(2^bits-1,INT_MAX)]. "
        "The ABI is signed int32; shifts must have valid operands/counts. Protect rounding, division by zero and border semantics."
    ),
    "integer_body": (
        "Supply only the function body, with initialized int/const int locals, decimal integers, p[i], "
        "integer expressions, assignments, if/else, return and bounded incrementing for loops. "
        "No pointers, casts, arrays, calls, macros or floating point. Use static p indices or a constant-bound "
        "loop that Clang can fully unroll. Dynamic patch loads are unscorable."
    ),
    "optimized_llvm": (
        "The body may be legal C yet unscorable after Clang -O2. Use supported scalar arithmetic, compares/selects "
        "and static reads. Intrinsics must be in llvm_intrinsic_prefixes. A masked max(0,a-b) can be "
        "canonicalized to unsupported llvm.usub.sat even if no intrinsic is written."
    ),
    "llvm_intrinsic_prefixes": sorted(INTRINSICS),
}


RESOURCE_RULES = {
    "layout": {
        "frame": "Materialize and retain through the last live consumer. Copies and overlapping lifetimes count.",
        "line": (
            "Requires exactly one effective physical raster consumer after LLVM dead reads are removed and "
            "inline paths are expanded. Multiple offsets read by one consumer are OK. A reduction is a raster consumer; "
            "a scalar is not. A shared map used by both a cut reduction and a later raster stage cannot be line-cached "
            "under this model. The row span is derived from coordinates, including cross-level phases and borders."
        ),
        "inline": (
            "Recompute at each output point. Only repeated calls at the same clipped coordinate within that point "
            "are shared. Wider fan-out and composed neighborhoods can multiply logic, reads and routing."
        ),
    },
    "throughput": {
        "cycle_budget_per_output_pixel": CYCLES_PER_FINE_PIXEL,
        "read_subcycles": READ_SUBCYCLES,
        "lanes": [1, MAX_LANES],
        "max_inline_calls_per_point": MAX_EXPANDED_POINTS,
        "max_phase_boundary_points": MAX_PHASE_POINTS,
        "description": "Use the smallest lane count meeting the fixed schedule; reject graphs with no feasible lane count.",
    },
    "score": (
        f"Weighted optimized logic and address/port routing scale with lanes. Memory is peak replicated live bits "
        f"rounded up per {MEMORY_SCALE} bits; traffic is read/write bits rounded up per {WORD_BITS} bits per output pixel. "
        "Lower resolution changes samples and storage, not a stage's per-lane logic width."
    ),
}


QUALITY_RULES = {
    "exact": "Exact means stored development output pixels equal the reference; it does not prove equivalence.",
    "bounded": (
        "Compare full-image and per-scene errors to the original; protect clean-target static/moving regions, "
        "motion ghost direction and flat-field noise. Check reference response, motion and flash suppression, "
        "and a real coarse-path intervention using the actual graph."
    ),
}


def declared_consumers(graph, source):
    active = ancestors(graph)
    pending, seen = [source], {source}
    output = []
    while pending:
        origin = pending.pop()
        for node in graph["nodes"]:
            if node["id"] not in active or node["id"] in seen:
                continue
            if not any(port.get("source") == origin for port in node["inputs"]):
                continue
            seen.add(node["id"])
            if node["storage"] == "inline":
                pending.append(node["id"])
            else:
                output.append(
                    {
                        "node": node["id"],
                        "kind": node["kind"],
                        "storage": node["storage"],
                    }
                )
    return output


def failure_guidance(error, graph, delta):
    """Map recognizable evaluator failures to advice, without invoking the evaluator."""
    reason = str(error)
    line = re.search(r"line cache (\w+) needs exactly one raster consumer", reason)
    if line:
        name = line[1]
        node = next((n for n in graph["nodes"] if n["id"] == name), {})
        return {
            "stage": "resource",
            "code": "line_consumer_count",
            "locations": [
                {"node": name, "field": "storage", "value": node.get("storage")}
            ],
            "declared_consumer_paths": declared_consumers(graph, name),
            "advice": (
                "Check whether this node feeds a global reduction and a later stage, or several effective raster stages. "
                "Use frame for shared data, keep one effective raster consumer, or budget inline recomputation. "
                "The listed paths are from declared ports; LLVM may eliminate unused reads."
            ),
        }
    intrinsic = re.search(r"@?(llvm\.[a-zA-Z0-9_.]+)", reason)
    if intrinsic and ("unsupported" in reason or "未支持" in reason):
        changed = set(delta.get("added", ())) | {
            name
            for name, fields in delta.get("changed_nodes", {}).items()
            if "body" in fields
        }
        active = ancestors(graph)
        candidates = [
            n for n in graph["nodes"] if n["id"] in active and n["id"] in changed
        ]
        suspects = [
            n
            for n in candidates
            if "-" in n["body"] and ("?" in n["body"] or "if" in n["body"])
        ]
        if not suspects:
            suspects = candidates
        locations = [
            {
                "node": n["id"],
                "field": "body",
                "source_excerpt": next(
                    (
                        line.strip()[:180]
                        for line in n["body"].splitlines()
                        if "-" in line and ("?" in line or "if" in line)
                    ),
                    n["body"].strip()[:180],
                ),
            }
            for n in suspects[:4]
        ]
        if intrinsic[1].startswith("llvm.usub.sat."):
            advice = (
                "Inspect bounded max(0,a-b) or a>b ? a-b : 0 in the changed bodies. Clang can fuse either into an "
                "unscorable unsigned saturated subtraction. With a proven safe signed difference d=a-b, "
                "consider d & ~(d >> 31) on this Clang ABI, or restore the corresponding supported original "
                "expression. Confirm the compiled result through the next ordinary scored slot; lowering can depend on context."
            )
        else:
            advice = (
                "Clang emitted an intrinsic outside the scoring whitelist after optimization. Inspect the changed body "
                "and replace the triggering expression with a supported operation or the relevant original expression."
            )
        return {
            "stage": "resource",
            "code": "unsupported_llvm_intrinsic",
            "intrinsic": intrinsic[1],
            "locations": locations,
            "location_basis": "suspected changed bodies; compiler did not name a node",
            "advice": advice,
        }
    return None


def quality_margins(stats, probes):
    rows = []

    def add(measure, observed, scope="overall"):
        limit = LIMITS[measure]
        rows.append(
            {
                "measure": measure,
                "scope": scope,
                "observed": observed,
                "limit": limit,
                "margin": limit - observed,
            }
        )

    overall = stats["overall"]
    for measure, field in (
        ("all_vs_original_mae", "vs_original_mae"),
        ("pixel_vs_original_p99", "vs_original_p99"),
        ("pixel_vs_original_max", "vs_original_max"),
    ):
        add(measure, overall[field])
    for scene in SCENES:
        s = stats[scene]
        add("scene_vs_original_mae", s["vs_original_mae"], scene)
        for measure, field in (
            ("clean_scene_mae_regression", "all_mae"),
            ("static_region_mae_regression", "static_mae"),
            ("motion_region_mae_regression", "motion_mae"),
            ("motion_ghost_regression", "motion_ghost"),
        ):
            baseline = s["original"][field]
            if baseline is not None:
                add(measure, s["candidate"][field] - baseline, scene)
    s = stats["read_noise"]
    add(
        "read_noise_rmse_vs_input_ratio",
        s["candidate"]["all_rmse"] / s["input"]["all_rmse"],
        "read_noise",
    )
    for key, observed in probes.get("interventions", {}).items():
        limit = PROBE_LIMITS[key]
        margin = observed - limit if "_min_" in key else limit - observed
        rows.append(
            {
                "measure": key,
                "scope": "probe",
                "observed": observed,
                "limit": limit,
                "margin": margin,
            }
        )
    return rows


def summary(result):
    graph_error = result["error"]
    resource = result["cost"]
    probes = result.get("fixed_probes", {})
    diagnostics = {
        "quality_failures": result.get("quality_failures", []),
        "quality_margins": quality_margins(result["scene_metrics"], probes),
        "fixed_probes": probes,
        "scene_metrics": result["scene_metrics"],
        "counterexamples": result.get("counterexamples", []),
        "node_signals": result.get("node_signals", []),
        "resource_components": resource.get("components", {}),
        "resource": resource,
    }
    if "diagnostic_error" in result:
        diagnostics["diagnostic_error"] = result["diagnostic_error"]
    return {
        "passes": result["passes"],
        "exact": graph_error["max"] == 0,
        "cost": resource["total"],
        "error": graph_error,
        "diagnostics": diagnostics,
    }


_TRACE_COLUMNS = (
    "current_center",
    "reference_center",
    "fine_spatial_current",
    "fine_spatial_reference",
    "fine_temporal_confidence",
    "middle_temporal_delta_nearest",
    "middle_temporal_confidence_nearest",
    "original_output",
)
_TRACE_LIMIT = 512
_TRACE_SCAN_FRAMES = 64
_TRACE_SCAN_PIXELS_PER_FRAME = 2048


def _trace_planes(frame, cached):
    output, levels, _ = cached
    fine, middle = levels[:2]
    planes = (
        frame.current,
        frame.reference,
        fine.current,
        fine.reference,
        fine.confidence,
        middle.temporal_delta,
        middle.confidence,
        output,
    )
    height, width = output.shape
    coarse_shape = ((height + 1) // 2, (width + 1) // 2)
    for index, plane in enumerate(planes):
        shape = coarse_shape if index in (5, 6) else output.shape
        if plane.shape != shape or plane.dtype.kind not in "iu":
            raise ValueError("unexpected cached MATF trace plane")
    return planes


def _trace_row(planes, index):
    y, x = divmod(index, planes[-1].shape[1])
    return [
        int(plane[y // 2, x // 2] if column in (5, 6) else plane[y, x])
        for column, plane in enumerate(planes)
    ]


def _information_trace(frames, expected):
    """Retain both a frame-balanced sample and same-center output contrasts."""
    planes = [
        _trace_planes(frame, cached)
        for frame, cached in islice(
            zip(frames, expected, strict=True), _TRACE_SCAN_FRAMES
        )
    ]
    random = Random(6197)
    positions = [
        random.sample(
            range(data[-1].size), min(data[-1].size, _TRACE_SCAN_PIXELS_PER_FRAME)
        )
        for data in planes
    ]
    # The walk takes one randomized position per frame at a time. The initial
    # sample is chosen without looking at any comparison or oracle output.
    uniform = []
    first = {}
    pairs = {}
    for batch in zip_longest(*positions):
        for frame_index, pixel in enumerate(batch):
            if pixel is None:
                continue
            if len(uniform) < _TRACE_LIMIT:
                uniform.append((frame_index, pixel))
            current, reference, *_, output = planes[frame_index]
            key = (int(current.flat[pixel]), int(reference.flat[pixel]))
            value = int(output.flat[pixel])
            point = (frame_index, pixel)
            representative, observed = first.setdefault(key, (point, value))
            if key not in pairs and value != observed:
                pairs[key] = (representative, point)

    balanced = _TRACE_LIMIT // 2
    chosen = dict.fromkeys(uniform[:balanced])
    conflicts = list(pairs.values())
    random.shuffle(conflicts)
    for pair in conflicts:
        new = [point for point in pair if point not in chosen]
        if len(chosen) + len(new) <= _TRACE_LIMIT:
            chosen.update((point, None) for point in new)
        if len(chosen) >= _TRACE_LIMIT:
            break
    for point in uniform[balanced:]:
        if len(chosen) >= _TRACE_LIMIT:
            break
        chosen.setdefault(point, None)
    return {
        "version": 1,
        "columns": list(_TRACE_COLUMNS),
        "rows": [_trace_row(planes[frame], pixel) for frame, pixel in chosen],
    }


_REPLAY_SCENES = ("static_texture", "local_motion", "flash", "scene_cut")
_REPLAY_TREATMENTS = (
    ("remove_motion_confidence", "spatial_motion_0", "mask", (1 << 20) - 1),
    ("remove_cross_scale_history", "history_1", "fix", 0),
    ("force_frame_cut", "cut", "fix", 1),
)
_REPLAY_COLUMNS = (
    ("current_pixel", 0, 1023),
    ("previous_pixel", 0, 1023),
    ("spatial_current", 0, 1023),
    ("spatial_previous", 0, 1023),
    ("motion_confidence", 0, 255),
    ("nearest_coarse_history", -2048, 2047),
    ("cut_flag", 0, 1),
)


def _replay_split(frame):
    if frame.scene in _REPLAY_SCENES:
        index = frame.sequence - SCENES.index(frame.scene) * COUNTS["dev"]
        if index in (0, 1):
            return ("development", "challenge")[index]
    return None


def _replay_frames(frames, expected):
    """Use the first transition of two fixed sequences per development scene."""
    seen = set()
    for frame, cached in zip(frames, expected, strict=True):
        split = _replay_split(frame)
        if split is not None and frame.sequence not in seen:
            seen.add(frame.sequence)
            yield frame, cached, split
    if len(seen) != 2 * len(_REPLAY_SCENES):
        raise ValueError("development replay scenes or sequence splits are incomplete")


def _replay_points(shape, sequence):
    height, width = shape
    random = Random(11839 + sequence)
    for block_y in range(4):
        for block_x in range(4):
            yield (
                block_y,
                block_x,
                random.randrange(block_y * height // 4, (block_y + 1) * height // 4),
                random.randrange(block_x * width // 4, (block_x + 1) * width // 4),
            )


def _replay_samples(frame, baseline, signals, split, graph_id):
    def token(kind, *parts):
        return fingerprint(
            ["matf-development-replay-v1", graph_id, kind, frame.sequence, *parts]
        )[:24]

    sequence = token("sequence")
    frame_id = token("frame", 0)
    spatial = signals["spatial_motion_0"]
    history = signals["history_1"]
    cut = int(signals["cut"])
    for block_y, block_x, y, x in _replay_points(baseline.shape, frame.sequence):
        packed = int(spatial[y, x])
        yield (
            y,
            x,
            {
                "sequence": sequence,
                "frame": frame_id,
                "block": token("block", 0, block_y, block_x),
                "point": token("point", 0, y, x),
                "split": split,
                "inputs": [
                    int(frame.current[y, x]),
                    int(frame.reference[y, x]),
                    packed & 1023,
                    (packed >> 10) & 1023,
                    packed >> 20,
                    int(history[y // 2, x // 2]),
                    cut,
                ],
                "original": int(baseline[y, x]),
            },
        )


def _development_replay(graph, frames, expected):
    """Measure paired changes on the exactly validated original development graph."""
    graph_id = fingerprint(graph)
    observation = graph["output"]
    nodes = {node["id"]: node for node in graph["nodes"]}
    sources = tuple(source for _, source, _, _ in _REPLAY_TREATMENTS)
    panels = [
        {
            "id": identifier,
            "source_node": source,
            "observation_node": observation,
            "change": {"kind": kind, "value": value},
            "columns": [
                {"name": name, "min": low, "max": high}
                for name, low, high in _REPLAY_COLUMNS
            ],
            "output_range": list(value_range(nodes[observation])),
            "rows": [],
        }
        for identifier, source, kind, value in _REPLAY_TREATMENTS
    ]
    with Executable(graph) as model:
        if not set(sources).issubset(model.active):
            raise ValueError("development replay intervention source is inactive")
        for frame, cached, split in _replay_frames(frames, expected):
            pair = (frame.current, frame.reference)
            baseline, signals = model(*pair, observe=sources)
            if not np.array_equal(baseline, cached[0]):
                raise ValueError(
                    "development replay original differs from the cached reference"
                )
            points = list(_replay_samples(frame, baseline, signals, split, graph_id))
            for panel in panels:
                source = panel["source_node"]
                change = panel["change"]
                original = signals[source]
                value = change["value"]
                replacement = (
                    original & value
                    if change["kind"] == "mask"
                    else np.full_like(original, value)
                )
                low, high = value_range(nodes[source])
                if np.any((replacement < low) | (replacement > high)):
                    raise ValueError(
                        "development replay replacement exceeds source format"
                    )
                changed, _ = model(*pair, replace={source: replacement})
                panel["rows"].extend(
                    {**row, "changed": int(changed[y, x])} for y, x, row in points
                )
    return development_panel.seal(
        {"version": 1, "graph_digest": graph_id, "panels": panels}
    )


class Matf:
    name = TASK
    objective = {
        "description": "Minimize complete MATF architecture cost under the frozen 10-bit temporal denoising quality limits.",
        "graph": {
            "levels": [0, 1, 2, 3],
            "input_frames": ["current", "reference"],
            "node_types": ["map", "sum", "scalar"],
            "storage": ["frame", "line", "inline"],
            "node_body": "checked int candidate(const int *p, int t) body; p ports are ordered",
            "limits": GRAPH_LIMITS,
            "rules": GRAPH_RULES,
        },
        "cost_model": {
            "unit": "matf_arch_llvm_schedule_proxy_v1",
            "width": 1920,
            "height": 1080,
            "rules": RESOURCE_RULES,
        },
        "quality_limits": LIMITS,
        "external_probe_limits": PROBE_LIMITS,
        "quality_rules": QUALITY_RULES,
        "development": {
            "scenes": SCENES,
            "sequences_per_scene": COUNTS["dev"],
            "seed": SEEDS["dev"],
        },
    }

    failure_guidance = staticmethod(failure_guidance)

    def __init__(self, *, research=False, development_interventions=False):
        if development_interventions and not research:
            raise ValueError("development interventions require research mode")
        self.research = research
        self.development_interventions = development_interventions
        if research:
            self.objective = {
                **self.objective,
                "information_columns": list(_TRACE_COLUMNS),
            }

    def identity(self):
        files = (
            *arch.PROTECTED,
            "benchmark/matf_arch/resource.py",
            "ispopt/explore/decode.py",
            "ispopt/explore/engine.py",
            "ispopt/explore/matf.py",
        )
        if self.development_interventions:
            files += ("ispopt/workflow/development_panel.py",)
        return {
            "sources": {
                name: sha256((arch.ROOT / name).read_bytes()).hexdigest()
                for name in files
            },
            "compiler": compiler(),
            "numpy": np.__version__,
            "python": sys.version,
        }

    def normalize(self, graph):
        graph = validate(graph)
        for node in graph["nodes"]:
            node["body"] = node["body"].strip()
        return graph

    def development(self):
        if not hasattr(self, "_development"):
            frames = samples("dev")
            expected, probes = old_results(frames)
            self._development = frames, expected, probes
        return self._development

    def baseline(self):
        graph = self.normalize(arch.load())
        evaluation = self.evaluate(graph)
        if not evaluation["passes"] or not evaluation["exact"]:
            raise ValueError(
                "new-run baseline does not reproduce the development reference"
            )
        if self.research:
            frames, expected, _ = self._development
            trace_frames, trace_expected = frames, expected
            if self.development_interventions:
                trace_frames, trace_expected = zip(
                    *(
                        (frame, cached)
                        for frame, cached in zip(frames, expected, strict=True)
                        if _replay_split(frame) != "challenge"
                    )
                )
            evaluation["diagnostics"]["information_trace"] = _information_trace(
                trace_frames, trace_expected
            )
        if self.development_interventions:
            frames, expected, _ = self._development
            evaluation["diagnostics"][development_panel.DIAGNOSTIC] = (
                _development_replay(graph, frames, expected)
            )
        return graph, evaluation

    def evaluate(self, graph):
        frames, expected, probes = self.development()
        result = arch.assess(json.dumps(graph), frames, expected, probes, True)
        return summary(result)

    def audit(self, graph, seed):
        frames = samples("holdout", seed)
        expected, probes = old_results(frames)
        if graph is None:
            with Executable(self.normalize(arch.load())) as baseline:
                images = arch.predict(baseline, frames)
                rejected, details = fixed_probes(baseline, probes)
            stats, rejected_iq = compare(frames, images, expected)
            return summary(
                {
                    "passes": not rejected + rejected_iq,
                    "cost": arch.resource(arch.load()),
                    "error": arch.public_errors(stats),
                    "scene_metrics": stats,
                    "quality_failures": rejected + rejected_iq,
                    "fixed_probes": details,
                }
            ), len(frames)
        result = arch.assess(json.dumps(graph), frames, expected, probes, True)
        return summary(result), len(frames)
