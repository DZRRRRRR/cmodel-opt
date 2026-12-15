"""Verify offline display values and the release boundary."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from ispopt.studio.__main__ import html_document
from ispopt.studio.data import Names, _audit, _diff, _graph, available_archives, dataset
from ispopt.studio.evolution import validate_evolution
from ispopt.studio.review import case_review


def _put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


class StudioDataTests(unittest.TestCase):
    def test_archives_keep_real_locks_metrics_and_pixels(self):
        available = available_archives()
        if not {"A", "B"} <= set(available):
            self.skipTest("audited A/B archives are local working artifacts")
        samples = dataset(available, previews=True)
        self.assertEqual(samples["defaultGroup"], "system2")
        expected = {"A": 20759, "B": 29439, "C": 24370}
        for case in samples["cases"]:
            self.assertEqual(case["baseline"]["cost"], 63847)
            self.assertEqual(case["quality"]["auditPairs"], 80)
            self.assertEqual(case["quality"]["sampleUnit"], "对帧")
            review = case["review"]
            self.assertEqual(
                review["tool"]["version"], "matf_arch_llvm_schedule_proxy_v1"
            )
            self.assertEqual({scale["level"] for scale in review["scales"]}, {0, 1, 2})
            self.assertEqual(review["scope"]["hardware"]["status"], "unrecorded")
            self.assertEqual(case["quality"]["developmentPairs"], 48)
            self.assertEqual(len(case["groups"]), 4)
            for archived in case["groups"]:
                evolution = archived["evolution"]
                proposals = [
                    node for node in evolution["nodes"] if node["kind"] == "attempt"
                ]
                self.assertEqual(len(proposals), 6)
                parent_edges = [
                    (edge["source"], edge["target"])
                    for edge in evolution["edges"]
                    if edge["kind"] == "parent"
                ]
                self.assertEqual(
                    parent_edges,
                    [(row["parent"], row["id"]) for row in archived["attempts"]],
                )
                for row in archived["attempts"]:
                    self.assertEqual(
                        len(row.get("images", [])),
                        4 if row["id"] == archived["locked"] else 0,
                    )
                    review = row["review"]
                    self.assertEqual(review["parentId"], row["parent"])
                    self.assertEqual(
                        review["validation"]["holdout"] is not None,
                        row["id"] == archived["locked"],
                    )
                    self.assertEqual(review["area"]["hardwareStatus"], "unrecorded")
                    if row["cost"] is not None:
                        self.assertEqual(
                            review["impact"]["original"]["cost"]["delta"],
                            row["cost"] - case["baseline"]["cost"],
                        )
                validate_evolution(evolution)
            group = next(row for row in case["groups"] if row["id"] == "system2")
            self.assertEqual(group["retainedCost"], expected[case["id"]])
            lock = next(
                row for row in group["attempts"] if row["id"] == group["locked"]
            )
            self.assertEqual(lock["cost"], group["retainedCost"])
            self.assertEqual(len(lock["images"]), 4)
            for frame in lock["images"]:
                self.assertEqual(frame["bitDepth"], 10)
                self.assertEqual(frame["crop"], "center")
                self.assertEqual(frame["source"], "synthetic-holdout")
                self.assertEqual((frame["width"], frame["height"]), (24, 24))
                self.assertGreater(frame["fullWidth"], frame["width"])
                self.assertGreater(frame["fullHeight"], frame["height"])
                self.assertEqual(frame["originX"], (frame["fullWidth"] - 24) // 2)
                self.assertEqual(frame["originY"], (frame["fullHeight"] - 24) // 2)
                self.assertEqual(
                    len(frame["current"]), frame["width"] * frame["height"]
                )
                self.assertEqual(
                    frame["difference"],
                    [
                        abs(left - right)
                        for left, right in zip(frame["candidate"], frame["original"])
                    ],
                )
        self.assertNotIn("images", json.dumps(dataset(["A"])))
        self.assertNotIn("decimal_seed", json.dumps(samples))
        self.assertNotIn("return ", json.dumps(samples))
        a_system2 = next(
            group
            for case in samples["cases"]
            if case["id"] == "A"
            for group in case["groups"]
            if group["id"] == "system2"
        )
        titles = {
            node["id"]: (node["shortTitle"], node.get("shortQualifier"))
            for node in a_system2["evolution"]["nodes"]
            if node["kind"] == "attempt"
        }
        self.assertEqual(len(set(titles.values())), 6)
        self.assertIn("32 位", titles["c003"][1])
        self.assertIn("23 位", titles["c004"][1])
        if "C" in available:
            case_c = next(case for case in samples["cases"] if case["id"] == "C")
            system1 = next(
                group for group in case_c["groups"] if group["id"] == "system1"
            )
            self.assertIn(
                ("c004", "c006", "parent"), self.edge_keys(system1["evolution"])
            )
            self.assertIn(
                ("c001", "c006", "feedback"), self.edge_keys(system1["evolution"])
            )

    @staticmethod
    def edge_keys(evolution):
        return {
            (edge["source"], edge["target"], edge["kind"])
            for edge in evolution["edges"]
        }

    def test_graph_tracks_port_order_duplicates_insertion_and_removal(self):
        def node(name, *source, body="private"):
            return {
                "id": name,
                "kind": "map",
                "body": body,
                "inputs": [{"source": value, "dx": 0, "dy": 0} for value in source],
            }

        names = Names(public=True)
        baseline = _graph(
            {
                "nodes": [
                    node("repeat", "current"),
                    node("repeat", "repeat"),
                    node("out", "repeat"),
                ],
                "output": "out",
            },
            {},
            names,
        )
        candidate = _graph(
            {
                "nodes": [
                    node("repeat", "reference", body="patched"),
                    node("renamed", "repeat"),
                    node("out", "renamed"),
                ],
                "output": "out",
            },
            {},
            names,
        )
        self.assertEqual(baseline[0]["nodes"][2]["inputs"][0]["source"], "repeat#2")
        diff = _diff(baseline, candidate, annotate=True)
        self.assertEqual(diff["added"], ["renamed"])
        self.assertEqual(diff["removed"], ["repeat#2"])
        self.assertEqual(diff["modified"], ["repeat", "out"])
        self.assertEqual(candidate[0]["nodes"][0]["diff"][-1]["after"], "表达式已修改")
        self.assertNotIn("patched", json.dumps(candidate[0]))

    def test_graph_projects_declared_anonymous_inputs_and_string_ports(self):
        objective = {"graph": {"input_frames": ["private_camera", "private_optional"]}}
        names = Names(public=False)
        original, _ = _graph(
            {
                "nodes": [
                    {"id": "a", "inputs": ["private_camera"]},
                    {"id": "b", "inputs": [{"source": "a", "dx": -1}]},
                ],
                "output": "b",
            },
            {},
            names,
            objective=objective,
        )
        candidate, _ = _graph(
            {
                "nodes": [
                    {"id": "a", "inputs": [{"source": "private_camera"}]},
                    {"id": "b", "inputs": ["a", "private_optional"]},
                ],
                "output": "b",
            },
            {},
            names,
            objective=objective,
        )
        self.assertEqual(original["externalInputs"], ["input/1", "input/2"])
        self.assertEqual(candidate["externalInputs"], original["externalInputs"])
        self.assertEqual(original["nodes"][0]["inputs"], [{"source": "input/1"}])
        self.assertEqual(original["nodes"][1]["inputs"], [{"source": "n1", "dx": -1}])
        self.assertEqual(
            candidate["nodes"][1]["inputs"], [{"source": "n1"}, {"source": "input/2"}]
        )
        public = case_review(
            {"graph": original},
            {"developmentPairs": None, "auditPairs": None, "sampleUnit": "个样本"},
        )
        self.assertEqual(
            [port["id"] for port in public["inputs"]], original["externalInputs"]
        )
        self.assertNotIn("private_camera", json.dumps([original, candidate, public]))

    def test_private_workflow_hides_partial_audit_raw_names_and_algorithm(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            run = root / "private-dir"
            state_path = run / "groups/single-01/state.json"
            bad = "PRIVATE_SECRET_THAT_MUST_NOT_BE_SHARED"
            graph = {
                "nodes": [
                    {
                        "id": bad,
                        "kind": "map",
                        "body": bad,
                        "inputs": [{"source": "current"}],
                    }
                ],
                "output": bad,
            }
            evaluation = {
                "cost": 100,
                "passes": True,
                "exact": True,
                "error": {"mae": 0, "p99": 0, "max": 0},
                "diagnostics": {
                    "scene_metrics": {bad: {"vs_original_mae": 0}},
                    "quality_margins": [{"measure": bad, "limit": 1, "observed": 0}],
                    "candidate_images": [bad],
                    "credentials": bad,
                },
            }
            lock = {"id": "c001", "cost": 99}
            record = {
                "baseline": {"graph": graph, "evaluation": evaluation},
                "attempts": [
                    {
                        "id": "c001",
                        "parent": "original",
                        "round": 1,
                        "graph": graph,
                        "category": "exact",
                        "evaluation": {**evaluation, "cost": 99},
                    },
                    {
                        "id": "c002",
                        "round": 1,
                        "category": "invalid",
                        "proposal": bad,
                        "reason": bad,
                    },
                ],
                "rounds": [
                    {"round": 1, "attempts": ["c001", "c002"], "provider_errors": [bad]}
                ],
                "locked": lock,
                "audit": {"locked": lock},
                "holdout_commitment": bad,
            }
            metadata = {
                "phase": "auditing",
                "project_dir": str(run),
                "groups": [{"id": "single-01", "arm": "single", "repeat": 1}],
                "config": {
                    "intent": "exploration",
                    "budget": {"rounds": 1, "batch": 2},
                    "injected": bad,
                },
            }
            _put(state_path, record)
            _put(run / "experiment.json", metadata)
            _put(
                state_path.with_name("audit.json"),
                {
                    "status": "complete",
                    "locked": lock,
                    "retained": "c001",
                    "retained_cost": 99,
                    "frame_pairs": 8,
                    "decimal_seed": bad,
                    "evaluation": {**evaluation, "cost": 99},
                },
            )
            payload = dataset(runs=[run], previews=True)
            group = payload["cases"][0]["groups"][0]
            self.assertIsNone(group["audit"])
            self.assertIsNone(group["attempts"][1]["graph"])
            self.assertIsNone(group["attempts"][1]["cost"])
            self.assertEqual(group["attempts"][0]["graph"]["output"], "n1")
            self.assertNotIn(bad, json.dumps(payload))
            self.assertNotIn(str(run), json.dumps(payload))
            _put(run / "experiment.json", {**metadata, "phase": "audited"})
            view = dataset(runs=[run, run])
            self.assertEqual(
                [row["id"] for row in view["cases"]], ["workflow-1", "workflow-2"]
            )
            self.assertEqual(view["cases"][0]["groups"][0]["audit"]["pairs"], 8)
            self.assertNotIn(bad, json.dumps(view))
            self.assertNotIn("images", json.dumps(view))

    def test_original_lock_audit_distinguishes_failures_from_retention(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            baseline = {"evaluation": {"cost": 100}}
            lock = {"id": "original", "cost": 100, "require_exact": False}
            evaluation = {
                "cost": 100,
                "passes": True,
                "exact": True,
                "error": {"mae": 0, "p99": 0, "max": 0},
            }
            _put(
                run / "experiment.json",
                {"phase": "audited", "groups": [{"id": "single-01"}]},
            )
            cases = (
                ("complete", "ok", evaluation, False, "passed"),
                (
                    "complete",
                    "locked and audit costs differ",
                    evaluation,
                    False,
                    "failed",
                ),
                ("complete", None, {**evaluation, "cost": 99}, False, "failed"),
                ("complete", None, {**evaluation, "passes": False}, False, "failed"),
                ("complete", None, {**evaluation, "exact": False}, True, "failed"),
                ("complete", None, {**evaluation, "exact": False}, False, "passed"),
                ("complete", None, {"passes": True}, False, "unverified"),
                ("failed", "private error", None, False, "execution_error"),
                ("interrupted", None, None, False, "execution_error"),
                ("running", None, None, False, None),
            )
            for phase, reason, measured, exact, outcome in cases:
                with self.subTest(
                    phase=phase, reason=reason, measured=measured, exact=exact
                ):
                    frozen = {**lock, "require_exact": exact}
                    record = {
                        "status": phase,
                        "reason": reason,
                        "retained": "original",
                        "retained_cost": 100,
                        "frame_pairs": 16,
                        "locked": frozen,
                        "evaluation": measured,
                    }
                    _put(
                        run / "groups/single-01/state.json",
                        {"baseline": baseline, "locked": frozen, "audit": record},
                    )
                    group = dataset(runs=[run], previews=True)["cases"][0]["groups"][0]
                    audit = group["audit"]
                    if outcome is None:
                        self.assertIsNone(audit)
                    else:
                        self.assertEqual(audit["outcome"], outcome)
                        self.assertFalse(audit["fallback"])
                        self.assertEqual(audit["retained"], "original")
                        self.assertEqual(audit["status"] == "通过", outcome == "passed")
                    self.assertNotIn("private error", json.dumps(group))
                    self.assertNotIn("images", json.dumps(group))

        archive = _audit(
            evaluation,
            {"status": "original"},
            lock,
            Names(public=True),
            "original",
            100,
            80,
            archive=True,
        )
        self.assertEqual(archive["outcome"], "skipped")
        self.assertFalse(archive["fallback"])
        rolled_back = _audit(
            {**evaluation, "cost": 99},
            {"status": "scored"},
            {**lock, "id": "c001", "cost": 70},
            Names(public=True),
            "original",
            100,
            80,
            archive=True,
        )
        self.assertEqual(rolled_back["outcome"], "failed")
        self.assertTrue(rolled_back["fallback"])

    def test_generic_workflow_keeps_forks_failed_slots_and_recorded_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            metadata = {"phase": "audited", "groups": [{"id": "single-01"}]}
            state_path = run / "groups/single-01/state.json"
            graph = {"mode": "tile-blend", "parameters": {"window": 5}}
            baseline = {"graph": graph, "evaluation": {"cost": 100}}
            lock = {"id": "c004", "cost": 70}
            ledger = {
                "baseline": baseline,
                "locked": lock,
                "attempts": [
                    {
                        "id": "c001",
                        "round": 1,
                        "slot": 1,
                        "parent": "original",
                        "graph": graph,
                        "evaluation": {"cost": 90},
                    },
                    {
                        "id": "c002",
                        "round": 1,
                        "slot": 2,
                        "parent": "original",
                        "graph": graph,
                        "evaluation": {"cost": 80},
                    },
                    {
                        "id": "c003",
                        "round": 2,
                        "slot": 1,
                        "parent": "c999",
                        "category": "invalid",
                        "reason": "missing candidate",
                    },
                    {
                        "id": "c004",
                        "round": 2,
                        "slot": 2,
                        "parent": "c001",
                        "graph": graph,
                        "evaluation": {"cost": 70},
                    },
                    {
                        "id": "c005",
                        "round": 2,
                        "slot": 3,
                        "parent": "c004",
                        "category": "invalid",
                    },
                    {
                        "id": "c006",
                        "round": 2,
                        "slot": 4,
                        "parent": "c001",
                        "category": "error",
                    },
                    {
                        "id": "c007",
                        "round": 3,
                        "slot": 1,
                        "parent": "c003",
                        "category": "invalid",
                    },
                ],
                "rounds": [
                    {
                        "round": 2,
                        "plan": {
                            "slots": [{"id": 2, "lane": "explore", "parent": "c002"}]
                        },
                    }
                ],
                "audit": {
                    "status": "complete",
                    "locked": lock,
                    "retained": "original",
                    "retained_cost": 100,
                    "reason": "holdout quality failed",
                    "evaluation": {"cost": 70, "passes": False, "error": {"max": 5}},
                },
            }
            _put(run / "experiment.json", metadata)
            _put(state_path, ledger)
            group = dataset(runs=[run])["cases"][0]["groups"][0]
            evolution = group["evolution"]
            nodes = {node["id"]: node for node in evolution["nodes"]}
            edges = self.edge_keys(evolution)
            self.assertEqual(
                {
                    (source, target)
                    for source, target, kind in edges
                    if kind == "parent"
                },
                {
                    ("original", "c001"),
                    ("original", "c002"),
                    ("c001", "c004"),
                    ("c001", "c006"),
                },
            )
            self.assertIn(("c002", "c004", "feedback"), edges)
            self.assertEqual(
                nodes["c004"]["costDelta"], {"parent": -20, "original": -30}
            )
            self.assertIsNone(nodes["c004"]["changes"])
            self.assertIsNone(nodes["c003"]["cost"])
            self.assertIsNone(nodes["c005"]["costDelta"]["parent"])
            self.assertEqual(nodes["audit"]["summary"], "独立留出未达到画质门槛")
            self.assertEqual(nodes["retained"]["attemptId"], "original")
            self.assertEqual(nodes["retained"]["cost"], 100)
            self.assertNotIn("tile-blend", json.dumps(group))
            fallback = next(
                row["review"] for row in group["attempts"] if row["id"] == "c004"
            )
            self.assertEqual(fallback["decision"]["status"], "fallback")
            self.assertIsNone(fallback["structure"]["parent"])
            self.assertEqual(fallback["impact"]["parent"]["cost"]["delta"], -20)
            self.assertIsNone(fallback["validation"]["formal"])
            validate_evolution(evolution, group=group)

            unrelated = deepcopy(evolution)
            unrelated["edges"] = [
                edge
                for edge in unrelated["edges"]
                if (edge["source"], edge["target"]) != ("c001", "c004")
            ]
            validate_evolution(unrelated)
            with self.assertRaisesRegex(ValueError, "lineage differs"):
                validate_evolution(unrelated, group=group)

            rejected = deepcopy(evolution)
            next(node for node in rejected["nodes"] if node["id"] == "retained")[
                "attemptId"
            ] = "c004"
            validate_evolution(rejected)
            with self.assertRaisesRegex(ValueError, "decision differs"):
                validate_evolution(rejected, group=group)

            for bad_edge, error in (
                (
                    {"source": "missing", "target": "c004", "kind": "parent"},
                    "invalid proposal graph edge",
                ),
                (
                    {"source": "c004", "target": "c005", "kind": "parent"},
                    "earlier round",
                ),
                (
                    {"source": "audit", "target": "c004", "kind": "decision"},
                    "decision transition",
                ),
                (
                    {"source": "original", "target": "c003", "kind": "feedback"},
                    "recorded evidence",
                ),
                (
                    {
                        "source": "c004",
                        "target": "original",
                        "kind": "feedback",
                        "evidence": "test",
                    },
                    "cycle",
                ),
            ):
                with self.subTest(edge=bad_edge):
                    malformed = deepcopy(evolution)
                    malformed["edges"].append({"label": "测试", **bad_edge})
                    with self.assertRaisesRegex(ValueError, error):
                        validate_evolution(malformed)

            _put(run / "experiment.json", {**metadata, "phase": "search"})
            _put(state_path, {"baseline": baseline})
            empty = dataset(runs=[run])["cases"][0]["groups"][0]["evolution"]
            self.assertEqual([node["id"] for node in empty["nodes"]], ["original"])
            self.assertEqual(empty["edges"], [])

    def test_html_script_escape_and_literal_template_markers(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            (base / "index.html").write_text(
                '<style>/*__STUDIO_CSS__*/</style><script type="application/json">'
                "__STUDIO_DATA__</script><script>/*__STUDIO_JS__*/</script>",
                encoding="utf-8",
            )
            (base / "styles.css").write_text("body{}", encoding="utf-8")
            (base / "app.js").write_text("void 0;", encoding="utf-8")
            value = "</sCrIpT><script>bad()</script>\u2028/*__STUDIO_JS__*/"
            html = html_document({"value": value}, base)
            self.assertNotIn("<script>bad()", html)
            embedded = html.split('<script type="application/json">', 1)[1].split(
                "</script>", 1
            )[0]
            self.assertEqual(json.loads(embedded), {"value": value})
            self.assertIn("<script>void 0;</script>", html)

    def test_manifest_order_and_archive_full_frame_opt_in(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            (base / "index.html").write_text(
                '<style>/*__STUDIO_CSS__*/</style><script type="application/json">'
                "__STUDIO_DATA__</script><script>/*__STUDIO_JS__*/</script>",
                encoding="utf-8",
            )
            _put(
                base / "assets.json",
                {"styles": ["a.css", "b.css"], "scripts": ["first.js", "last.js"]},
            )
            for name in ("a.css", "b.css", "first.js", "last.js"):
                (base / name).write_text(f"/* asset: {name} */", encoding="utf-8")
            output = html_document({}, base)
            self.assertLess(output.index("asset: a.css"), output.index("asset: b.css"))
            self.assertLess(
                output.index("asset: first.js"), output.index("asset: last.js")
            )
            _put(
                base / "assets.json", {"styles": ["../a.css"], "scripts": ["first.js"]}
            )
            with self.assertRaisesRegex(ValueError, "invalid Studio asset filename"):
                html_document({}, base)
        if "A" in available_archives():
            local = dataset(["A"], full_frame=("A", "system2", "translation"))
            frames = [
                image
                for group in local["cases"][0]["groups"]
                for row in group["attempts"]
                for image in row.get("images", ())
            ]
            self.assertEqual(len(frames), 1)
            frame = frames[0]
            self.assertEqual(
                (frame["originX"], frame["originY"], frame["crop"]), (0, 0, "full")
            )
            self.assertEqual(
                (frame["width"], frame["height"]),
                (frame["fullWidth"], frame["fullHeight"]),
            )


if __name__ == "__main__":
    unittest.main()
