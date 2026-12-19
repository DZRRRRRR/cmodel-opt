"""Derive one offline strategy for the full pre-authorized qualification grid."""

import fcntl
from pathlib import Path

from ispopt.explore.decode import parse
from ispopt.explore.engine import fingerprint

from . import campaign, evolution
from .evolution import _bytes, _publish, _require
from .project import Project, assert_fields, owner_file


def _publish_or_match(files):
    """After an interruption, only create missing files with identical frozen inputs."""
    missing = {}
    for path, data in files.items():
        _require(not path.is_symlink(), "unexpected link in research cycle")
        if path.exists():
            _require(
                path.is_file() and path.read_bytes() == data,
                "research cycle evidence changed",
            )
        else:
            missing[path] = data
    if missing:
        _publish(missing)


def run(plan_path, workspace, *, trust=False):
    """The owner declares trusted histories and workpoints once, before execution."""
    plan_path = Path(plan_path).resolve(strict=True)
    root = plan_path.parent
    workspace = Path(workspace).absolute()
    _require(
        not workspace.is_symlink()
        and not plan_path.is_relative_to(workspace.resolve()),
        "invalid cycle workspace",
    )
    workspace = workspace.resolve()
    plan = parse(plan_path.read_bytes())
    assert_fields(
        plan,
        {"version", "sources", "provider", "evaluations", "activation"},
        optional={"isolation"},
    )
    _require(
        type(plan["version"]) is int
        and plan["version"] == 1
        and plan["provider"] in ("local", "openai-compatible")
        and plan.get("isolation", "sandbox") in ("sandbox", "process")
        and type(plan["activation"]) is str
        and campaign._ACTIVATION_NAME.fullmatch(plan["activation"])
        and type(plan["sources"]) is list
        and 1 <= len(plan["sources"]) <= 96
        and type(plan["evaluations"]) is list
        and 1 <= len(plan["evaluations"]) <= 96,
        "invalid research cycle plan",
    )
    sources = []
    for ref in plan["sources"]:
        assert_fields(ref, {"run", "sha256"})
        _require(
            type(ref["run"]) is str and not Path(ref["run"]).is_absolute(),
            "source must be relative to plan",
        )
        path = (root / ref["run"]).resolve(strict=True)
        _require(
            path.is_dir()
            and path.is_relative_to(root)
            and not path.is_relative_to(workspace),
            "invalid source run",
        )
        sources.append((path, ref["sha256"]))
    owners = {}
    for item in plan["evaluations"]:
        assert_fields(item, {"fallback"})
        path = owner_file(root, item["fallback"])
        owner = Project.load(path)
        _require(
            path not in owners
            and not path.is_relative_to(workspace)
            and (trust or not owner.plugin)
            and owner.config["mode"] == "comparison"
            and owner.config.get("leadResearch", {}).get("version") == 2
            and (
                plan.get("isolation", "sandbox") == "sandbox"
                or owner.config["intent"] == "smoke"
            ),
            "each slot needs a distinct, authorized comparison project",
        )
        owners[path] = owner
    workspace.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = workspace / ".cycle.lock"
    _require(not lock.is_symlink(), "unsafe cycle lock")
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        snapshot = workspace / "cycle.json"
        _require(
            snapshot.exists() or all(p == lock for p in workspace.iterdir()),
            "cycle workspace is not empty",
        )
        frozen = {
            "plan": plan,
            "root": str(root),
            "projects": [fingerprint([p.config, p.frozen()]) for p in owners.values()],
        }
        generation = fingerprint(frozen)[:20]
        _publish_or_match({snapshot: _bytes(frozen)})
        histories = evolution._histories(sources)
        selected = None
        pairs = []
        for index, (path, owner) in enumerate(owners.items(), 1):
            output = path.with_name(f"candidate-{generation}-{index:02}.json")
            report, files = evolution._derive(owner, output, histories)
            strategy = {
                k: report[k]
                for k in (
                    "policy",
                    "libraryHash",
                    "entries",
                    "skipped",
                    "lineageComplete",
                    "developmentFamilyCount",
                )
            }
            if selected is None:
                selected = strategy
            _require(
                strategy == selected,
                "workpoints must derive the same research strategy",
            )
            _publish_or_match(files)
            pairs.append(
                dict(
                    candidate=output.relative_to(root).as_posix(),
                    fallback=path.relative_to(root).as_posix(),
                )
            )
        generated = root / f"campaign-{generation}.json"
        _publish_or_match(
            {
                generated: _bytes(
                    {
                        **{k: v for k, v in plan.items() if k != "sources"},
                        "evaluations": pairs,
                    }
                )
            }
        )
        result = campaign.run(generated, workspace / "qualification", trust=trust)
        return {**result, "proposed": selected, "generation": generation}
