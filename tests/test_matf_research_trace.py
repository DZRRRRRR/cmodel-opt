"""Research signal traces from synthetic, already cached development arrays."""

from copy import deepcopy
from types import SimpleNamespace
import json
import unittest
from unittest.mock import patch

import numpy as np

from ispopt.explore import matf


def cached(current, reference, output):
    coarse_shape = tuple((length + 1) // 2 for length in output.shape)
    coarse = np.arange(np.prod(coarse_shape), dtype=np.int64).reshape(coarse_shape)
    fine = SimpleNamespace(
        current=np.full_like(output, 17),
        reference=np.full_like(output, 18),
        confidence=np.full_like(output, 19),
        temporal_delta=np.full_like(output, 1023),
    )
    middle = SimpleNamespace(temporal_delta=coarse - 9, confidence=coarse + 31)
    frame = SimpleNamespace(current=current, reference=reference, scene="PRIVATE_SCENE")
    return frame, (output, (fine, middle), True)


class ResearchTraceTests(unittest.TestCase):
    def test_odd_sizes_and_frozen_signal_schema(self):
        current = np.arange(15, dtype=np.int32).reshape(3, 5)
        reference = current + 80
        output = current + 120
        frame, expected = cached(current, reference, output)
        trace = matf._information_trace([frame], [expected])
        self.assertEqual(
            [
                "current_center",
                "reference_center",
                "fine_spatial_current",
                "fine_spatial_reference",
                "fine_temporal_confidence",
                "middle_temporal_delta_nearest",
                "middle_temporal_confidence_nearest",
                "original_output",
            ],
            trace["columns"],
        )
        self.assertTrue(
            all(column.isascii() and len(column) <= 40 for column in trace["columns"])
        )
        self.assertEqual(set(trace), {"version", "columns", "rows"})
        self.assertEqual(len({tuple(row) for row in trace["rows"]}), 15)
        for row in trace["rows"]:
            self.assertTrue(all(type(value) is int for value in row))
            y, x = divmod(row[0], 5)
            middle = (y // 2) * 3 + x // 2
            self.assertEqual(
                [
                    row[0],
                    row[0] + 80,
                    17,
                    18,
                    19,
                    middle - 9,
                    middle + 31,
                    row[0] + 120,
                ],
                row,
            )
        self.assertNotIn("PRIVATE_SCENE", json.dumps(trace))
        self.assertNotIn(1023, {value for row in trace["rows"] for value in row})

    def test_rare_same_center_contest_is_retained_alongside_balanced_coverage(self):
        current = np.arange(23 * 31, dtype=np.int64).reshape(23, 31)
        current[-1, -1] = 1023
        a_ref, b_ref = np.zeros_like(current), np.ones_like(current)
        a_ref[-1, -1] = b_ref[-1, -1] = 1023
        a_out, b_out = np.full_like(current, 101), np.full_like(current, 207)
        a, a_expected = cached(current, a_ref, a_out)
        b, b_expected = cached(current, b_ref, b_out)
        trace = matf._information_trace([a, b], [a_expected, b_expected])
        self.assertEqual(
            trace, matf._information_trace([a, b], [a_expected, b_expected])
        )
        self.assertEqual(512, len(trace["rows"]))
        self.assertEqual(
            {101, 207},
            {row[-1] for row in trace["rows"] if row[:2] == [1023, 1023]},
        )
        self.assertEqual(128, sum(row[-1] == 101 for row in trace["rows"][:256]))
        self.assertEqual(128, sum(row[-1] == 207 for row in trace["rows"][:256]))

    def test_trace_is_opt_in_and_attached_only_to_baseline(self):
        frame, expected = cached(*(np.array([[value]]) for value in (12, 13, 14)))
        ledger_score = {
            "passes": True,
            "exact": True,
            "cost": 25,
            "error": {"mae": 0, "p99": 0, "max": 0},
            "diagnostics": {"sentinel": True},
        }
        graph = {"version": 1, "nodes": [], "output": "untouched"}
        plain, research = matf.Matf(), matf.Matf(research=True)
        for subject in (plain, research):
            subject._development = [frame], [expected], {}
            with (
                patch.object(subject, "normalize", return_value=graph),
                patch.object(matf.arch, "load", return_value=graph),
                patch.object(matf.arch, "assess", return_value={}) as assess,
                patch.object(
                    matf, "summary", side_effect=lambda _: deepcopy(ledger_score)
                ),
                patch.object(matf, "samples") as make_frames,
            ):
                reported_graph, evaluated = subject.baseline()
                assess.assert_called_once()
                make_frames.assert_not_called()
                self.assertIs(reported_graph, graph)
                if subject is research:
                    trace = evaluated["diagnostics"].pop("information_trace")
                    self.assertEqual(
                        trace["columns"], subject.objective["information_columns"]
                    )
                    self.assertEqual(14, trace["rows"][0][-1])
                self.assertEqual(ledger_score, evaluated)
                self.assertEqual(ledger_score, subject.evaluate(graph))
        self.assertNotIn("information_columns", matf.Matf.objective)
        self.assertNotIn("information_columns", plain.objective)
        self.assertEqual(
            research.objective["development"], plain.objective["development"]
        )


if __name__ == "__main__":
    unittest.main()
