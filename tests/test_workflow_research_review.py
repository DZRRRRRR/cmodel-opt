"""Check the private offline expert report against sealed, synthetic lead evidence."""

from copy import deepcopy
from html.parser import HTMLParser
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ispopt.workflow import lead
from ispopt.workflow.prestudy import _seal
from ispopt.workflow.research_review import document

import test_workflow_research_depth as fixtures
from test_workflow_research_notebook import _lead_replay_notebook


_MODEL_TEXT = (
    '<script>alert("research")</script><img src=x onerror=alert(1)>'
    '<a href="https://example.invalid/leak">模型文本</a>'
)
_GROUP = "system-01"


class _Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.elements = []
        self.parts = []
        self._style = False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))
        if tag == "style":
            self._style = True

    def handle_endtag(self, tag):
        if tag == "style":
            self._style = False

    def handle_data(self, data):
        if not self._style and data.strip():
            self.parts.append(data.strip())

    @property
    def text(self):
        return " ".join(self.parts)


def _verified_study(directory):
    handoff = fixtures._handoff()
    handoff["selection"]["reason"] = "一位精度解释保留了所有测试边界。"
    with patch.object(fixtures, "_handoff", return_value=handoff):
        key, journal, _ = fixtures._guide(directory)
    studies = lead.study(directory, journal, private=True)
    return key, journal, {"groups": {key: {"leadResearch": studies[key]}}}


class ResearchReviewTests(unittest.TestCase):
    def test_requires_explicit_private_opt_in_and_a_lead_target(self):
        with TemporaryDirectory() as folder:
            _, _, study = _verified_study(Path(folder))
            with self.assertRaises(ValueError):
                document(study)
        for invalid in ({}, {"groups": {_GROUP: {"investigation": [{"round": 1}]}}}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                document(invalid, private=True)

    def test_presents_two_competing_predictions_and_only_inert_model_text(self):
        with TemporaryDirectory() as folder:
            key, _, study = _verified_study(Path(folder))
        report = study["groups"][key]["leadResearch"][0]
        # Defense in depth. The lead normally rejects markup in a hypothesis.
        report["records"][0]["proposal"]["observation"] = _MODEL_TEXT
        report["UNUSED_RAW_SERIALIZED_INPUT"] = "DO_NOT_EMBED: entire study payload"
        report["engineering"] = [
            {
                "candidate": "c017",
                "parent": "c011",
                "selected": report["selected"],
                "handoff": "r1a5",
                "actual": 3,
                "category": "quality_failed",
                "forecast": {"metric": "total_delta", "at_most": -2},
                "verdict": "missed",
                "attribution": {
                    "verdict": "mismatch",
                    "prototype": "different",
                    "checks": [{"node": "point", "change": "body", "observed": False}],
                    "deltas": {"total": 3},
                    "diagnosis": "implementation_mismatch",
                    "next": "check_implementation",
                    "passes": False,
                    "exact": False,
                },
            },
            {
                "candidate": "c018",
                "parent": "c011",
                "selected": report["selected"],
                "handoff": "r1a5",
                "actual": -5,
                "category": "exact",
                "forecast": {"metric": "total_delta", "at_most": -2},
                "verdict": "met",
                "attribution": {
                    "verdict": "consistent",
                    "prototype": "matched",
                    "checks": [{"node": "point", "change": "body", "observed": True}],
                    "deltas": {"total": -5},
                    "control": {"candidate": "c019", "total_delta": -4},
                    "diagnosis": "paired_gain",
                    "next": "challenge_generalization",
                    "passes": True,
                    "exact": True,
                },
            },
        ]
        html = document(study, private=True)
        page = _Page(html)
        for value in (
            "私有研究复盘",
            "入选",
            "对照",
            "选型理由",
            "一位精度解释保留了所有测试边界。",
            "retained low bit selects the output bin",
            "coarser bins encode the same response",
            "x // 2",
            "x // 3",
            "反例",
            "已找到反例，显示最坏见证",
            "实际父图",
            "同父对照",
            "总代价",
            "开发画质",
            "implementation_mismatch",
            "c017",
            "c011",
            "c019",
            "-5",
            "-4",
            "局部结果只适用于已检验的输入域",
            "局部支持不能证明整图等价",
            "与独立验收分开",
            _MODEL_TEXT,
        ):
            with self.subTest(value=value):
                self.assertIn(value, page.text)
        self.assertNotIn("UNUSED_RAW_SERIALIZED_INPUT", html)
        self.assertNotIn("DO_NOT_EMBED", html)
        self.assertNotIn(_MODEL_TEXT, html)
        self.assertIn("default-src 'none'", html)
        for tag, attrs in page.elements:
            self.assertNotIn(
                tag, {"script", "iframe", "object", "embed", "img", "link", "form"}
            )
            self.assertFalse(any(name.startswith("on") for name in attrs))
            if "href" in attrs:
                self.assertTrue(attrs["href"].startswith("#"), attrs["href"])
        anchors = {attrs["id"] for _, attrs in page.elements if "id" in attrs}
        links = {attrs["href"][1:] for _, attrs in page.elements if "href" in attrs}
        for action in ("r1a1", "r1a2", "r1a3", "r1a4"):
            self.assertIn(f"{key}-{action}", links & anchors)
        self.assertLessEqual(links, anchors)

    def test_development_replay_shows_worst_values_without_dumping_sample_data(self):
        study = _lead_replay_notebook()
        report = next(iter(study["groups"].values()))["leadResearch"][0]
        report.update(stop="handoff", engineering=[])
        records = {record["id"]: record for record in report["records"]}
        for step in report["steps"]:
            record = records[step["id"]]
            record["proposal"].update(action=step["action"], parents=step["parents"])
            if step["action"] == "hypothesis":
                record["proposal"]["focus"] = "PRIVATE_NODE"
            record["evidence"]["source"] = step.get("source")
            record["evidence"]["rows"] = [
                {"sequence": "RAW_SAMPLE_NOT_FOR_HTML", "x": 99999}
            ]
        page = _Page(document(study, private=True))
        self.assertIn("挑战分区 · 输出改变 3 / 4 点", page.text)
        self.assertIn("最大误差点输入 x=79", page.text)
        self.assertIn("最坏点原值 11 干预后 7", page.text)
        self.assertIn("预测变化 -1 实际变化 -4 残差 3", page.text)
        for hidden in (
            "RAW_SAMPLE_NOT_FOR_HTML",
            "PRIVATE_SEQUENCE",
            "private-frame",
            "private-block",
            "private-point",
        ):
            self.assertNotIn(hidden, page.text)

    def test_unresolved_nested_experiment_does_not_break_the_report(self):
        with TemporaryDirectory() as folder:
            key, _, study = _verified_study(Path(folder))
        report = study["groups"][key]["leadResearch"][0]
        plan = report["records"][0]["proposal"]
        for invalid in (
            {"action": "intervene", "spec": "RAW_INVALID_SPEC"},
            {
                "action": "intervene",
                "spec": {"bindings": {"x": [{"node": {"RAW_INVALID_SPEC": "value"}}]}},
            },
            {"action": "program", "target": {"bindings": "RAW_INVALID_SPEC"}},
        ):
            with self.subTest(invalid=invalid):
                plan["experiment"] = invalid
                html = document(study, private=True)
                page = _Page(html)
                self.assertIn("未能解析实验定义", page.text)
                self.assertIn("选型理由", page.text)
                self.assertIn("x // 3", page.text)
                self.assertNotIn("RAW_INVALID_SPEC", html)

    def test_cli_requires_private_and_reads_the_sealed_lead_records(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            key, journal, _ = _verified_study(directory)
            # Exercise the real command's group selection using its expected system id.
            (directory / "groups" / key).rename(directory / "groups" / _GROUP)
            journal = deepcopy(journal)
            journal["taskCard"]["groups"][0]["id"] = _GROUP
            journal["taskCard"]["groups"].append(
                {"id": "direct-01", "strategy": "direct"}
            )
            for event in journal["events"]:
                event["group"] = _GROUP
                if event["kind"] == "lead_result":
                    record = json.loads(
                        (
                            directory
                            / "groups"
                            / _GROUP
                            / f"lead-01-{event['index']:02}.json"
                        ).read_text()
                    )
                    event["responseHash"] = _seal(
                        journal, _GROUP, event["requestHash"], record
                    )
            (directory / "autonomy.json").write_text(json.dumps(journal))
            argv = [
                sys.executable,
                "-m",
                "ispopt.workflow",
                "study",
                str(directory),
                "--format",
                "html",
                "--group",
            ]

            def run(group, *flags):
                return subprocess.run(
                    [*argv, group, *flags],
                    text=True,
                    capture_output=True,
                    timeout=10,
                )

            public = run(_GROUP)
            self.assertEqual((public.returncode, public.stdout), (2, ""))
            result = run(_GROUP, "--private")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("私有研究复盘", _Page(result.stdout).text)
            self.assertIn(f"{_GROUP}-r1a3", result.stdout)
            direct = run("direct-01", "--private")
            self.assertEqual((direct.returncode, direct.stdout), (2, ""))


if __name__ == "__main__":
    unittest.main()
