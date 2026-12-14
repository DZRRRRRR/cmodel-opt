"""Stage C entry point, leaving the frozen A/B runner unchanged."""

import argparse
import os
from pathlib import Path
import secrets
import shutil
import sys
import tempfile

from . import audit as archive
from . import runner as r
from ispopt.explore.engine import Engine, atomic_write, commit_seed, read_json


STAGE = "C"
PLANNER = r.ROOT / "benchmark/explore_ab/planner_c.py"
PREREGISTRATION = r.ROOT / "benchmark/explore_ab/review/preregistration-C.md"
CODE = r.ROOT / "benchmark/explore_ab/stage_c.py"


def source_hashes():
    return {
        str(path.relative_to(r.ROOT)): r.value_hash(path)
        for path in (PLANNER, PREREGISTRATION, CODE)
    }


def path(stage=STAGE):
    return r.RUNS / stage


def prepare():
    with r.prepare_gate():
        previous = r.frozen("B")
        if set(read_json(path("B") / "audit.json")["groups"]) != set(r.GROUPS):
            raise ValueError("complete the B audit before preparing C")
        hashes = source_hashes()
        directory = path()
        secret_path = r.private_seed_path(STAGE)
        if directory.exists() or secret_path.exists():
            raise ValueError("C is already prepared")
        adapter = r.PreparationMatf()
        secret = secrets.randbits(128)
        commitment = commit_seed(secret)
        temporary = Path(tempfile.mkdtemp(prefix=".C-", dir=r.RUNS))
        secret_written = False
        try:
            (temporary / "_engine").mkdir(mode=0o700)
            for group in r.GROUPS:
                (temporary / group).mkdir(mode=0o700)
                engine = Engine(temporary / "_engine" / group, adapter)
                engine.init(r.ROUNDS, r.BATCH, r.SELECTION)
                with engine.open() as ledger:
                    ledger["holdout_commitment"] = commitment
                    engine.save(ledger)
                (engine.directory / ".holdout.seed").unlink()
            _, evaluation = adapter.baseline()
            if evaluation["cost"] != previous["original"]["cost"]:
                raise ValueError("stage C original cost differs from stage B")
            fd = os.open(secret_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            secret_written = True
            with os.fdopen(fd, "w") as file:
                file.write(str(secret))
                file.flush()
                os.fsync(file.fileno())
            manifest = {
                **previous,
                "stage": STAGE,
                "holdout_seed_sha256": commitment,
                "planner_sha256": hashes[str(PLANNER.relative_to(r.ROOT))],
                "previous_audit_sha256": r.value_hash(path("B") / "audit.json"),
                "previous_manifest_sha256": r.value_hash(path("B") / "manifest.json"),
                "protocol_sources": {**previous["protocol_sources"], **hashes},
            }
            atomic_write(temporary / "manifest.json", manifest)
            manifest_hash = r.value_hash(temporary / "manifest.json")
            (temporary / "manifest.sha256").write_text(manifest_hash + "\n")
            temporary.rename(directory)
        except BaseException:
            shutil.rmtree(temporary, ignore_errors=True)
            if secret_written:
                secret_path.unlink(missing_ok=True)
            raise
    return {
        "manifest": str((directory / "manifest.json").relative_to(r.ROOT)),
        "manifest_sha256": manifest_hash,
        "holdout_seed_sha256": commitment,
        "planner_sha256": manifest["planner_sha256"],
        "original_cost": evaluation["cost"],
    }


def frozen():
    directory = path()
    body = directory / "manifest.json"
    if r.value_hash(body) != (directory / "manifest.sha256").read_text().strip():
        raise ValueError("C manifest changed")
    manifest = read_json(body)
    if manifest["stage"] != STAGE or manifest["groups"] != list(r.GROUPS):
        raise ValueError("invalid C manifest")
    if manifest["adapter_identity"] != r.Matf().identity():
        raise ValueError("evaluation identity changed")
    for name, expected in manifest["protocol_sources"].items():
        if r.value_hash(r.ROOT / name) != expected:
            raise ValueError(f"C frozen dependency changed: {name}")
    for label, name in (
        ("previous_audit_sha256", "audit.json"),
        ("previous_manifest_sha256", "manifest.json"),
    ):
        if manifest[label] != r.value_hash(path("B") / name):
            raise ValueError("B lineage changed")
    return manifest


def engine_for(group, directory=None):
    planner = r.neutral_plan
    if group.startswith("system"):
        from .planner_c import plan as planner
    return Engine(directory or path() / "_engine" / group, r.Matf(), planner=planner)


def candidate_command(args, manifest):
    engine = engine_for(args.group)
    direct = args.group.startswith("direct")
    command = args.command
    output = (
        r.group_path(STAGE, args.group, args.output, ".json")
        if getattr(args, "output", None)
        else None
    )
    if command == "ask":
        return r.ask(engine, manifest, args.group), output
    if command == "tell":
        with r.group_path(STAGE, args.group, args.file, ".json").open("rb") as file:
            result = engine.tell(file.read(r.MAX_RESPONSE + 1))
        return (r.public_round(result) if direct else result), output
    if command == "resume":
        result = engine.resume()
        project = r.public_round if "attempts" in result else r.public_status
        return (project(result) if direct else result), output
    if command == "graph":
        return engine.graph(args.id), output
    if command == "lock":
        return engine.lock(), output
    if command == "sample":
        return r.sample(STAGE, args.group, args.split), output
    result = engine.status()
    return (r.public_status(result) if direct else result), output


def audit_stage(manifest, development_only):
    # The shared verifier uses group_engine only to read the evaluator ledger.
    # No planner participates in the audit.
    ledgers = archive.group_ledgers(STAGE, manifest)
    output = r.ROOT / "benchmark" / "results" / "explore_ab" / STAGE
    archive.archive_development(STAGE, manifest, ledgers, output)
    if development_only:
        return {"development": str((output / "development.json").relative_to(r.ROOT))}
    result = archive.audit(STAGE, manifest, ledgers)
    archive.archive_results(STAGE, manifest, output)
    return {
        group: {
            "retained_cost": row["retained_cost"],
            "fallback": row["fallback"],
            "fraction_savings": row["fraction_savings"],
            "error": row["assessment"].get("error"),
        }
        for group, row in result["groups"].items()
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in (
        "prepare",
        "ask",
        "tell",
        "resume",
        "status",
        "graph",
        "sample",
        "lock",
        "audit",
    ):
        command = sub.add_parser(name)
        if name not in ("prepare", "audit"):
            command.add_argument("group", choices=r.GROUPS)
        if name in ("ask", "graph"):
            command.add_argument("--output")
        if name == "tell":
            command.add_argument("file")
        if name == "graph":
            command.add_argument("id")
        if name == "sample":
            command.add_argument("split", choices=("train", "dev"))
        if name == "audit":
            command.add_argument("--development-only", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            r.emit(prepare(), None)
        elif args.command == "audit":
            r.emit(audit_stage(frozen(), args.development_only), None)
        else:
            r.emit(*candidate_command(args, frozen()))
        return 0
    except (OSError, ValueError, KeyError) as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
