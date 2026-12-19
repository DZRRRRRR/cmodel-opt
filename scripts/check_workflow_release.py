"""Validate a workflow release in a fresh directory using pure software fixtures."""

import argparse
import json
from hashlib import sha256
from math import isfinite
import os
from pathlib import Path, PurePosixPath
import re
from shutil import which
import stat
import subprocess
import sys
import tempfile
from zipfile import BadZipFile, ZipFile

from .package_workflow import (
    SENSITIVE,
    VERIFIED_SAMPLE,
    VERIFIED_SAMPLE_FILES,
    VERIFIED_SAMPLE_SHA256,
    build,
    members,
)


PREFIX = "ispopt-workflow"
# Keep this list explicit. Several legacy test modules initialize the MATF
# evaluator or compile the point-kernel example when discovered.
CHECKS = (
    "test_explore_provider.py",
    "test_explore_engine.py",
    "test_workflow.py",
    "test_workflow_operations.py",
    "test_workflow_area.py",
    "test_workflow_autonomous.py",
    "test_workflow_isolated_delivery.py",
    "test_workflow_worker.py",
    "test_workflow_runtime.py",
    "test_workflow_sample_identity.py",
    "test_workflow_semantics.py",
    "test_workflow_hypothesis.py",
    "test_workflow_assurance.py",
    "test_workflow_guidance.py",
    "test_workflow_learning.py",
    "test_workflow_information.py",
    "test_workflow_factorial.py",
    "test_workflow_source_math.py",
    "test_workflow_state_codes.py",
    "test_workflow_parameter_flow.py",
    "test_workflow_contrasts.py",
    "test_workflow_research.py",
    "test_workflow_challenges.py",
    "test_workflow_inquiry.py",
    "test_workflow_research_agenda.py",
    "test_workflow_research_cli.py",
    "test_workflow_research_delivery.py",
    "test_workflow_research_replay.py",
    "test_workflow_theory_check.py",
    "test_workflow_theory.py",
    "test_workflow_prestudy.py",
    "test_workflow_prestudy_delivery.py",
    "test_workflow_study_evidence.py",
    "test_workflow_distinguish.py",
    "test_workflow_oracle.py",
    "test_workflow_foundation.py",
    "test_workflow_investigation.py",
    "test_workflow_investigation_evidence.py",
    "test_workflow_deep_delivery.py",
    "test_workflow_lab_probe.py",
    "test_workflow_lab_program.py",
    "test_workflow_lab_experiment.py",
    "test_workflow_science.py",
    "test_workflow_intervention.py",
    "test_workflow_attribution.py",
    "test_workflow_development_panel.py",
    "test_workflow_panel_integration.py",
    "test_workflow_research_depth.py",
    "test_workflow_research_lineage.py",
    "test_workflow_research_memory.py",
    "test_workflow_research_review.py",
    "test_workflow_strategy_comparison.py",
    "test_workflow_pilot_roles.py",
    "test_workflow_lead_comparison.py",
    "test_workflow_evolution.py",
    "test_workflow_campaign.py",
    "test_workflow_cycle_positive.py",
    "test_workflow_research_v4_demo.py",
    "test_workflow_offline.py",
    "test_workflow_lead.py",
    "test_workflow_lead_delivery.py",
    "test_workflow_research_notebook.py",
    "test_matf_research_trace.py",
    "test_studio_research.py",
    "test_workflow_model_context.py",
    "test_workflow_verification.py",
    "test_workflow_promotion.py",
    "test_workflow_provenance.py",
    "test_workflow_review.py",
    "test_studio_autonomy.py",
    "test_studio_data.py",
    "test_studio_evidence.py",
)


def _unpack(archive, destination, *, expected_members=None):
    expected = sha256(archive.read_bytes()).hexdigest()
    sidecar = archive.with_suffix(archive.suffix + ".sha256")
    if sidecar.read_text(encoding="ascii") != f"{expected}  {archive.name}\n":
        raise ValueError("release checksum does not match the archive")
    with ZipFile(archive) as bundle:
        names = set()
        for entry in bundle.infolist():
            path = PurePosixPath(entry.filename)
            if (
                not path.parts
                or path.parts[0] != PREFIX
                or len(path.parts) < 2
                or ".." in path.parts
                or path.as_posix() != entry.filename
                or "\\" in entry.filename
                or entry.filename in names
                or not stat.S_ISREG(entry.external_attr >> 16)
            ):
                raise ValueError("release contains an unsafe or repeated member")
            names.add(entry.filename)
        if not names or bundle.testzip() is not None:
            raise ValueError("release archive is empty or corrupt")
        if expected_members is not None:
            expected_names = {f"{PREFIX}/{name}" for name in expected_members}
            if names != expected_names:
                raise ValueError(
                    "committed archive member inventory differs from release sources"
                )
            for name, data in expected_members.items():
                if bundle.read(f"{PREFIX}/{name}") != data:
                    raise ValueError(
                        f"committed archive member differs from release source: {name}"
                    )
        if destination is not None:
            bundle.extractall(destination)
    checkout = destination / PREFIX if destination is not None else None
    return checkout, expected, len(names)


def check_committed_archive(archive):
    """Compare decoded members, regardless of ZIP compressor or platform."""
    _, digest, count = _unpack(archive, None, expected_members=dict(members()))
    print(f"Committed ZIP matches release sources: {count} files, SHA-256 {digest}")


_PRIVATE_BYTES = re.compile(
    rb"PRIVATE_SYNTHETIC_|isolated-delivery-[A-Za-z0-9_]+|return p\[0\]"
    rb"|/(?:private/tmp|tmp|var/folders|Volumes)/|[A-Za-z]:[\\/](?:Users|Temp)[\\/]"
)
_PRIVATE_FIELDS = frozenset(
    {
        "body",
        "hypothesis",
        "proposal",
        "project_dir",
        "private_path",
        "source_code",
        "source_path",
        "raw_sample",
        "raw_samples",
        "raw_response",
        "information_trace",
        "informationTrace",
        "decimal_seed",
        "holdout_seed",
        "provider_log",
        "log",
        "stdout",
        "stderr",
    }
)
_EMBEDDED = re.compile(
    rb'<script type="application/json" id="studio-data">(.*?)</script>',
    re.DOTALL,
)


def _inspect_sample_bits(directory):
    if (
        directory.is_symlink()
        or not directory.is_dir()
        or {path.name for path in directory.iterdir()}
        != set(VERIFIED_SAMPLE_FILES.split())
    ):
        raise ValueError("public sample does not have the sealed artifact inventory")
    assets = {}
    for path in directory.iterdir():
        if path.is_symlink() or not path.is_file():
            raise ValueError("public sample members must be regular files")
        data = path.read_bytes()
        if SENSITIVE.search(data) or _PRIVATE_BYTES.search(data):
            raise ValueError("private content in the public sample")
        assets[path.name] = data
        if path.suffix != ".json":
            continue
        todo = [json.loads(data)]
        while todo:
            node = todo.pop()
            if isinstance(node, dict):
                if _PRIVATE_FIELDS & node.keys() or any(
                    node.get(key) for key in ("images", "rawFrames", "pixelRows")
                ):
                    raise ValueError("private payload field in the public sample")
                todo.extend(node.values())
            elif isinstance(node, list):
                todo.extend(node)
    pin = sha256(assets["SHA256SUMS"]).hexdigest()
    if pin != VERIFIED_SAMPLE_SHA256:
        raise ValueError("public sample differs from its trusted pin")
    embedded = _EMBEDDED.findall(assets["studio.html"])
    if len(embedded) != 1 or json.loads(embedded[0]) != json.loads(
        assets["studio.json"]
    ):
        raise ValueError("public sample Studio payload is inconsistent")
    return assets


def _clean_env():
    omitted = {
        "PYTHONPATH",
        "PYTHONHOME",
        "ISPOPT_TEST_REQUIRE_SANDBOX",
    }
    return {
        key: value
        for key, value in os.environ.items()
        if key not in omitted and not key.startswith("ISPOPT_")
    }


def _run(command, checkout, env):
    subprocess.run(command, cwd=checkout, env=env, check=True, timeout=180)


def _expect_output(command, checkout, env, code, predicate):
    result = subprocess.run(
        command,
        cwd=checkout,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != code or not predicate(json.loads(result.stdout)):
        raise ValueError(
            f"public fixture CLI did not produce expected result: {command[3]}"
        )


def _qualify_cycle(checkout, env):
    result = subprocess.run(
        [sys.executable, "-m", "scripts.verify_qualification_cycle", "--full"],
        cwd=checkout,
        env=env,
        capture_output=True,
        text=True,
        timeout=720,
    )
    if result.returncode:
        raise ValueError(
            f"native synthetic qualification failed\n{result.stderr.strip()}"
        )
    summary = json.loads(result.stdout)
    comparison = (
        summary.get("incumbent_comparison") if isinstance(summary, dict) else None
    )
    interval = comparison.get("ci95_pp") if isinstance(comparison, dict) else None
    if not (
        isinstance(comparison, dict)
        and summary.get("scope") == "SYNTHETIC SOFTWARE VERIFICATION ONLY"
        and summary.get("mode") == "full"
        and summary.get("campaign_decision") == "promote"
        and summary.get("verified_deliveries") == {"candidate": 24, "fallback": 24}
        and comparison.get("matched_workpoints") == 12
        and comparison.get("passed") is True
        and isinstance(interval, list)
        and len(interval) == 2
        and all(type(value) in (int, float) and isfinite(value) for value in interval)
        and 0 < interval[0] <= interval[1]
        and summary.get("verified_activation") is True
        and type(summary.get("additional_calls_on_resume")) is int
        and summary["additional_calls_on_resume"] == 0
    ):
        raise ValueError(
            "native synthetic qualification summary did not meet the release checks"
        )
    print(result.stdout.strip())


def check(archive=None, *, require_native_sandbox=False, qualify_cycle=False):
    with tempfile.TemporaryDirectory(prefix="ispopt-release-") as temp:
        root = Path(temp).resolve()
        env = _clean_env()
        if require_native_sandbox:
            env["ISPOPT_TEST_REQUIRE_SANDBOX"] = "1"
        if archive is None:
            # This test verifies byte-for-byte reproducibility, source closure,
            # relative links and offline Studio assets before the unpacked tests.
            checkout = Path(__file__).resolve().parents[1]
            _run(
                [
                    sys.executable,
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    "tests",
                    "-p",
                    "test_package_workflow.py",
                    "-v",
                ],
                checkout,
                env,
            )
            archive = root / (PREFIX + ".zip")
            build(archive)
        checkout, digest, files = _unpack(archive, root / "expanded")
        _inspect_sample_bits(checkout / VERIFIED_SAMPLE)
        _run(
            [
                sys.executable,
                "-m",
                "ispopt.workflow",
                "verify",
                VERIFIED_SAMPLE,
                "--expected-sha256",
                VERIFIED_SAMPLE_SHA256,
            ],
            checkout,
            env,
        )
        _expect_output(
            [
                sys.executable,
                "-m",
                "ispopt.workflow",
                "verify",
                VERIFIED_SAMPLE,
                "--expected-sha256",
                VERIFIED_SAMPLE_SHA256,
                "--require-pilot",
            ],
            checkout,
            env,
            3,
            lambda result: (
                result["valid"] is True and result["pilot"]["ready"] is False
            ),
        )
        _expect_output(
            [
                sys.executable,
                "-m",
                "ispopt.workflow",
                "promote",
                "examples/workflow/promotion-matrix.json",
            ],
            checkout,
            env,
            1,
            lambda result: (
                result["decision"] == "blocked" and result["selected"] is None
            ),
        )
        for pattern in CHECKS:
            if not (checkout / "tests" / pattern).is_file():
                raise ValueError(f"release fixture is missing: {pattern}")
            _run(
                [
                    sys.executable,
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    "tests",
                    "-p",
                    pattern,
                    "-v",
                ],
                checkout,
                env,
            )
        if not which("node", path=env.get("PATH")):
            raise ValueError("Node.js is required for release acceptance")
        _run(
            [
                "node",
                "--test",
                "tests/studio_quality_math.test.js",
                "tests/studio_quality_input.test.js",
                "tests/studio_research.test.js",
            ],
            checkout,
            env,
        )
        if qualify_cycle:
            _qualify_cycle(checkout, env)
        print(f"Release archive passed: {files} regular files, SHA-256 {digest}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive",
        type=Path,
        help="verify an existing ZIP and its associated SHA-256 file",
    )
    parser.add_argument("--require-native-sandbox", action="store_true")
    parser.add_argument(
        "--qualify-cycle",
        action="store_true",
        help="run the full native synthetic qualification in the unpacked archive",
    )
    parser.add_argument(
        "--check-committed",
        type=Path,
        metavar="ZIP",
        help="only check that a committed ZIP and its checksum match the current release sources",
    )
    args = parser.parse_args(argv)
    try:
        if args.check_committed is not None:
            if (
                args.archive is not None
                or args.require_native_sandbox
                or args.qualify_cycle
            ):
                raise ValueError(
                    "--check-committed is a separate archive provenance check"
                )
            check_committed_archive(args.check_committed)
        else:
            check(
                args.archive,
                require_native_sandbox=args.require_native_sandbox,
                qualify_cycle=args.qualify_cycle,
            )
    except (
        ValueError,
        OSError,
        RuntimeError,
        BadZipFile,
        subprocess.SubprocessError,
    ) as error:
        parser.exit(2, f"release_check: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
