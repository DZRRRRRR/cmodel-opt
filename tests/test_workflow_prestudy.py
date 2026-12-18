"""Exercise the prestudy lifecycle with in-memory providers and local journals."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from ispopt.explore.engine import atomic_write, fingerprint, read_json
from ispopt.workflow import prestudy
from ispopt.workflow.autonomous import Journal
from ispopt.workflow.experiment import Experiment
from ispopt.workflow.project import ASSETS, Project
from ispopt.workflow.theory_check import check_claim


_GROUPS = ("single-01", "single-02")
_CONFIG = {
    "version": 1,
    "maxCalls": 2,
    "brief": "Preserve response across paired frames.",
}
_USAGE = {"requestBytes": 194, "responseBytes": 81}
_PRIVATE_NOTE = "PRIVATE_PRESTUDY_FIXTURE"
_IDEAS = [
    {
        "id": "r1",
        "principle": "Reuse an intermediate across paired responses",
        "assumption": "The first intermediate is retained without rounding",
        "eliminated_work": "Skip a duplicated calculation",
        "counterexample": "A pair whose intermediate rounds differently",
    },
    {
        "id": "r2",
        "principle": "Predict from a fixed response",
        "assumption": "Paired responses are always identical",
        "eliminated_work": "Skip computing the second response",
        "counterexample": "A pair with a nonzero difference",
    },
]


def _claim(alternative, tolerance=0):
    return {
        "variables": {"x": [0, 3]},
        "reference": "x",
        "alternative": alternative,
        "tolerance": tolerance,
    }


def _review(identifier, claim=None, verdict="advance"):
    return {
        "id": identifier,
        "verdict": verdict,
        "reason": "The proposed reduction needs a local arithmetic check.",
        "claim": claim,
    }


def _request(source="return p[0];"):
    return {
        "context": {
            "baseline": {"graph": {"nodes": [{"id": "point", "body": source}]}},
            "objective": {"quality_limits": {"max": 1}},
            "history": [{"future": _PRIVATE_NOTE}],
        },
        "plan": {
            "model_instructions": "Use the frozen task constraints.",
            "autonomy": {
                "slots": [
                    {"mode": mode, "experiment": {}}
                    for mode in ("anchor", "perturb", "innovate", "pivot")
                ]
            },
        },
    }


class _Provider:
    def __init__(self, response):
        self.response = response
        self.calls = []
        self.usage = dict(_USAGE)

    def propose(self, request):
        self.calls.append(deepcopy(request))
        if isinstance(self.response, BaseException):
            raise self.response
        return deepcopy(self.response)


def _factory(*responses):
    providers = [_Provider(response) for response in responses]
    return Mock(side_effect=providers), providers


class PrestudyLifecycleTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="prestudy-unit-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.journal = Journal(
            self.root,
            {
                "protocolHash": "1" * 64,
                "deliveryId": "2" * 48,
                "taskCard": {
                    "groups": [{"id": key, "strategy": "research"} for key in _GROUPS],
                    "prestudy": prestudy.policy_card(_CONFIG),
                },
                "events": [],
            },
        )
        for key in _GROUPS:
            (self.root / "groups" / key).mkdir(parents=True)

    def _guide(self, request, factory, group=_GROUPS[0], journal=None):
        prestudy.guide(request, _CONFIG, journal or self.journal, group, factory)

    def _report(self, group=_GROUPS[0], state=None):
        return prestudy.reports(self.journal.state if state is None else state)[group]

    def _complete(self, reviews):
        factory, _ = _factory({"ideas": _IDEAS}, {"reviews": reviews})
        request = _request()
        self._guide(request, factory)
        self.assertEqual(factory.call_count, 2)
        return request

    def test_policy_is_opt_in_with_a_fixed_budget_and_a_behavior_brief(self):
        config = {
            "version": 1,
            "mode": "single",
            "intent": "smoke",
            "adapter": "trusted:adapter.py:load",
            "assets": {role: "asset.txt" for role in ASSETS},
            "strategy": "research",
            "budget": {"rounds": 1, "batch": 2, "repeats": 2},
            "selection": "exact-preferred",
        }
        (self.root / "asset.txt").write_text("synthetic")
        (self.root / "adapter.py").write_text(
            "raise AssertionError('adapter loaded')\n"
        )
        self.assertEqual(
            [group["id"] for group in Project(config, self.root).groups()],
            list(_GROUPS),
        )
        enabled = {**config, "prestudy": dict(_CONFIG)}
        Project(enabled, self.root)
        for invalid in (
            {**enabled, "mode": "comparison"},
            {**enabled, "strategy": "direct"},
            {**enabled, "strategy": "released"},
            {**enabled, "budget": {**config["budget"], "rounds": 0}},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                Project(invalid, self.root)
        for policy in (
            None,
            {},
            {**_CONFIG, "maxCalls": 1},
            {**_CONFIG, "maxCalls": 3},
            {**_CONFIG, "maxCalls": 2.0},
            {**_CONFIG, "version": True},
            {**_CONFIG, "brief": {}},
            {**_CONFIG, "brief": "   "},
            {**_CONFIG, "brief": "x" * 2001},
            {**_CONFIG, "extra": False},
        ):
            with self.subTest(policy=policy), self.assertRaises(ValueError):
                prestudy.policy_card(policy)

        manifest = self.root / "project.json"
        run = self.root / "manual"
        atomic_write(manifest, enabled)
        with patch.object(Experiment, "_load_adapter") as load_adapter:
            with self.assertRaisesRegex(
                ValueError, "prestudy requires workflow prepare/auto"
            ):
                Experiment(run).init(manifest, trust_plugin=True)
            load_adapter.assert_not_called()
        self.assertFalse(run.exists())

    def test_groups_have_fresh_stages_and_reuse_only_their_own_requests(self):
        first, second = _request(), _request("return p[0] + 1;")
        factory, providers = _factory(
            {"ideas": _IDEAS},
            {"reviews": [_review("r1", _claim("x")), _review("r2", _claim("0"))]},
            {"ideas": _IDEAS},
            {"reviews": [_review("r1", _claim("0")), _review("r2", _claim("x"))]},
        )
        self._guide(first, factory)
        self.assertEqual(self._report(_GROUPS[1])["status"], "pending")
        self._guide(second, factory, _GROUPS[1])
        self.assertEqual(factory.call_count, 4)
        for provider in providers:
            self.assertEqual(len(provider.calls), 1)
        behavior_a, critique_a, behavior_b, critique_b = (
            provider.calls[0] for provider in providers
        )
        self.assertEqual(behavior_a, behavior_b)
        self.assertEqual(
            set(behavior_a["context"]), {"behavior_brief", "output_error_limits"}
        )
        self.assertEqual(behavior_a["context"]["output_error_limits"], {"max": 1})
        self.assertEqual(
            critique_a["context"]["original_graph"],
            _request()["context"]["baseline"]["graph"],
        )
        self.assertEqual(
            critique_b["context"]["original_graph"],
            second["context"]["baseline"]["graph"],
        )
        self.assertNotIn(_PRIVATE_NOTE, repr(critique_a))
        report_a, report_b = (self._report(key) for key in _GROUPS)
        self.assertNotEqual(
            report_a["stages"][0]["responseHash"], report_b["stages"][0]["responseHash"]
        )
        self.assertEqual(report_a["selected"], ["r1"])
        self.assertEqual(report_b["selected"], ["r2"])

        resumed = Journal(self.root, read_json(self.journal.path))
        replay = _request()
        no_calls = Mock(
            side_effect=AssertionError("cached stage attempted another provider call")
        )
        self._guide(replay, no_calls, journal=resumed)
        self.assertEqual(replay, first)
        with self.assertRaises(ValueError):
            self._guide(_request("return p[0] + 1;"), no_calls, journal=resumed)
        no_calls.assert_not_called()
        self.assertEqual(len(resumed.state["events"]), 8)

    def test_transport_error_charges_the_attempt_and_retains_only_usage(self):
        factory, providers = _factory(OSError(_PRIVATE_NOTE))
        request = _request()
        self._guide(request, factory)
        report = self._report()
        self.assertEqual(report["status"], "fallback")
        self.assertEqual(report["calls"], 1)
        self.assertEqual(report["stages"][0]["status"], "transport_error")
        self.assertEqual(report["stages"][0]["usage"], _USAGE)
        self.assertIsNone(report["stages"][0]["responseHash"])
        self.assertNotIn("prestudy", request["context"])
        self.assertNotIn(_PRIVATE_NOTE, self.journal.path.read_text())
        self._guide(_request(), factory)
        self.assertEqual(factory.call_count, 1)
        self.assertEqual(len(providers[0].calls), 1)

    def test_non_object_bytes_consume_critique_call_without_public_payload(self):
        factory, _ = _factory({"ideas": _IDEAS}, _PRIVATE_NOTE.encode())
        request = _request()
        self._guide(request, factory)
        report = self._report()
        self.assertEqual(report["calls"], 2)
        self.assertEqual(report["status"], "fallback")
        self.assertEqual(report["stages"][1]["status"], "invalid_response")
        self.assertEqual(report["stages"][1]["usage"], _USAGE)
        self.assertNotIn("prestudy", request["context"])
        self.assertNotIn(_PRIVATE_NOTE, self.journal.path.read_text())
        self._guide(_request(), factory)
        self.assertEqual(factory.call_count, 2)

    def test_interruption_spends_the_call_before_the_provider_returns(self):
        factory, _ = _factory({"ideas": _IDEAS}, KeyboardInterrupt())
        with self.assertRaises(KeyboardInterrupt):
            self._guide(_request(), factory)
        resumed = Journal(self.root, read_json(self.journal.path))
        report = self._report(state=resumed.state)
        self.assertEqual(report["status"], "fallback")
        self.assertEqual(report["calls"], 2)
        self.assertEqual(report["stages"][1]["status"], "interrupted")
        self.assertEqual(report["stages"][1]["usage"], {})
        for field in ("endedAt", "durationMs", "responseHash"):
            self.assertIsNone(report["stages"][1][field])
        self.assertEqual(resumed.state["events"][-1]["kind"], "prestudy_attempt")
        request = _request()
        self._guide(request, factory, journal=resumed)
        self.assertEqual(factory.call_count, 2)
        self.assertNotIn("prestudy", request["context"])

    def test_counterexample_is_only_a_warning_when_no_route_survives(self):
        request = self._complete(
            [_review("r1", _claim("0")), _review("r2", verdict="revise")]
        )
        report = self._report()
        advice = request["context"]["prestudy"]
        self.assertEqual(report["status"], "no_selection")
        self.assertEqual(advice["ideas"], [])
        self.assertEqual(advice["reviews"], [])
        self.assertEqual(advice["selected"], [])
        self.assertEqual(
            advice["counterexamples"],
            [
                {
                    "id": "r1",
                    "inputs": {"x": 3},
                    "reference": 3,
                    "alternative": 0,
                    "error": 3,
                }
            ],
        )
        self.assertTrue(
            all(not slot["experiment"] for slot in request["plan"]["autonomy"]["slots"])
        )
        self.assertNotIn("inputs", repr(report))

    def test_anchor_refuses_bounded_error_and_unchecked_routes(self):
        request = self._complete(
            [_review("r1", _claim("x + 1", tolerance=1)), _review("r2")]
        )
        self.assertEqual(self._report()["selected"], ["r1", "r2"])
        slots = {
            slot["mode"]: slot["experiment"]
            for slot in request["plan"]["autonomy"]["slots"]
        }
        self.assertEqual(slots["anchor"], {})
        self.assertEqual(slots["perturb"], {})
        self.assertEqual(slots["innovate"], {"prestudy_route": "r1"})
        self.assertEqual(slots["pivot"], {"prestudy_route": "r2"})

    def test_forged_private_records_or_public_report_block_resume(self):
        self._complete([_review("r1", _claim("x")), _review("r2", _claim("0"))])
        state = self.journal.state
        key = _GROUPS[0]
        path = self.root / "groups" / key / "prestudy-critique.json"
        original = read_json(path)
        changed = deepcopy(original)
        changed["reviews"][0]["reason"] = _PRIVATE_NOTE
        atomic_write(path, changed)
        with self.assertRaises(ValueError):
            prestudy.verify_records(self.root, state)
        no_calls = Mock(
            side_effect=AssertionError(
                "invalid resumed state attempted a provider call"
            )
        )
        with self.assertRaises(ValueError):
            self._guide(_request(), no_calls)
        no_calls.assert_not_called()
        atomic_write(path, original)

        changed = deepcopy(state)
        changed["events"][-1]["routes"][1]["check"]["max_error"] = "2"
        self.assertEqual(
            self._report(state=changed)["routes"][1]["check"]["max_error"], "2"
        )
        with self.assertRaises(ValueError):
            prestudy.verify_records(self.root, changed)

        binding = {"reportHash": fingerprint(self._report()), "selected": ["r1"]}
        self.journal.event(
            "provider_attempt", "search", group=key, round=1, plan={"prestudy": binding}
        )
        self.assertEqual(prestudy.verify_records(self.root, state)[key], self._report())
        state["events"][-1]["plan"]["prestudy"]["reportHash"] = "a" * 64
        with self.assertRaises(ValueError):
            prestudy.verify_records(self.root, state)


class PrestudyRoundingExampleTests(unittest.TestCase):
    def test_matf_illustration_retains_the_low_two_bits_before_dividing(self):
        check = {
            "reference": "(y+2)//4-(x+2)//4",
            "variables": {"x": [0, 63], "y": [0, 63]},
            "tolerance": 0,
        }
        bad = check_claim({**check, "alternative": "(y-x+2)//4"})
        self.assertEqual(bad["checked"], 4096)
        self.assertEqual(bad["status"], "counterexample")
        self.assertEqual(bad["max_error"], 1)
        witness = bad["witness"]
        x, y = witness["inputs"]["x"], witness["inputs"]["y"]
        self.assertNotEqual((y + 2) // 4 - (x + 2) // 4, (y - x + 2) // 4)
        self.assertEqual(
            check_claim({**check, "alternative": "(y-x+((x+2)%4))//4"}),
            {
                "status": "exhaustive_domain",
                "checked": 4096,
                "domain_size": 4096,
                "max_error": 0,
                "witness": None,
            },
        )
        negative = {**check, "variables": {"x": [2, 2], "y": [0, 0]}}
        truncated = check_claim(
            {**negative, "alternative": "trunc_div(y-x+((x+2)%4),4)"}
        )
        self.assertEqual(
            truncated["witness"],
            {
                "inputs": {"x": 2, "y": 0},
                "reference": -1,
                "alternative": 0,
                "error": 1,
            },
        )


if __name__ == "__main__":
    unittest.main()
