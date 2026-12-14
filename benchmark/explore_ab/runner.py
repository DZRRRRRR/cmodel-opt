"""Prepare and run the frozen A-stage candidate-shaping protocol."""

import argparse
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile

import numpy as np

from benchmark.matf.scenes import samples
from ispopt.explore.decode import MAX_RESPONSE
from ispopt.explore.engine import Engine, atomic_write, commit_seed, read_json
from ispopt.explore.matf import Matf


ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / ".runs" / "explore_ab"
RELEASE = "d6e1e49"
GROUPS = ("direct1", "system1", "direct2", "system2")
ROUNDS = 3
BATCH = 2
SELECTION = "cheapest"
PROTOCOL_FILES = (
    "benchmark/explore_ab/README.md",
    "benchmark/explore_ab/__main__.py",
    "benchmark/explore_ab/runner.py",
)


def digest(data):
    return sha256(data).hexdigest()


def value_hash(path):
    return digest(path.read_bytes())


def released_file(commit, name):
    return subprocess.check_output(["git", "show", f"{commit}:{name}"], cwd=ROOT)


def private_seed_path(stage):
    key = digest(str(ROOT).encode())[:20]
    return Path(tempfile.gettempdir()) / f"ispopt-explore-ab-{key}-{stage}.seed"


def planner_file(stage):
    return ROOT / (
        "ispopt/explore/planner.py"
        if stage == "A"
        else "benchmark/explore_ab/planner_b.py"
    )


def neutral_plan(_):
    return {}


class PreparationMatf(Matf):
    """Evaluate the common original once, then pass that same result to each engine."""

    def baseline(self):
        if not hasattr(self, "_original"):
            self._original = super().baseline()
        return self._original


@contextmanager
def prepare_gate():
    RUNS.mkdir(parents=True, exist_ok=True)
    with (RUNS / ".prepare.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def prepare(stage):
    with prepare_gate():
        directory = RUNS / stage
        secret_path = private_seed_path(stage)
        if directory.exists() or secret_path.exists():
            raise ValueError("stage is already prepared")
        previous_audit = RUNS / "A" / "audit.json"
        if stage == "B" and (
            not previous_audit.is_file()
            or set(read_json(previous_audit).get("groups", {})) != set(GROUPS)
        ):
            raise ValueError("finish and archive A before preparing B")
        used_planner_hash = value_hash(planner_file(stage))
        adapter = PreparationMatf()
        identity = adapter.identity()
        commit = subprocess.check_output(
            ["git", "rev-parse", f"{RELEASE}^{{commit}}"], cwd=ROOT, text=True
        ).strip()
        compared = (*identity["sources"], "ispopt/explore/planner.py")
        for name in compared:
            if digest(released_file(commit, name)) != value_hash(ROOT / name):
                raise ValueError(f"released evaluation or planner file changed: {name}")
        secret = secrets.randbits(128)
        commitment = commit_seed(secret)
        temporary = Path(tempfile.mkdtemp(prefix=f".{stage}-", dir=RUNS))
        secret_written = False
        try:
            (temporary / "_engine").mkdir(mode=0o700)
            for group in GROUPS:
                work = temporary / group
                work.mkdir(mode=0o700)
                engine = Engine(temporary / "_engine" / group, adapter)
                engine.init(ROUNDS, BATCH, SELECTION)
                with engine.open() as ledger:
                    ledger["holdout_commitment"] = commitment
                    engine.save(ledger)
                (engine.directory / ".holdout.seed").unlink()
            _, evaluation = adapter.baseline()
            manifest = {
                "format": 1,
                "stage": stage,
                "release": commit,
                "groups": GROUPS,
                "pairs": (("direct1", "system1"), ("direct2", "system2")),
                "rounds": ROUNDS,
                "batch": BATCH,
                "selection": SELECTION,
                "holdout_pairs": 80,
                "holdout_seed_sha256": commitment,
                "adapter_identity": identity,
                "planner_sha256": used_planner_hash,
                "previous_audit_sha256": value_hash(previous_audit)
                if stage == "B"
                else None,
                "protocol_sources": {
                    name: value_hash(ROOT / name) for name in PROTOCOL_FILES
                },
                "original": {
                    "sha256": value_hash(ROOT / "benchmark/matf_arch/original.json"),
                    "cost": evaluation["cost"],
                    "resource": public_original_resource(evaluation),
                },
                "objective": {"selection": SELECTION, **adapter.objective},
            }
            # The seed is never put in a candidate-facing directory or request.
            fd = os.open(secret_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            secret_written = True
            with os.fdopen(fd, "w") as handle:
                handle.write(str(secret))
                handle.flush()
                os.fsync(handle.fileno())
            manifest_path = temporary / "manifest.json"
            atomic_write(manifest_path, manifest)
            commitment_file = temporary / "manifest.sha256"
            commitment_file.write_text(value_hash(manifest_path) + "\n")
            temporary.rename(directory)
        except BaseException:
            shutil.rmtree(temporary, ignore_errors=True)
            if secret_written:
                secret_path.unlink(missing_ok=True)
            raise
    return {
        "stage": stage,
        "manifest": str((directory / "manifest.json").relative_to(ROOT)),
        "manifest_sha256": (directory / "manifest.sha256").read_text().strip(),
        "holdout_seed_sha256": commitment,
        "original_cost": evaluation["cost"],
        "groups": GROUPS,
    }


def frozen(stage):
    directory = RUNS / stage
    body = directory / "manifest.json"
    if value_hash(body) != (directory / "manifest.sha256").read_text().strip():
        raise ValueError("manifest changed after preparation")
    manifest = read_json(body)
    if manifest["stage"] != stage or manifest["groups"] != list(GROUPS):
        raise ValueError("invalid stage manifest")
    if manifest["adapter_identity"] != Matf().identity():
        raise ValueError("evaluation identity changed")
    if manifest["planner_sha256"] != value_hash(planner_file(stage)):
        raise ValueError("frozen planner changed")
    if stage == "B" and manifest["previous_audit_sha256"] != value_hash(
        RUNS / "A" / "audit.json"
    ):
        raise ValueError("A audit changed after B preparation")
    for name, recorded in manifest["protocol_sources"].items():
        if recorded != value_hash(ROOT / name):
            raise ValueError(f"frozen protocol file changed: {name}")
    return manifest


def group_engine(stage, group):
    directory = RUNS / stage / "_engine" / group
    if group.startswith("direct"):
        planner = neutral_plan
    elif stage == "B":
        from .planner_b import plan as planner
    else:
        planner = None
    return Engine(directory, Matf(), planner=planner)


def group_path(stage, group, file, extension):
    name = Path(file)
    workspace = (RUNS / stage / group).resolve()
    if name.is_absolute() or name.parts[:-1]:
        raise ValueError("use a simple filename in the assigned group folder")
    if name.suffix != extension:
        raise ValueError(f"expected a {extension} filename")
    resolved = workspace / name
    if resolved.resolve().parent != workspace or resolved.is_symlink():
        raise ValueError("unsafe group filename")
    return resolved


def public_original_resource(evaluation):
    source = evaluation["diagnostics"]["resource"]
    keys = (
        "components",
        "lanes",
        "cycle_budget",
        "cycles_per_frame_proxy",
        "peak_logical_cache_bits",
        "peak_replicated_cache_bits",
    )
    return {key: source[key] for key in keys if key in source}


def public_attempt(attempt):
    keys = (
        "id",
        "parent",
        "round",
        "slot",
        "status",
        "category",
        "hash",
        "duplicate_of",
        "hypothesis",
        "reason",
    )
    evaluation = attempt.get("evaluation", {})
    return {
        **{key: attempt[key] for key in keys if key in attempt},
        "evaluation": {
            key: evaluation[key]
            for key in ("cost", "error", "passes", "exact")
            if key in evaluation
        },
    }


def clean_request(raw, manifest, group, history):
    if group.startswith("system"):
        request = raw
    else:
        baseline = raw["context"]["baseline"]
        request = {
            "context": {
                **{
                    key: raw["context"][key]
                    for key in ("task", "objective", "remaining", "round", "slots")
                },
                "baseline": {**public_attempt(baseline), "graph": baseline["graph"]},
                "history": [public_attempt(row) for row in history],
            },
            "slots": raw["slots"],
            "response_schema": raw["response_schema"],
        }
    request["public"] = {
        "stage": manifest["stage"],
        "group": group,
        "input_and_rules": [
            "benchmark/matf_arch/README.md",
            "benchmark/matf_arch/resource.md",
            "benchmark/matf_arch/original.json",
            "benchmark/explore_ab/README.md",
        ],
        "original_resource": manifest["original"]["resource"],
        "allowed_parent_lookup": "graph STAGE GROUP ID",
    }
    return request


def ask(engine, manifest, group):
    raw = engine.ask()
    history = [] if group.startswith("system") else engine.report()["attempts"]
    return clean_request(raw, manifest, group, history)


def public_round(result):
    return {
        "round": result["round"],
        "attempts": [public_attempt(item) for item in result["attempts"]],
    }


def public_status(result):
    keys = (
        "task",
        "phase",
        "holdout_commitment",
        "completed_rounds",
        "round_limit",
        "batch",
        "attempted_slots",
        "remaining_slots",
        "baseline_cost",
        "locked",
    )
    return {key: result[key] for key in keys}


def sample(stage, group, split):
    file = group_path(stage, group, f"{split}.npz", ".npz")
    frames = samples(split)
    fields = {}
    for index, frame in enumerate(frames):
        for field in (
            "scene",
            "sequence",
            "current",
            "reference",
            "clean",
            "moving",
            "previous_clean",
        ):
            fields[f"{index:03d}_{field}"] = getattr(frame, field)
    with file.open("xb") as handle:
        np.savez_compressed(handle, **fields)
    return {"path": str(file.relative_to(ROOT)), "frame_pairs": len(frames)}


def emit(result, output):
    value = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if output:
        with output.open("x") as handle:
            handle.write(value)
    else:
        print(value, end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in (
        "prepare",
        "ask",
        "tell",
        "graph",
        "status",
        "resume",
        "lock",
        "sample",
    ):
        command = commands.add_parser(name)
        command.add_argument("stage", choices=("A", "B"))
        if name != "prepare":
            command.add_argument("group", choices=GROUPS)
        if name in ("ask", "graph"):
            command.add_argument(
                "--output", help="new JSON filename in your group folder"
            )
        if name == "tell":
            command.add_argument("file", help="JSON filename in your group folder")
        if name == "graph":
            command.add_argument("id")
        if name == "sample":
            command.add_argument("split", choices=("train", "dev"))
    args = parser.parse_args()
    try:
        output = None
        if args.command == "prepare":
            result = prepare(args.stage)
        else:
            manifest = frozen(args.stage)
            engine = group_engine(args.stage, args.group)
            direct = args.group.startswith("direct")
            if getattr(args, "output", None):
                output = group_path(args.stage, args.group, args.output, ".json")
            if args.command == "ask":
                result = ask(engine, manifest, args.group)
            elif args.command == "tell":
                source = group_path(args.stage, args.group, args.file, ".json")
                with source.open("rb") as file:
                    result = engine.tell(file.read(MAX_RESPONSE + 1))
                if direct:
                    result = public_round(result)
            elif args.command == "resume":
                result = engine.resume()
                if direct:
                    result = (
                        public_round(result)
                        if "attempts" in result
                        else public_status(result)
                    )
            elif args.command == "graph":
                result = engine.graph(args.id)
            elif args.command == "lock":
                result = engine.lock()
            elif args.command == "sample":
                result = sample(args.stage, args.group, args.split)
            else:
                result = engine.status()
                if direct:
                    result = public_status(result)
        emit(result, output)
        return 0
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(str(error), file=sys.stderr)
        return 2
