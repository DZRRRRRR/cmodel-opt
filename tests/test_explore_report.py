"""Markdown report tests against synthetic exploration records."""

from contextlib import redirect_stdout
import html
import io
import unittest
from unittest.mock import patch

from ispopt.explore import cli
from ispopt.explore.report import markdown


GRAPH_HASH = "abcd" * 16
QUALITY_FAILURE = {
    "measure": "probe.border.output_max_delta",
    "observed": 46,
    "limit": 12,
}


def evaluation(cost, error=(0, 0, 0), failure=None):
    return {
        "cost": cost,
        "passes": not failure,
        "exact": error == (0, 0, 0),
        "error": dict(zip(("mae", "p99", "max"), error, strict=True)),
        "diagnostics": {
            "resource_components": {
                "logic": 500,
                "routing": 300,
                "memory": cost - 900,
                "traffic": 100,
            },
            "quality_failures": [failure] if failure else [],
            "scene_metrics": {"border": {}, "flash": {}, "overall": {}},
        },
    }


def fixture():
    exact = {
        "id": "c001",
        "parent": "original",
        "round": 1,
        "slot": 1,
        "hypothesis": "Reuse fine motion.",
        "category": "exact",
        "evaluation": evaluation(2200),
    }
    bounded = {
        "id": "c002",
        "parent": "original",
        "round": 1,
        "slot": 2,
        "hypothesis": "Round once after combining taps.",
        "category": "bounded",
        "evaluation": evaluation(1800, (0.4, 2, 5)),
    }
    rejected = {
        "id": "c003",
        "parent": "c002",
        "round": 2,
        "slot": 1,
        "category": "quality_failed",
        "evaluation": evaluation(1500, (0.6, 5, 46), QUALITY_FAILURE),
    }
    invalid = {
        "id": "c004",
        "parent": "c001",
        "round": 2,
        "slot": 2,
        "category": "error",
        "reason": "Graph compiler rejected node 'motion' in /tmp/private-source.cc",
        "failure_guidance": {"stage": "compile"},
        "evaluation": {},
    }
    return {
        "task": "matf-arch",
        "phase": "locked",
        "completed_rounds": 2,
        "round_limit": 2,
        "attempted_slots": 4,
        "baseline_cost": 4000,
        "baseline_evaluation": evaluation(4000),
        "attempts": [exact, bounded, rejected, invalid],
        "best": {"exact": exact, "bounded": bounded},
        "objective": {
            "development": {
                "seed": 111111111,
                "scenes": ["border", "flash"],
                "sequences_per_scene": 3,
            },
        },
        "holdout_commitment": "secret-commitment-field",
        "locked": {
            "id": "c001",
            "hash": GRAPH_HASH,
            "cost": 2200,
            "policy": "exact-preferred",
            "require_exact": True,
        },
        "audit": None,
    }


class MarkdownCase(unittest.TestCase):
    def test_renders_development_trajectory_and_unrun_audit_through_cli(self):
        report = fixture()
        output = io.StringIO()
        with (
            patch.object(cli, "read_json", return_value={"task": "matf-arch"}),
            patch.object(cli, "task_adapter"),
            patch.object(cli, "Engine") as engine,
            redirect_stdout(output),
        ):
            engine.return_value.report.return_value = report
            self.assertEqual(cli.main(["report", "unused", "--format", "markdown"]), 0)
            engine.return_value.audit.assert_not_called()
        raw = output.getvalue()
        text = html.unescape(raw)
        for evidence in (
            "Round 1",
            "Round 2",
            "Reuse fine motion.",
            "c003 | c002 | Quality failed",
            "probe.border.output_max_delta observed 46, limit 12",
            "2,200 (-45.00%)",
            "1,300 (-1,800)",
            "Evaluation error",
            "rejected node 'motion'",
            "Sample-exact** c001",
            "Within quality limits** c002",
            GRAPH_HASH,
            "2 synthetic scene classes, 3 sequences per scene, plus fixed probes",
            "Independent acceptance has not run.",
        ):
            self.assertIn(evidence, text)
        for private in (
            "/tmp/private-source.cc",
            "secret-commitment-field",
            "111111111",
        ):
            self.assertNotIn(private, text)

    def test_audit_pass_and_rollback_show_draw_scope_and_locked_metrics(self):
        report = fixture()
        for passed in (True, False):
            with self.subTest(passed=passed):
                report["audit"] = {
                    "status": "complete",
                    "retained": "c001" if passed else "original",
                    "retained_cost": 2200 if passed else 4000,
                    "frame_pairs": 20,
                    "decimal_seed": "987654321",
                    "seed_commitment": "private-audit-commitment",
                    "evaluation": evaluation(2200)
                    if passed
                    else evaluation(2200, (0.5, 4, 46), QUALITY_FAILURE),
                }
                if not passed:
                    report["audit"]["reason"] = "holdout quality failed"
                text = html.unescape(markdown(report))
                self.assertIn("20 frame pairs across 2 synthetic scene classes", text)
                self.assertNotIn("987654321", text)
                self.assertNotIn("private-audit-commitment", text)
                if passed:
                    self.assertIn("Accepted and retained **c001**", text)
                    self.assertIn("max against original 0 / 0 / 0", text)
                else:
                    self.assertIn("Rolled back to **original**", text)
                    self.assertIn("Reason holdout quality failed", text)
                    self.assertIn("max against original 0.5 / 4 / 46", text)
                    self.assertIn(
                        "Failed gates probe.border.output_max_delta observed 46, limit 12",
                        text,
                    )

    def test_interrupted_and_running_audits(self):
        report = fixture()
        report["audit"] = {"status": "running", "frame_pairs": 20}
        text = markdown(report)
        self.assertIn("Independent acceptance is in progress.", text)
        self.assertNotIn("frame pairs", text)
        report["audit"] = {
            "status": "interrupted",
            "retained": "original",
            "retained_cost": 4000,
            "reason": "audit attempt interrupted before its result was recorded",
        }
        text = markdown(report)
        self.assertIn("Rolled back to **original**.", text)
        self.assertIn("audit attempt interrupted", text)

    def test_model_text_cannot_inject_html_table_rows_or_links(self):
        report = fixture()
        report["attempts"][0]["hypothesis"] = (
            "Probe | <script>bad</script>\n## Fake title [link](https://private.local) "
            'token="secret-words" Authorization: Bearer abcdef and "~/private path" '
            "ISPOPT_OPENAI_API_KEY=hidden-config-value \x1b[31m " + "Z" * 300
        )
        report["attempts"][0]["parent"] = "parent| ![image](data:incorrect)"
        output = markdown(report)
        table_row = next(
            line for line in output.splitlines() if line.startswith("| 1 | c001 |")
        )
        self.assertEqual(table_row.count("|"), 11)
        for unsafe in (
            "<script>",
            "## Fake title",
            "[link](",
            "![image](",
            "Z" * 180,
            "\x1b",
        ):
            self.assertNotIn(unsafe, output)
        for private in (
            "secret-words",
            "abcdef and",
            "private.local",
            "private path",
            "hidden-config-value",
        ):
            self.assertNotIn(private, html.unescape(output))
        self.assertIn("&lt;script&gt;bad&lt;/script&gt;", output)
        self.assertIn("&#124;", output)


if __name__ == "__main__":
    unittest.main()
