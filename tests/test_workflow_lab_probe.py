import json

import unittest

from ispopt.workflow import lab_probe


def _context(rows, signals=("source", "neighbor")):
    columns = [*signals, "original_output"]
    return {
        "objective": {"information_columns": columns},
        "baseline": {
            "passes": True,
            "exact": True,
            "diagnostics": {
                "information_trace": {"version": 1, "columns": columns[:], "rows": rows}
            },
        },
    }


def _probe(kind, *expressions, **kwargs):
    return {
        "kind": kind,
        "bindings": {"x": "source", "y": "neighbor"},
        "expressions": list(expressions),
        **kwargs,
    }


def _trace(ctx):
    return ctx["baseline"]["diagnostics"]["information_trace"]


class LabProbeTests(unittest.TestCase):
    def test_describe_only_approved_trace_and_no_rows(self):
        ctx = _context([[333, 10, 3], [7, -9, 12]])
        result = lab_probe.describe(ctx)
        assert result["available"] is True
        assert result["rows"] == 2
        assert result["bindable_columns"] == ["source", "neighbor"]
        assert result["observed_ranges"]["source"] == [7, 333]
        assert "information_trace" not in json.dumps(result)

        trace = _trace(ctx)
        ctx["baseline"]["diagnostics"] = {}
        ctx["development"] = {"information_trace": trace}
        ctx["holdout"] = {"information_trace": trace}
        assert lab_probe.describe(ctx)["available"] is False
        assert lab_probe.run(ctx, _probe("prediction", "x"))["checked"] == 0

    def test_reject_trace_contract_mismatch(self):
        for mutate in [
            lambda ctx: ctx["baseline"].update(exact=False),
            lambda ctx: ctx["objective"].update(
                information_columns=["secret", "original_output"]
            ),
            lambda ctx: _trace(ctx).update(version=True),
            lambda ctx: _trace(ctx).update(columns=["source", "original_output"]),
            lambda ctx: _trace(ctx).update(rows=[[1, 2, True]]),
            lambda ctx: _trace(ctx).update(rows=[[1, 2]]),
            lambda ctx: _trace(ctx).update(rows=[[1, 2, 2**31]]),
        ]:
            with self.subTest(mutate=mutate):
                ctx = _context([[1, 2, 3]])
                mutate(ctx)
                assert lab_probe.describe(ctx)["available"] is False
                assert (
                    lab_probe.run(ctx, _probe("prediction", "x"))["status"]
                    == "unavailable"
                )

    def test_collision_detected_across_slices_and_groups(self):
        ctx = _context([[3, 0, 10], [3, 1, 17], [11, 1, 5]])
        result = lab_probe.run(
            ctx,
            _probe(
                "collisions",
                "x",
                tolerance=3,
                where=[{"left": "y", "operator": "eq", "right": "0"}],
                group_by="y",
            ),
        )
        assert result["status"] == "supported"
        assert result["checked"] == 3
        assert result["slice_hides_violations"] is True
        assert result["selected"]["singleton_keys"] == 1
        assert result["excluded"]["violating_keys"] == 0
        assert result["full"]["min_worst_case_error"] == 4
        assert result["full"]["widest_collision"] == {
            "key": [3],
            "low": {"row": 0, "original": 10},
            "high": {"row": 1, "original": 17},
            "rows": 2,
        }
        assert result["blind_keys"]["examples"] == [{"key": [11], "rows": 1, "row": 2}]
        assert result["groups"]["total"] == 1

        assert (
            lab_probe.run(ctx, _probe("collisions", "x", tolerance=3))["status"]
            == "counterexample"
        )
        assert (
            lab_probe.run(ctx, _probe("collisions", "x", tolerance=4))["status"]
            == "supported"
        )

    def test_prediction_uses_integer_semantics_and_observed_32_bit_inputs(self):
        ctx = _context([[-90001, 2, -45000], [6, 5, 0], [1, -2, 0]])
        probe = _probe("prediction", "trunc_div(x, y)", group_by="x & 1")
        result = lab_probe.run(ctx, probe)
        assert result["status"] == "counterexample"
        assert result["checked"] == 3
        assert result["selected"]["max_error"] == 1
        assert result["selected"]["sum_absolute_error"] == 1
        assert result["selected"]["worst"] == {
            "row": 1,
            "value": 1,
            "original": 0,
            "error": 1,
        }
        assert result["groups"]["examples"][0]["group"] == 0

    def test_extremes_coverage_constant_key_and_empty_slice(self):
        ctx = _context([[1, -3, 5], [3, 8, 1], [9, 0, 2]])
        test = _probe("extremes", "x - y")
        result = lab_probe.run(ctx, test)
        assert result["selected"]["min"] == {"row": 1, "value": -5}
        assert result["selected"]["max"] == {"row": 2, "value": 9}
        assert lab_probe.run(ctx, _probe("coverage"))["selected"]["largest_bucket"] == 3
        assert lab_probe.run(ctx, _probe("collisions"))["status"] == "counterexample"

        test["where"] = [{"left": "x", "operator": "lt", "right": "0"}]
        result = lab_probe.run(ctx, test)
        assert result["status"] == "unavailable"
        assert result["checked"] == 3
        assert result["reason"] == "empty_selected_slice"
        assert result["selected"]["min"] is None
        assert result["full"] == result["excluded"]

    def test_reject_invalid_probe(self):
        for spec in [
            _probe("prediction", "x.__class__"),
            _probe("prediction", "__import__(x)"),
            _probe("prediction", "x**2"),
            _probe("prediction", "x > y"),
            _probe("prediction", "x / y"),
            _probe("prediction", "x", "y"),
            _probe("prediction", "x", tolerance=True),
            _probe("prediction", "x", bindings={"x": "original_output"}),
            _probe(
                "prediction", "x", where=[{"left": "x", "operator": [], "right": "y"}]
            ),
            _probe("extremes", "x", tolerance=0),
        ]:
            with self.subTest(spec=spec):
                assert (
                    lab_probe.run(_context([[1, 2, 3]]), spec)["status"]
                    == "unavailable"
                )

    def test_invalid_arithmetic_outside_selected_slice(self):
        for expression in ["x // y", "x << 63", "x >> -x"]:
            with self.subTest(expression=expression):
                ctx = _context([[0, 1, 4], [3, 0, 0]])
                result = lab_probe.run(
                    ctx,
                    _probe(
                        "prediction",
                        expression,
                        where=[{"left": "x", "operator": "eq", "right": "0"}],
                    ),
                )
                assert result["status"] == "unavailable"
                assert result["checked"] == result["invalid_expression_row"] == 1

    def test_supports_all_aliases_and_bounded_group_output(self):
        signals = tuple(f"sig{column}" for column in range(8))
        ctx = _context([[index] * 8 + [index * 8] for index in range(10)], signals)
        aliases = ("x", "y", "z", "w", "u", "v", "s", "t")
        result = lab_probe.run(
            ctx,
            {
                "kind": "prediction",
                "bindings": dict(zip(aliases, signals, strict=True)),
                "expressions": [" + ".join(aliases)],
                "group_by": "x",
            },
        )
        assert result["status"] == "supported"
        assert result["groups"]["omitted"] == 2
        assert len(result["groups"]["examples"]) == 8
        assert "action" not in lab_probe.schema()["properties"]
        json.dumps(result, allow_nan=False)
