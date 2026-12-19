"""Stage and run the real Workflow 4.1 Bayer acceptance smoke."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from ..view import render_html

_HERE = Path(__file__).resolve().parent
_PORTFOLIO_SCENARIOS = ("portfolio", "portfolio-authorized")
_VARIANTS = ("pass", "cfa-fail", "area-shortfall", *_PORTFOLIO_SCENARIOS)


def stage_project(directory, scenario="pass"):
    """Prepare a self-contained, frozen-input Workflow 4.1 project."""
    directory.mkdir(mode=0o700)
    manifest_name = (
        "portfolio-project.json" if scenario in _PORTFOLIO_SCENARIOS else "project.json"
    )
    manifest_source = _HERE / manifest_name
    manifest = json.loads(manifest_source.read_text(encoding="utf-8"))
    package = directory / "gate_bundle"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    assets = manifest["assets"]
    for relative in [
        "adapter.py",
        *[path for role, path in assets.items() if role != "dependencies"],
        *assets["dependencies"],
    ]:
        if relative == "gate_bundle/__init__.py":
            continue
        destination = directory / relative
        source = _HERE / relative
        if not source.is_file():
            source = _HERE.parent / destination.name
        if relative == "task.json" and scenario == "portfolio-authorized":
            task = json.loads(source.read_text(encoding="utf-8"))
            task["tradeoff"]["baseline_value_decimal"] = "100"
            for profile in task["tradeoff"]["profiles"]:
                profile["authorized"] = True
            destination.write_text(json.dumps(task, indent=2) + "\n", encoding="utf-8")
        else:
            shutil.copyfile(source, destination)
    path = directory / "project.json"
    shutil.copyfile(manifest_source, path)
    return path


def run_smoke(directory, scenario, *, runtime=None):
    """Run the scripted proposal, lock, audit and export through the normal CLI."""
    from ..report import from_run

    runtime = runtime or _HERE.parents[2]
    directory = directory.resolve()
    directory.mkdir(mode=0o700, parents=True)
    manifest = stage_project(directory / "project", scenario)
    run = directory / "workflow"
    environment = os.environ.copy()
    environment["ISPOPT_PROVIDER_COMMAND"] = json.dumps(
        [sys.executable, str(manifest.parent / "propose.py"), scenario]
    )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "ispopt.workflow",
            "auto",
            str(run),
            str(manifest),
            "--provider",
            "local",
            "--trust-local-adapter",
        ],
        cwd=runtime,
        env=environment,
        stdout=sys.stderr,
        check=True,
        timeout=120,
    )
    report = from_run(run)
    write_reports(directory, report)
    return report


def write_reports(directory, report):
    """Write the private detailed JSON and standalone view without replacing files."""
    payload = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    html = render_html(report)
    with (directory / "bayer-report.json").open("x", encoding="utf-8") as file:
        file.write(payload + "\n")
    with (directory / "bayer-report.html").open("x", encoding="utf-8") as file:
        file.write(html)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output", type=Path, help="new directory for the project, run and report"
    )
    parser.add_argument("--scenario", choices=_VARIANTS, default="pass")
    parser.add_argument(
        "--runtime", type=Path, help="path to an extracted Workflow 4.1 tree"
    )
    args = parser.parse_args()
    report = run_smoke(args.output, args.scenario, runtime=args.runtime)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
