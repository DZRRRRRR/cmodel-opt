"""MATF architecture development and isolated holdout adapter."""

from hashlib import sha256
import json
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

    def identity(self):
        files = (
            *arch.PROTECTED,
            "benchmark/matf_arch/resource.py",
            "ispopt/explore/decode.py",
            "ispopt/explore/engine.py",
            "ispopt/explore/matf.py",
        )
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
