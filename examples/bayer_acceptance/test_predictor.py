import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from examples.bayer_acceptance.predictor import Predictor, PredictorError, compare

HERE = Path(__file__).resolve().parent


def _source(directory, name, score):
    path = directory / name
    path.write_text(f"/* FIXTURE_AREA_SCORE: {score} */\n")
    return path


def _config(directory, **overrides):
    data = json.loads((HERE / "predictor.example.json").read_text())
    data["argv"][:2] = [sys.executable, str(HERE / "fixture_predictor.py")]
    data.update(overrides)
    path = directory / "config.json"
    path.write_text(json.dumps(data))
    return Predictor(path)


def _command(script):
    return [sys.executable, "-c", script, "{cmodel}", "{report}"]


def _report(value):
    return _command(
        f"import sys; from pathlib import Path; Path(sys.argv[2]).write_text({value!r})"
    )


def test_fixture_provenance_and_gate(tmp_path):
    predictor = Predictor(HERE / "predictor.example.json")
    baseline_path = _source(tmp_path, "baseline {report} with spaces.c", "100")
    baseline = predictor.measure(baseline_path)
    candidate = predictor.measure(_source(tmp_path, "candidate.c", "66"))
    assert baseline["kind"] == "resource_proxy"
    assert baseline["fixture"] is True
    assert baseline["report_identity_source"] == "verified"
    assert (
        baseline["cmodel_sha256"]
        == hashlib.sha256(baseline_path.read_bytes()).hexdigest()
    )
    expected_report = (
        '{"_cmodel_opt_synthetic_area_fixture":true,"metrics":{"predicted_area":100},"identity":'
        + json.dumps(
            {
                "tool": "synthetic-score-fixture",
                "tool_version": "1",
                "scope": "synthetic Bayer demo",
                "unit": "score",
                "constraints_id": "synthetic-score-v1",
                "dependencies": {},
                "fixture": True,
            }
        )
        + "}"
    )
    assert (
        baseline["report_sha256"]
        == hashlib.sha256(expected_report.encode()).hexdigest()
    )
    public = json.dumps(baseline)
    assert str(tmp_path) not in public
    assert "FIXTURE_AREA_SCORE" not in public
    assert compare(baseline, candidate) == {
        "passed": True,
        "saving_pct": 34.0,
        "target_pct": 34.0,
    }


@pytest.mark.parametrize(
    ("score", "passes"),
    [
        ("65.999999999999999999999999999999", True),
        ("66.000000000000000000000000000001", False),
        ("67", False),
    ],
)
def test_unrounded_gate(tmp_path, score, passes):
    predictor = _config(tmp_path)
    baseline = predictor.measure(_source(tmp_path, "baseline.c", 100))
    candidate = predictor.measure(_source(tmp_path, "candidate.c", score))
    assert compare(baseline, candidate)["passed"] is passes


@pytest.mark.parametrize(
    "value",
    ["true", "0", "-1", "NaN", "Infinity", '"66"', "1e999", "1e-999", "1e9999999999"],
)
def test_invalid_values(tmp_path, value):
    predictor = _config(
        tmp_path,
        argv=_report(f'{{"area":{value}}}'),
        value_path=["area"],
        report_identity_paths={},
    )
    with pytest.raises(PredictorError):
        predictor.measure(_source(tmp_path, "baseline.c", 100))


@pytest.mark.parametrize(
    "change",
    [
        {"unit": "um2"},
        {"tool_version": "2"},
        {"scope": "different"},
        {"constraints_id": "different"},
        {"fixture": False},
        {"dependencies": {"abc": "a" * 64}},
    ],
)
def test_report_identity_mismatches(tmp_path, change):
    predictor = _config(tmp_path, **change)
    with pytest.raises(PredictorError, match="identity mismatch"):
        predictor.measure(_source(tmp_path, "baseline.c", 100))


def test_builtin_fixture_cannot_be_relabeled_as_production(tmp_path):
    wrapper = tmp_path / "company-predictor.py"
    wrapper.write_bytes((HERE / "fixture_predictor.py").read_bytes())
    predictor = _config(
        tmp_path,
        argv=[
            sys.executable,
            wrapper.name,
            "--cmodel",
            "{cmodel}",
            "--report",
            "{report}",
        ],
        fixture=False,
        report_identity_paths={},
        tool="company-area-predictor",
        unit="um2",
    )
    with pytest.raises(PredictorError, match="built-in fixture"):
        predictor.measure(_source(tmp_path, "candidate.c", 66))


def test_custom_command_without_report_identity_is_supported(tmp_path):
    predictor = _config(
        tmp_path,
        argv=_report('{"area":1320.5}'),
        value_path=["area"],
        report_identity_paths={},
        fixture=False,
        tool="company-predictor",
        unit="um2",
    )
    measurement = predictor.measure(_source(tmp_path, "candidate.c", 66))
    assert measurement["value"] == 1320.5
    assert measurement["fixture"] is False
    assert measurement["report_identity_source"] == "configured"


def test_company_template_matches_sanitized_sample(tmp_path):
    config = json.loads((HERE / "predictor.company.example.json").read_text())
    report = json.loads((HERE / "company-report.example.json").read_text())
    assert config["dependencies"] == report["metadata"]["dependency_sha256"]
    dep = tmp_path / "abc"
    dep.write_bytes(b"test-only sample dependency")
    dependencies = {"abc": hashlib.sha256(dep.read_bytes()).hexdigest()}
    report["metadata"]["dependency_sha256"] = dependencies
    config.update(dependencies=dependencies, dependency_files={"abc": dep.name})
    source = _source(tmp_path, "candidate.c", 66)
    config["argv"] = _report(json.dumps(report))
    predictor = _config(tmp_path, **config)
    with pytest.raises(PredictorError, match="explicitly marked as an example"):
        predictor.measure(source)
    del report["metadata"]["example"]
    config["argv"] = _report(json.dumps(report))
    predictor = _config(tmp_path, **config)
    measurement = predictor.measure(source)
    assert measurement["value"] == 1320.5
    assert measurement["unit"] == "um2"
    assert measurement["report_identity_source"] == "partially_verified"
    assert measurement["verified_dependency_files"] == ["abc"]


def test_equal_estimates_have_zero_saving(tmp_path):
    predictor = _config(tmp_path)
    baseline = predictor.measure(_source(tmp_path, "baseline.c", "100.0"))
    candidate = predictor.measure(_source(tmp_path, "candidate.c", "100.000"))
    assert compare(baseline, candidate) == {
        "passed": False,
        "saving_pct": 0.0,
        "target_pct": 34.0,
    }
    assert compare(baseline, candidate, 0)["passed"]


def test_compare_rejects_unrepresentable_input(tmp_path):
    predictor = _config(tmp_path)
    baseline = predictor.measure(_source(tmp_path, "baseline.c", 100))
    candidate = {**predictor.identity(), "value": Decimal("1e-9999999999")}
    with pytest.raises(PredictorError, match="numeric range"):
        compare(baseline, candidate)


@pytest.mark.parametrize(
    ("script", "error"),
    [
        ("import sys; sys.exit(3)", "status 3"),
        ("pass", "did not create a JSON report"),
        ("import time; time.sleep(3)", "timed out"),
    ],
)
def test_subprocess_failure(tmp_path, script, error):
    predictor = _config(tmp_path, argv=_command(script), timeout_s=0.25)
    with pytest.raises(PredictorError, match=error):
        predictor.measure(_source(tmp_path, "baseline.c", 100))


def test_configured_and_verified_identities_cannot_be_compared(tmp_path):
    source = _source(tmp_path, "baseline.c", 100)
    verified = _config(tmp_path).measure(source)
    configured = _config(tmp_path, report_identity_paths={}).measure(source)
    assert configured["report_identity_source"] == "configured"
    with pytest.raises(PredictorError, match="identities differ"):
        compare(verified, configured)


def test_configuration_change_invalidates_comparison(tmp_path):
    source = _source(tmp_path, "baseline.c", 100)
    baseline = _config(tmp_path).measure(source)
    candidate = _config(tmp_path, timeout_s=20).measure(source)
    with pytest.raises(PredictorError, match="measurement identities differ"):
        compare(baseline, candidate)


def test_optional_dependency_files_are_verified(tmp_path):
    dep = tmp_path / "abc"
    dep.write_bytes(b"abc-fixture")
    predictor = _config(
        tmp_path,
        report_identity_paths={},
        dependency_files={"abc": dep.name},
        dependencies={"abc": hashlib.sha256(dep.read_bytes()).hexdigest()},
    )
    source = _source(tmp_path, "baseline.c", 100)
    predictor.measure(source)
    dep.write_bytes(b"another-abc-fixture")
    with pytest.raises(PredictorError, match="dependency digest mismatch"):
        predictor.measure(source)


def test_missing_report_does_not_reuse_previous_report(tmp_path):
    predictor = _config(
        tmp_path,
        argv=_command(
            "import sys; from pathlib import Path; "
            'Path(sys.argv[1]).read_text() == "report" and Path(sys.argv[2]).write_text(\'{"area":100}\')'
        ),
        value_path=["area"],
        report_identity_paths={},
    )
    source = tmp_path / "source.c"
    source.write_text("report")
    assert predictor.measure(source)["value"] == 100
    source.write_text("skip")
    with pytest.raises(PredictorError, match="did not create a JSON report"):
        predictor.measure(source)


def test_unknown_config_field(tmp_path):
    with pytest.raises(PredictorError, match="unknown predictor configuration field"):
        _config(tmp_path, unknown_option=True)


def test_duplicate_report_key(tmp_path):
    predictor = _config(
        tmp_path,
        argv=_report('{"area":100,"area":66}'),
        value_path=["area"],
        report_identity_paths={},
    )
    with pytest.raises(PredictorError, match="invalid predictor JSON"):
        predictor.measure(_source(tmp_path, "baseline.c", 100))


@pytest.mark.parametrize("link_function", ["symlink", "link"])
def test_report_cannot_be_a_link_to_an_existing_file(tmp_path, link_function):
    source = tmp_path / "source.c"
    source.write_text('{"area":100}')
    predictor = _config(
        tmp_path,
        argv=_command(f"import os, sys; os.{link_function}(sys.argv[1], sys.argv[2])"),
        value_path=["area"],
        report_identity_paths={},
    )
    with pytest.raises(PredictorError, match="did not create"):
        predictor.measure(source)


def test_command_script_edit_changes_invocation_identity(tmp_path):
    script = tmp_path / "measure.py"
    script.write_bytes((HERE / "fixture_predictor.py").read_bytes())
    argv = [sys.executable, script.name, "--cmodel", "{cmodel}", "--report", "{report}"]
    predictor = _config(tmp_path, argv=argv)
    source = _source(tmp_path, "baseline.c", 100)
    baseline = predictor.measure(source)
    with script.open("ab") as stream:
        stream.write(b"\n# updated\n")
    with pytest.raises(PredictorError, match="command file changed"):
        predictor.measure(source)
    updated = _config(tmp_path, argv=argv).measure(source)
    with pytest.raises(PredictorError, match="measurement identities differ"):
        compare(baseline, updated)
