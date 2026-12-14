"""Independent pre-trial CLI checks using only the public reference."""

from hashlib import sha256
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from benchmark.matf.scenes import samples
from benchmark.matf_arch import cli
from benchmark.matf_arch.quality import old_results


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def check():
    frames = samples("dev")
    frames = [next(f for f in frames if f.scene == scene) for scene in cli.SCENES]
    goal, probes = old_results(frames)
    data = cli.ORIGINAL.read_bytes()
    direct = cli.assess(data, frames, goal, probes, False)
    with patch.object(cli, "map_diagnostics", side_effect=RuntimeError("synthetic diagnostic failure")):
        system = cli.assess(data, frames, goal, probes, True)
    assert direct["status"] == system["status"] == "scored"
    assert direct["passes"] == system["passes"] is True
    assert direct["error"] == system["error"]
    assert direct["cost"]["total"] == system["cost"]["total"]
    assert "synthetic diagnostic failure" in system["diagnostic_error"]
    assert "node_signals" not in direct and "counterexamples" not in direct
    report = {"common_assessment_matches": True, "diagnostic_failure_is_non_blocking": True}
    manifest = {
        "reference_external_probes": {"interventions": {}},
        "reference_resource": {"total": direct["cost"]["total"], "stages": {}},
    }
    a, b = (cli.brief(group, manifest) for group in ("direct1", "system1"))
    for key in ("external_probe_limits", "quality_limits", "baseline_cost", "rounds",
                "candidate_slots_per_round", "resource_dimensions", "original_graph"):
        assert a[key] == b[key]
    assert "architecture_context" not in a and "architecture_context" in b
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        with patch.multiple(cli, ROOT=root, RUNS=root / "runs"):
            for split in ("train", "dev"):
                outputs = [cli.export(group, split) for group in ("direct1", "system1")]
                left, right = (root / out["file"] for out in outputs)
                assert digest(left) == digest(right)
                report[f"{split}_export_sha256"] = digest(left)
            group = root / "runs" / "direct1"
            for name in ("a.json", "b.json"):
                (group / name).write_text("{")
            for expected_round in (1, 2, 3):
                step = cli.submit("direct1", ("a.json", "b.json"))
                assert step["round"] == expected_round
                assert len(step["attempts"]) == 2
                assert all(row["status"] == "invalid" for row in step["attempts"])
            state = json.loads((group / "state.json").read_text())
            cli.check_slots(state)
            try:
                cli.submit("direct1", ("a.json", "b.json"))
            except ValueError as exc:
                assert "six slots" in str(exc)
            else:
                raise AssertionError("accepted a seventh candidate")
            report["invalid_and_duplicate_inputs_consume_budget"] = True
    return report


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
