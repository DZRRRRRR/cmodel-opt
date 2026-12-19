"""Turn authenticated development histories into a prospective, offline policy."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ispopt.explore.engine import fingerprint, read_json

from . import autonomous, lead, promotion, provenance, research_memory, strategy_replay
from .project import Project
from .study_evidence import _digest
from .verification import VerificationError, _json, _read_bundle, verify_delivery


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _bytes(data):
    return (
        json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)
        + "\n"
    ).encode()


def _output(directory, path):
    path = Path(path)
    _require(
        path.suffix == ".json"
        and path.parent.resolve() == directory
        and not path.is_symlink(),
        "output must be a fresh JSON file beside the owner project",
    )
    return directory / path.name


def _publish(files):
    """Publish the manifest last. Never overwrite a competing writer or an owner file."""
    directory = next(iter(files)).parent
    with TemporaryDirectory(dir=directory, prefix=".evolution-") as folder:
        staged = {}
        for path, raw in files.items():
            _require(
                path.parent == directory
                and not path.exists()
                and not path.is_symlink(),
                "output already exists",
            )
            temp = Path(folder) / path.name
            temp.write_bytes(raw)
            temp.chmod(0o600)
            staged[path] = temp
        published = []
        try:
            for path, temp in staged.items():
                os.link(temp, path)
                published.append(path)
        except OSError:
            for path in published:
                if path.exists() and path.samefile(staged[path]):
                    path.unlink()
            raise


def _verified(run, trusted):
    """Authenticate public projections AND private programs, graphs, and readings."""
    run = Path(run).resolve(strict=True)
    delivery = run.with_name(run.name + "-delivery")
    _require(_digest(trusted), "a trusted delivery SHA-256 is required")
    checked = verify_delivery(delivery, expected_sha256=trusted)
    _require(
        checked["passed"] and checked["trust"] == "external_digest_match",
        "delivery verification failed",
    )
    try:
        files, _ = _read_bundle(delivery, trusted)
        card = _json(files["task-card.json"])
        _require(
            card.get("leadResearch", {}).get("version") == 2,
            "source requires sealed research version 2",
        )
        _require(
            (card.get("qualification") or {}).get("dataSplit") != "unseen-module",
            "unseen qualification modules are reserved for evaluation",
        )
        trace = _json(files["nodes.json"])["trace"]
        state = read_json(run / "autonomy.json")
        _require(
            state.get("execution") == "delivered"
            and state.get("deliveryDigest") == trusted
            and fingerprint(state["taskCard"]) == fingerprint(card)
            and _json(files["delivery.json"])
            == autonomous._delivery_identity(autonomous.Journal(run, state)),
            "source run does not match delivery",
        )
        _require(
            fingerprint(lead.reports(state)) == fingerprint(trace["leadResearch"])
            and provenance.lead_seals(state) == trace["leadSeals"],
            "research trace or development seals changed",
        )
        # study verifies private response seals, the baseline and every round's
        # graph/measurement digest. Its projection excludes acceptance and seeds.
        groups = lead.study(run, state, private=True)
        return [(trusted, key, rounds) for key, rounds in sorted(groups.items())]
    except (
        KeyError,
        IndexError,
        TypeError,
        OSError,
        VerificationError,
        RecursionError,
        OverflowError,
    ):
        raise ValueError("incomplete authenticated development history") from None


def propose(project, output, sources):
    """No adapter/model invocation and no writes into the previous project or runs."""
    owner = Project.load(Path(project))
    output = _output(owner.directory, output)
    report, files = _derive(owner, output, _histories(sources))
    _publish(files)
    return report


def _histories(sources):
    _require(
        1 <= len(sources) <= 96 and all(_digest(ref) for _, ref in sources),
        "invalid source references",
    )
    _require(len({ref for _, ref in sources}) == len(sources), "duplicate source")
    histories = []
    for run, digest in sorted(sources, key=lambda item: item[1]):
        histories.extend(_verified(run, digest))
    _require(histories, "no completed research groups")
    return histories


def _derive(owner, output, histories):
    config = deepcopy(owner.config)
    _require("leadResearch" in config, "target must configure a lead researcher")
    research = config["leadResearch"]
    prior = (
        research_memory.load(owner.directory, research["library"])
        if "library" in research
        else None
    )
    replay = strategy_replay.replay(
        [item[2] for item in histories], research.get("policy", "adaptive")
    )
    library, skipped = research_memory.collect(histories, prior)
    for entry in library["entries"]:
        research_memory._check_entry(entry)
    raw = _bytes(library)
    _require(
        len(raw) <= research_memory._MAX_BYTES,
        "split sources into smaller research libraries",
    )
    library_path = output.with_suffix(".library.json")
    pin = sha256(raw).hexdigest()
    config["mode"] = "comparison"
    research.update(
        version=2,
        policy=replay["policy"],
        library={"path": library_path.name, "sha256": pin},
    )
    lead.policy_card(research)
    report = dict(
        version=1,
        policy=replay["policy"],
        previousPolicy=owner.config["leadResearch"].get("policy", "adaptive"),
        entries=len(library["entries"]),
        skipped=skipped,
        libraryHash=pin,
        replay=replay,
        sources=[
            {"delivery": d, "group": k, "rounds": len(turns)}
            for d, k, turns in histories
        ],
        scope="candidate_only_requires_independent_qualification",
    )
    return report, {
        library_path: raw,
        output.with_suffix(".replay.json"): _bytes(report),
        output: _bytes(config),
    }


def activate(
    matrix_path,
    candidate_path,
    fallback_path,
    output_path,
    provider_kind,
    *,
    expected_frozen=None,
):
    """Recompute the gate and bind both policies to the current owner environment."""
    result = promotion.promote(matrix_path)
    if result["decision"] == "blocked":
        return dict(decision="blocked", selected=None, activated=False)
    candidates = {
        "candidate": Project.load(Path(candidate_path)),
        "fallback": Project.load(Path(fallback_path)),
    }
    first = candidates["candidate"]
    output = _output(first.directory, output_path)
    common = {k: v for k, v in first.config.items() if k != "leadResearch"}
    for role, project in candidates.items():
        _require(
            "leadResearch" in project.config
            and project.directory == first.directory
            and {k: v for k, v in project.config.items() if k != "leadResearch"}
            == common,
            "candidate and fallback must share one owner and frozen project",
        )
        identity = autonomous.preview_identity(project, provider_kind)
        _require(
            identity == {k: result[role][k] for k in identity},
            "policy or provider identity mismatch",
        )
    chosen = "candidate" if result["decision"] == "promote" else "fallback"
    selected = candidates[chosen]
    config = {**selected.config, "mode": "single"}
    _require(
        autonomous.preview_identity(Project(config, selected.directory), provider_kind)
        == result["selected"],
        "selected identity changed",
    )
    if expected_frozen is not None:
        for role, path in (("candidate", candidate_path), ("fallback", fallback_path)):
            current = Project.load(Path(path))
            _require(
                current.config == candidates[role].config
                and fingerprint([current.config, current.frozen()])
                == expected_frozen[role],
                "owner project changed before activation",
            )
    encoded = _bytes(config)
    if output.exists():
        _require(
            output.is_file()
            and output.read_bytes() == encoded
            and output
            not in (Path(candidate_path).resolve(), Path(fallback_path).resolve()),
            "activation output conflict",
        )
    else:
        _publish({output: encoded})
    return dict(
        decision=result["decision"],
        selected=result["selected"],
        activated=True,
        manifestHash=sha256(encoded).hexdigest(),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python3 -m ispopt.workflow evolve", description=__doc__
    )
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser(
        "propose",
        help="Replay verified development histories and write a new comparison project",
    )
    build.add_argument("project", type=Path)
    build.add_argument("output", type=Path)
    build.add_argument(
        "--source", action="append", nargs=2, metavar=("RUN", "SHA256"), required=True
    )
    run = commands.add_parser(
        "campaign", help="Run or resume the owner-authorized paired qualification plan"
    )
    run.add_argument("plan", type=Path)
    run.add_argument("workspace", type=Path)
    run.add_argument("--trust-local-adapter", action="store_true")
    cycle = commands.add_parser(
        "cycle",
        help="Revalidate histories, derive candidates and run a frozen campaign",
    )
    cycle.add_argument("plan", type=Path)
    cycle.add_argument("workspace", type=Path)
    cycle.add_argument("--trust-local-adapter", action="store_true")
    select = commands.add_parser(
        "activate", help="Verify a promotion matrix and export the selected project"
    )
    for name in ("matrix", "candidate", "fallback", "output"):
        select.add_argument(name, type=Path)
    select.add_argument(
        "--provider", required=True, choices=("local", "openai-compatible")
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "propose":
            result = propose(args.project, args.output, args.source)
        elif args.command == "cycle":
            from .cycle import run as run_cycle

            result = run_cycle(
                args.plan, args.workspace, trust=args.trust_local_adapter
            )
        elif args.command == "campaign":
            from .campaign import run as campaign

            result = campaign(args.plan, args.workspace, trust=args.trust_local_adapter)
        else:
            result = activate(
                args.matrix, args.candidate, args.fallback, args.output, args.provider
            )
    except (
        ValueError,
        OSError,
        TypeError,
        KeyError,
        RecursionError,
        OverflowError,
        VerificationError,
    ) as error:
        # Avoid exposing private paths, source fragments or provider configuration.
        print(
            json.dumps(
                {
                    "error": getattr(error, "code", "invalid_evolution_input"),
                    "action": args.command,
                }
            )
        )
        return 2
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return int(result.get("decision") in ("blocked", "rollback"))
