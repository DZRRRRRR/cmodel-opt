"""Exercise paired development replay with synthetic, offline measurements."""

from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ispopt.explore import matf
from ispopt.explore.engine import fingerprint
from ispopt.workflow import development_panel as replay


GRAPH = {
    "output": "out",
    "nodes": [{"id": "coarse"}, {"id": "motion"}, {"id": "out"}],
}


def _opaque(number):
    return f"{number:024x}"


def _raw():
    return {
        "version": 1,
        "graph_digest": fingerprint(GRAPH),
        "panels": [
            {
                "id": "remove_history",
                "source_node": "coarse",
                "observation_node": "out",
                "change": {"kind": "fix", "value": 0},
                "columns": [{"name": "local_detail", "min": -8, "max": 8}],
                "output_range": [0, 1023],
                "rows": [
                    {
                        "sequence": _opaque(sequence),
                        "frame": _opaque(sequence + 10),
                        "block": _opaque(sequence + 20),
                        "point": _opaque(sequence + 30),
                        "split": "development" if sequence in (2, 4) else "challenge",
                        "inputs": [sequence],
                        "original": 500,
                        "changed": 500 - sequence,
                    }
                    for sequence in (1, 2, 3, 4)
                ],
            }
        ],
    }


def _context(raw=None):
    return {
        "baseline": {
            "graph": GRAPH,
            "passes": True,
            "exact": True,
            "diagnostics": {
                replay.DIAGNOSTIC: replay.seal(_raw() if raw is None else raw)
            },
        }
    }


def _spec(prediction="-x", **fields):
    return {
        "replay": "remove_history",
        "bindings": {"x": "local_detail"},
        "prediction": prediction,
        **fields,
    }


class DevelopmentPanelTests(unittest.TestCase):
    def test_description_does_not_disclose_rows_or_pair_outcomes(self):
        context = _context()
        description = replay.describe(context)
        self.assertTrue(description["available"])
        (panel,) = description["panels"]
        self.assertEqual(panel["bindable_columns"], ["local_detail"])
        self.assertEqual(panel["splits"]["challenge"]["sequences"], 2)
        for word in ("500", "original", "changed_rows", _opaque(31)):
            self.assertNotIn(word, str(panel))
        self.assertFalse(replay.describe({})["available"])
        self.assertFalse(replay.describe(None)["available"])

    def test_predicts_measured_effect_and_reports_dev_sequence_challenge(self):
        context = _context()
        supported = replay.run(context, _spec())
        self.assertEqual(
            (supported["status"], supported["source"], supported["checked"]),
            ("supported", "development_intervention", 4),
        )
        self.assertEqual(supported["max_error"], 0)
        self.assertEqual(supported["violations"], 0)
        self.assertEqual(
            supported["splits"]["challenge"]["observed_effect_range"], [-3, -1]
        )
        self.assertIsNone(supported["splits"]["challenge"]["witness"])
        worst = supported["splits"]["challenge"]["worst"]
        self.assertEqual(worst["changed"] - worst["original"], worst["observed_effect"])
        self.assertEqual(worst["residual"], 0)

        failed = replay.run(context, _spec("-x + (x & 1)"))
        challenge = failed["splits"]["challenge"]
        self.assertEqual(failed["status"], "counterexample")
        self.assertEqual(failed["violations"], 2)
        self.assertEqual(failed["max_error"], 1)
        self.assertEqual(failed["panel"], supported["panel"])
        self.assertEqual(failed["splits"]["development"]["violating_rows"], 0)
        self.assertEqual(challenge["violating_rows"], 2)
        self.assertEqual(challenge["witness"]["residual"], 1)
        self.assertEqual(challenge["witness"]["sequence"], _opaque(1))
        tolerant = replay.run(context, _spec("-x + (x & 1)", tolerance=1))
        self.assertEqual(tolerant["status"], "supported")
        self.assertNotEqual(tolerant["panel"], supported["panel"])
        self.assertEqual(tolerant["domain"], supported["domain"])
        renamed = _raw()
        renamed["panels"][0]["id"] = "renamed"
        relabelled = replay.run(
            _context(renamed),
            _spec("-y", replay="renamed", bindings={"y": "local_detail"}),
        )
        self.assertNotEqual(relabelled["panel"], supported["panel"])
        self.assertEqual(relabelled["domain"], supported["domain"])

        reordered = _raw()
        reordered["panels"][0]["rows"].reverse()
        self.assertEqual(
            replay.run(_context(reordered), _spec())["panel"], supported["panel"]
        )

    def test_predictions_are_bounded_and_do_not_bind_measured_values(self):
        context = _context()
        for invalid in (
            _spec(bindings={"x": "original"}),
            _spec(bindings={"x": "changed"}),
            _spec(bindings={"x": "sequence"}),
            _spec(bindings={"x": "local_detail", "y": "local_detail"}),
            _spec("__import__('os')"),
            _spec("(1 << 62) * x"),
            _spec("1 // (x - 3)"),
            _spec(tolerance=True),
            _spec(observed=[-1, -2, -3, -4]),
        ):
            with self.subTest(invalid=invalid):
                result = replay.run(context, invalid)
                self.assertEqual(
                    (result["status"], result["source"], result["checked"]),
                    ("unavailable", None, 0),
                )

    def test_rejects_modified_measurement_or_unmatched_frozen_graph(self):
        context = _context()
        diagnostic = context["baseline"]["diagnostics"][replay.DIAGNOSTIC]
        self.assertIs(replay.validate(diagnostic, graph=GRAPH), diagnostic)
        diagnostic["panels"][0]["rows"][0]["changed"] = 0
        self.assertIn("digest", replay.run(context, _spec())["reason"])
        context = _context()
        context["baseline"]["graph"] = {**GRAPH, "version": 2}
        self.assertIn("graph mismatch", replay.run(context, _spec())["reason"])
        context = _context()
        context["baseline"]["exact"] = False
        self.assertIn("exact", replay.run(context, _spec())["reason"])
        context = _context()
        del context["baseline"]["graph"]
        self.assertFalse(replay.describe(context)["available"])

    def test_rejects_cross_split_sequence_overlap_unpaired_points_and_leakage(self):
        raw = _raw()
        panel = raw["panels"][0]
        extra = deepcopy(panel)
        extra.update(id="remove_motion", source_node="motion")
        raw["panels"].append(extra)
        extra["rows"][0]["changed"] = 401
        self.assertEqual(len(replay.seal(raw)["panels"]), 2)
        for updates, reason in (
            ({"sequence": _opaque(2)}, "overlapping"),
            ({"point": _opaque(999)}, "paired original coordinates"),
            ({"original": 501}, "paired original coordinates"),
            ({"changed": 1024}, "signal ranges"),
            ({"inputs": [True]}, "signal ranges"),
        ):
            with self.subTest(updates=updates):
                altered = deepcopy(raw)
                altered["panels"][1]["rows"][0].update(updates)
                with self.assertRaisesRegex(ValueError, reason):
                    replay.seal(altered)
        for leaking in (
            "original_output",
            "reference_output",
            "oracle_label",
            "clean_target",
        ):
            with self.subTest(leaking=leaking):
                altered = deepcopy(raw)
                altered["panels"][0]["columns"][0]["name"] = leaking
                with self.assertRaisesRegex(ValueError, "cannot expose"):
                    replay.seal(altered)

    def test_matf_replay_is_opt_in_and_withholds_challenge_from_trace(self):
        challenge = SimpleNamespace(
            scene="local_motion",
            sequence=matf.SCENES.index("local_motion") * matf.COUNTS["dev"] + 1,
        )
        development = SimpleNamespace(
            scene=challenge.scene, sequence=challenge.sequence - 1
        )
        result = {"passes": True, "exact": True, "diagnostics": {}}
        with (
            patch.object(matf.arch, "load", return_value=GRAPH),
            patch.object(matf.Matf, "normalize", return_value=GRAPH),
            patch.object(matf.Matf, "evaluate", side_effect=lambda _: deepcopy(result)),
            patch.object(
                matf, "_information_trace", return_value={"trace": 1}
            ) as trace,
            patch.object(
                matf, "_development_replay", return_value={"panel": 1}
            ) as replay_build,
        ):
            _, baseline = matf.Matf().baseline()
            self.assertEqual(baseline["diagnostics"], {})
            trace.assert_not_called()
            replay_build.assert_not_called()
            with self.assertRaisesRegex(ValueError, "research mode"):
                matf.Matf(development_interventions=True)

            adapter = matf.Matf(research=True)
            adapter._development = [development, challenge], [0, 1], {}
            _, baseline = adapter.baseline()
            trace.assert_called_once_with([development, challenge], [0, 1])
            replay_build.assert_not_called()
            self.assertEqual(
                baseline["diagnostics"], {"information_trace": {"trace": 1}}
            )

            trace.reset_mock()
            adapter = matf.Matf(research=True, development_interventions=True)
            adapter._development = [development, challenge], [0, 1], {}
            _, baseline = adapter.baseline()
            trace.assert_called_once_with((development,), (0,))
            replay_build.assert_called_once_with(
                GRAPH, [development, challenge], [0, 1]
            )
            self.assertEqual(baseline["diagnostics"][replay.DIAGNOSTIC], {"panel": 1})


if __name__ == "__main__":
    unittest.main()
