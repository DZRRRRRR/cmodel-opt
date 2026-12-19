"""Opt-in native qualification check using disposable, synthetic data only.

Only OpenAICompatibleProvider._post is replaced. The fixed JSON responses
exercise gateway framing, sandbox workers, authenticated history, the paired
campaign, delivery verification, promotion, and activation. No sockets,
external models, private assets, real ISP data, or measured hardware are used.
Run from the repo root with python3 -m scripts.verify_qualification_cycle
and exactly one of --check-one or --full. All bundles are deleted on exit.
"""

import argparse
from copy import deepcopy
from hashlib import sha256
from html import escape
import inspect
from itertools import product
import json
import os
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest.mock import patch

from examples.workflow import lead_demo_adapter
from examples.workflow.lead_demo_adapter import V4_VARIANTS, v4_graph
from ispopt.explore.provider import OpenAICompatibleProvider
from ispopt.studio.__main__ import _write, html_document
from ispopt.workflow import autonomous, cycle, verification
from ispopt.workflow.project import ASSETS, Project, digest
from scripts import research_v4_demo

GATEWAY = "openai-compatible"
ROLE_MODELS = {
    role: f"synthetic-fixture-{role}-1" for role in ("engineering", "lead", "reviewer")
}
SCENES = [
    "flat",
    "texture",
    "edge",
    "low_light",
    "noise",
    "motion",
    "scene_cut",
    "boundary",
    "extreme",
]
REGRESSION = "3" * 64
CASES = (
    (1280, 720, "primary"),
    (1920, 1088, "primary"),
    (1919, 1081, "unaligned"),
)
DIVISORS = {"denoise": 4, "sharpen": 3, "other": 5}

POINT_TEST = "Test the two-stage point rewrite."
GAIN_TEST = "Test the gain rewrite."
STUDIO_TITLE = "合成深度研究 · 软件验证"
STUDIO_NOTICE = (
    "本页展示首个合成候选交付。研究与工程使用固定响应，画质在合成点集上核对，"
    "成本由夹具预设。页面中的样本、工况及资格结果仅用于软件验证；没有测试真实 ISP 家族、模型或芯片面积。"
)


def fixture_graph(divisor, variant=None):
    graph = v4_graph(variant)
    if divisor != 4:
        phase = next(node for node in graph["nodes"] if node["id"] == "phase")
        declaration, _ = phase["body"].rsplit("/", 1)
        phase["body"] = f"{declaration}/{divisor};"
    return graph


class QualificationFixtureAdapter:
    """This class is copied into a self-contained, staged synthetic worker plugin."""

    name = "synthetic-qualification-no-real-isp"

    def __init__(self, root):
        self.holdout = root / "holdout.txt"
        self.original = json.loads((root / "original.txt").read_text())
        profile = json.loads((root / "area_tool.txt").read_text())
        self.divisor = DIVISORS[profile["moduleId"]]
        if self.original != fixture_graph(self.divisor):
            raise ValueError("synthetic family does not match its frozen original")
        self.objective = {
            "qualification": profile,
            "graph": {
                "input_frames": ["x", "y"],
                "input_ranges": {"x": [0, 15], "y": [0, 15]},
                "contracts": {
                    "boundary": "point",
                    "state": False,
                    "rounding": "truncate",
                    "saturation": "in range",
                },
            },
            "cost_model": {
                "unit": "weighted_llvm_ir_proxy",
                "width": profile["width"],
                "height": profile["height"],
            },
            "quality_limits": {"mae": 0, "p99": 0, "max": 0},
            "audit_sample_unit": "samples",
            "assurance": {
                "version": 1,
                "developmentSamples": 128,
                "holdoutSamples": 12,
                "sampleUnit": "samples",
                "requireDesign": True,
                "regressions": [{"caseHash": REGRESSION, "metric": "max", "limit": 0}],
                "maxRelativeCostUncertainty": 0.2,
            },
        }

    def identity(self):
        return {"fixture": self.name}

    def normalize(self, graph):
        return graph

    def baseline(self):
        return self.original, self.evaluate(self.original)

    def _reading(self, graph, points):
        variant, cost = "original", 100
        if graph != self.original:
            variant = next(
                (
                    key
                    for key in V4_VARIANTS
                    if graph == fixture_graph(self.divisor, key)
                ),
                None,
            )
            if variant is None:
                raise ValueError("outside the fixed synthetic DAG inventory")
            cost = V4_VARIANTS[variant][2]
        errors = []
        for x, y in points:
            gain = {"control-2": x + x + x, "mismatch": (x << 1) + x}.get(
                variant, 3 * x
            )
            bias = 2 - 1 if variant in ("match", "paired-control") else 1
            phase = (gain + bias) // self.divisor
            actual = phase + y // 2 if variant == "match" else (2 * phase + y) // 2
            expected = (3 * x + 1) // self.divisor + y // 2
            errors.append(abs(actual - expected))
        largest = max(errors)
        return {
            "passes": largest == 0,
            "exact": largest == 0,
            "cost": cost,
            "error": {"mae": sum(errors) / len(errors), "p99": largest, "max": largest},
            "diagnostics": {
                "development_sample_count": 128,
                "regressions": {REGRESSION: largest},
                "cost_uncertainty": {"method": "sensitivity", "relative": 0.05},
                "resource_components": {
                    "logic": cost - 25,
                    "memory": 15,
                    "traffic": 10,
                },
            },
        }

    def evaluate(self, graph):
        return self._reading(graph, list(product(range(8), range(16))))

    def audit(self, graph, seed):
        if not self.holdout.read_text().startswith("synthetic holdout "):
            raise ValueError("synthetic holdout missing")
        points = sorted(Random(seed).sample(list(product(range(8, 16), range(16))), 12))
        reading = self._reading(graph or self.original, points)
        reading["diagnostics"]["sample_set_hash"] = sha256(
            json.dumps(points).encode()
        ).hexdigest()
        return reading, len(points)


def plugin_source():
    return (
        inspect.getsource(lead_demo_adapter)
        + "\nfrom hashlib import sha256\nfrom itertools import product\nfrom random import Random\nimport json\n"
        + f"REGRESSION = {REGRESSION!r}\n\n"
        + f"DIVISORS = {DIVISORS!r}\n\n"
        + inspect.getsource(fixture_graph)
        + "\n\n"
        + inspect.getsource(QualificationFixtureAdapter)
        + "\n\ndef create(config, root):\n    return QualificationFixtureAdapter(root)\n"
    )


def write_json(path, value):
    path.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf-8")


def project(root, module, depth, size, *, repeats, development=False):
    width, height, category = size
    root.mkdir()
    (root / "adapter.py").write_text(plugin_source(), encoding="utf-8")
    assets = {role: f"{role}.txt" for role in ASSETS}
    for role, path in assets.items():
        (root / path).write_text(
            f"synthetic {role} {module} {depth} {width}\n", encoding="utf-8"
        )
    write_json(root / assets["original"], fixture_graph(DIVISORS[module]))
    write_json(
        root / assets["area_tool"],
        {
            "version": 1,
            "moduleId": module,
            "originalFamilyHash": sha256(
                f"synthetic-only/{module}".encode()
            ).hexdigest(),
            # Eligibility enum required by the software gate. Everything in this fixture is synthetic.
            "tier": "real-isp",
            "bitDepth": depth,
            "width": width,
            "height": height,
            "resolutionClass": category,
            "alignment": 16,
            "dataSplit": "development-module" if development else "unseen-module",
            "independentHoldout": True,
            "scenes": SCENES,
            "holdoutSplits": ["scene", "device", "version", "time"],
        },
    )
    config = {
        "version": 1,
        "mode": "comparison",
        "intent": "exploration",
        "adapter": "trusted:adapter.py:create",
        "assets": assets,
        "strategy": "research",
        "budget": {"rounds": 1, "batch": 2, "repeats": 1},
        "selection": "exact-preferred",
        "leadResearch": {
            "version": 2,
            "brief": "Synthetic integer rounding. Compare the available fixed graph variants.",
            "lead": GATEWAY,
            "reviewer": GATEWAY,
            "maxActionsPerRound": 7,
        },
    }
    if not development:
        config["leadResearch"]["depth"] = "deep"
    files = []
    for slot in range(repeats):
        manifest = root / f"incumbent-{slot + 1}.json"
        write_json(manifest, config)
        files.append(manifest)
    return files


def program(parent, target, expression):
    return {
        "action": "program",
        "parents": [parent] if parent else [],
        "purpose": "Measure the proposed formula against the untouched source.",
        "target": target,
        "code": f"result = {expression}",
        "tolerance": 0,
    }


def deep_response(lab):
    catalog = lab.get("library", {}).get("entries", [])
    use_prior = bool(catalog)
    target = (
        research_v4_demo.TARGET
        if use_prior
        else {
            "kind": "node",
            "node": "gain",
            "bindings": {"x": "p[0]"},
            "variables": {"x": [0, 15]},
        }
    )
    node = target["node"]
    if use_prior:
        formulas = ("x + y // 2", "x + (y + 1) // 2")
        mechanisms = ("truncate the odd low bit", "round the odd low bit upward")
        observation = "The point body divides the sum of an even term and y by two."
    else:
        formulas = ("(x << 1) + x", "x << 1")
        mechanisms = (
            "shift and retain the original sample",
            "shift and discard the original sample",
        )
        observation = "The gain body multiplies its input by three."
    support_plan = program("r1a1", target, formulas[0])
    rival_plan = program("r1a2", target, formulas[1])
    if use_prior:
        (entry,) = catalog
        if (
            entry["code"] != "result = " + formulas[0]
            or node not in entry["candidateNodes"]
        ):
            raise RuntimeError(
                "synthetic catalog did not expose the authenticated compatible program"
            )
        support_plan = {
            "action": "transfer",
            "parents": ["r1a1"],
            "entry": entry["id"],
            "purpose": "Re-evaluate the verified source program on the unseen fixture node.",
            "target": target,
        }
    step = lab["nextId"]
    if step in ("r1a1", "r1a2"):
        choice = int(step[-1]) - 1
        experiment = (support_plan, rival_plan)[choice]
        return {
            "action": "hypothesis",
            "parents": [],
            "nodes": [node],
            "focus": node,
            "principle": mechanisms[choice],
            "observation": observation,
            "mechanism": mechanisms[choice],
            "model": formulas[choice],
            "assumption": "The declared inputs are bounded nonnegative integers.",
            "prediction": f"The source output equals {formulas[choice]}.",
            "falsifier": "Any nonzero discrepancy on the common source panel rejects it.",
            "experiment": {
                k: v for k, v in experiment.items() if k not in ("parents", "purpose")
            },
        }
    if step == "r1a3":
        return support_plan
    if step == "r1a4":
        return rival_plan
    if step == "r1a5":
        return {
            "action": "review",
            "parents": ["r1a3"],
            "question": "Check the supported model against the competing residual.",
        }
    if step != "r1a7":
        raise RuntimeError(f"unexpected synthetic deep lead step {step}")
    readings = {row["id"]: row for row in lab["history"]}
    support, rival = readings["r1a3"], readings["r1a4"]
    if (
        support["proposal"]["action"] != ("transfer" if use_prior else "program")
        or support["evidence"]["status"] != "supported"
        or rival["evidence"]["status"] != "counterexample"
    ):
        raise RuntimeError(
            "synthetic deep comparison did not reproduce the competing predictions"
        )
    (selection,) = lab["depth"]["eligibleSelections"]
    handoff = research_v4_demo._handoff("r1a3", -20 if use_prior else -10)
    handoff["parents"] = [selection["winner"], selection["support"]]
    handoff["selection"] = {
        **selection,
        "reason": "The supported formula has the smaller paired worst residual.",
    }
    handoff["next_test"] = POINT_TEST if use_prior else GAIN_TEST
    handoff["contract"]["expect"] = [{"node": node, "change": "body"}]
    return handoff


def response(role, request):
    context = request["context"]
    if role == "engineering":
        research = context.get("leadResearch")
        variants = ("control-1", "control-2")
        if research:
            variants = (
                ("match", "paired-control")
                if research["conclusion"]["next_test"] == POINT_TEST
                else ("mismatch", "control-1")
            )
        baseline = context["baseline"]["graph"]
        divisor = next(d for d in DIVISORS.values() if baseline == fixture_graph(d))
        candidates = []
        for variant in variants:
            candidate = research_v4_demo._candidate(variant)["candidates"][0]
            candidate["graph"] = fixture_graph(divisor, variant)
            candidates.append(candidate)
        return {"candidates": candidates}
    lab = context["lab"]
    if role == "reviewer":
        return {
            "action": "critique",
            "parents": [lab["history"][-1]["id"]],
            "verdict": "endorse",
            "reason": "The supported formula matches the checked source panel.",
            "next_test": "Compare the exact engineering reading.",
        }
    if "depth" in lab:
        return deep_response(lab)
    if lab["nextId"] == "r1a1":
        return program(None, research_v4_demo.TARGET, "x + y // 2")
    if lab["nextId"] == "r1a2":
        return {
            "action": "review",
            "parents": ["r1a1"],
            "question": "Does the check preserve the original truncation?",
        }
    if lab["nextId"] != "r1a4":
        raise RuntimeError(f"unexpected synthetic source lead step {lab['nextId']}")
    handoff = research_v4_demo._handoff("r1a1", -20)
    handoff["next_test"] = POINT_TEST
    return handoff


def render_synthetic_studio(public_projection):
    """Render the public fixture projection as a labeled, standalone example."""
    studio = deepcopy(public_projection)
    (case,) = studio["cases"]
    if not any(group["id"] == "system-01" for group in case["groups"]):
        raise ValueError("synthetic Studio example requires the system-01 group")
    studio.update(title=STUDIO_TITLE, defaultCase=case["id"], defaultGroup="system-01")
    case.update(
        title=STUDIO_TITLE,
        description=STUDIO_NOTICE,
        source="原生沙箱 · 合成数据和固定响应",
    )
    output = html_document(studio)
    anchor = '<main id="workspace">'
    if output.count(anchor) != 1:
        raise ValueError("synthetic Studio notice requires the workspace element")
    notice = (
        '<aside role="note" aria-label="合成软件验证" class="panel" '
        'style="margin-block:1rem;padding:1rem;border-inline-start:0.35rem solid #a5511b">'
        f"<strong>{escape(STUDIO_TITLE)}</strong><p>{escape(STUDIO_NOTICE)}</p></aside>"
    )
    return output.replace(anchor, anchor + "\n" + notice, 1)


def run(root, *, full, studio_output=None):
    env = {
        f"ISPOPT_{scope}OPENAI_{field}": value
        for role, model in ROLE_MODELS.items()
        for scope in ("" if role == "engineering" else role.upper() + "_",)
        for field, value in {
            "URL": "http://127.0.0.1:1/unused",
            "MODEL": model,
            "API_KEY": "synthetic-unused",
        }.items()
    }
    calls = {role: 0 for role in ROLE_MODELS}
    roles = {model: role for role, model in ROLE_MODELS.items()}

    def transport(provider, body):
        envelope = json.loads(body)
        role = roles[envelope["model"]]
        calls[role] += 1
        request = json.loads(envelope["messages"][-1]["content"])
        result = response(role, request)
        return json.dumps(
            {"choices": [{"message": {"content": json.dumps(result)}}]}
        ).encode()

    (previous,) = project(
        root / "development", "other", 8, CASES[0], repeats=1, development=True
    )
    grid = list(product(("denoise", "sharpen"), (8, 10), CASES))
    evaluations = []
    for module, depth, size in grid if full else grid[:1]:
        files = project(
            root / f"{module}-{depth}-{size[0]}", module, depth, size, repeats=2
        )
        evaluations.extend(
            {"fallback": path.relative_to(root).as_posix()} for path in files
        )
    source = root / "source"
    plan = root / "cycle.json"
    workspace = root / "work"
    with (
        patch.dict(os.environ, env, clear=True),
        patch.object(OpenAICompatibleProvider, "_post", transport),
    ):
        receipt = autonomous.execute(
            source, previous, GATEWAY, True, isolation="sandbox", require_pilot=True
        )
        source_check = verification.verify_delivery(
            root / "source-delivery",
            expected_sha256=receipt["sha256sums_sha256"],
            require_pilot=True,
        )
        if not source_check["passed"]:
            raise RuntimeError(
                f"synthetic source verification failed: {source_check['errors']}"
            )
        write_json(
            plan,
            {
                "version": 1,
                "provider": GATEWAY,
                "activation": "active.json",
                "sources": [
                    {"run": source.name, "sha256": receipt["sha256sums_sha256"]}
                ],
                "evaluations": evaluations,
            },
        )
        result = cycle.run(plan, workspace, trust=True)
        if (
            result.get("decision") != ("promote" if full else "blocked")
            or "candidate" not in result
        ):
            raise RuntimeError(f"unexpected synthetic campaign decision: {result}")
        for role in ("candidate", "fallback"):
            report = result[role]
            if report["verified_deliveries"] != len(evaluations):
                raise RuntimeError(
                    f"synthetic receipt count or verification mismatch: {report}"
                )
            for module in report["modules"]:
                if "workpoint_independent_repeats_insufficient" in module["gaps"]:
                    raise RuntimeError(
                        f"synthetic workpoint did not retain independent repeats: {module['gaps']}"
                    )
        if (
            result["candidate"]["statistics"]["mean_pp"]
            <= result["fallback"]["statistics"]["mean_pp"]
        ):
            raise RuntimeError("synthetic candidate did not exceed reference")
        if result["proposed"]["entries"] != 1 or not all(calls.values()):
            raise RuntimeError("synthetic run missed history reuse or a gateway role")
        if full:
            comparison = result["incumbent_comparison"]
            if (
                not comparison
                or not comparison["passed"]
                or comparison["matched_workpoints"] != len(grid)
                or comparison["ci95_pp"][0] <= 0
            ):
                raise RuntimeError(
                    "synthetic incumbent comparison did not establish positive improvement"
                )
            active = Path(result["activation"]["path"])
            if (
                Project.load(active).config["mode"] != "single"
                or digest(active) != result["activation"]["sha256"]
                or autonomous.preview_identity(Project.load(active), GATEWAY)
                != result["selected"]
            ):
                raise RuntimeError(
                    "synthetic activation did not preserve qualified identity"
                )
        before = calls.copy()
        if cycle.run(plan, workspace, trust=True) != result or calls != before:
            raise RuntimeError(
                "synthetic resume changed evidence or sent another request"
            )
        if studio_output is not None:
            matrix = Path(result["matrix"])
            reference = json.loads(matrix.read_bytes())["candidate"]["deliveries"][0]
            files, _ = verification._read_bundle(
                matrix.parent / reference["path"], reference["sha256"]
            )
            _write(
                studio_output, render_synthetic_studio(json.loads(files["studio.json"]))
            )
    return {
        "scope": "SYNTHETIC SOFTWARE VERIFICATION ONLY",
        "mode": "full" if full else "one-workpoint",
        "campaign_decision": result["decision"],
        "verified_deliveries": {
            role: result[role]["verified_deliveries"]
            for role in ("candidate", "fallback")
        },
        "fixture_responses": calls,
        "incumbent_comparison": (
            {
                name: result["incumbent_comparison"][name]
                for name in ("passed", "mean_pp", "ci95_pp", "matched_workpoints")
            }
            if full
            else None
        ),
        "verified_activation": full,
        "additional_calls_on_resume": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check-one",
        action="store_true",
        help="verify two independent deliveries per strategy on one workpoint",
    )
    mode.add_argument(
        "--full",
        action="store_true",
        help="verify the full 48-delivery synthetic grid and activate",
    )
    parser.add_argument(
        "--studio-output",
        type=Path,
        help="write the first verified candidate's public Studio projection as a labeled synthetic HTML page",
    )
    args = parser.parse_args()
    with TemporaryDirectory(prefix="ispopt-synthetic-qualification-") as directory:
        result = run(
            Path(directory).resolve(), full=args.full, studio_output=args.studio_output
        )
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
