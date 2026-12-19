"""Run an owner-authorized paired qualification campaign without model access to its plan."""

import fcntl
from hashlib import sha256
import json
from pathlib import Path
import re

from ispopt.explore.decode import parse
from ispopt.explore.engine import atomic_write, fingerprint, read_json

from . import autonomous, promotion, research_lineage, strategy_comparison, verification
from .lead import policy_card
from .project import Project, assert_fields, digest, owner_file, protocol_hash

_ROLES = ("candidate", "fallback")
_MAX_EVALUATIONS = 96
_ACTIVATION_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\.json\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def _paired_plan(path, workspace, trust):
    source = path.read_bytes()
    plan = parse(source)
    assert_fields(
        plan,
        {"version", "provider", "evaluations", "activation"},
        optional={"isolation"},
    )
    isolation = plan.get("isolation", "sandbox")
    if (
        type(plan["version"]) is not int
        or plan["version"] != 1
        or plan["provider"] not in ("local", "openai-compatible")
        or isolation not in ("process", "sandbox")
        or type(plan["activation"]) is not str
        or not _ACTIVATION_NAME.fullmatch(plan["activation"])
        or type(plan["evaluations"]) is not list
        or not 1 <= len(plan["evaluations"]) <= _MAX_EVALUATIONS
    ):
        raise ValueError("invalid qualification campaign plan")
    seen = {path}
    pairs, records, identities = [], [], {}
    for index, item in enumerate(plan["evaluations"], 1):
        assert_fields(item, set(_ROLES))
        manifests = {role: owner_file(path.parent, item[role]) for role in _ROLES}
        candidate, fallback = (manifests[role] for role in _ROLES)
        if (
            candidate == fallback
            or seen & {candidate, fallback}
            or candidate.parent != fallback.parent
        ):
            raise ValueError(
                "each pair needs two distinct unused manifests in the same owner directory"
            )
        if any(manifest.is_relative_to(workspace) for manifest in manifests.values()):
            raise ValueError("campaign workspace must not contain project manifests")
        seen.update(manifests.values())
        projects = {
            role: Project.load(manifest) for role, manifest in manifests.items()
        }
        common = {}
        records.append({})
        for role, project in projects.items():
            config = project.config
            if project.plugin and not trust:
                raise ValueError(
                    "qualification campaign requires explicit local-adapter trust"
                )
            if (
                config["mode"] != "comparison"
                or config.get("leadResearch", {}).get("version") != 2
            ):
                raise ValueError(
                    "campaign requires paired version-2 lead research projects"
                )
            if isolation != "sandbox" and config["intent"] != "smoke":
                raise ValueError("qualification runs require native sandbox isolation")
            assets = project.frozen()
            if config["intent"] == "exploration":
                ref = config["leadResearch"].get("library")
                if ref is not None:
                    lineage = ref.get("lineage")
                    if not research_lineage.complete(lineage):
                        raise ValueError("requires_complete_research_lineage")
                    if assets["original"] in lineage["originals"]:
                        raise ValueError("research_evaluation_overlap")
            common[role] = (
                {key: value for key, value in config.items() if key != "leadResearch"},
                strategy_comparison.research_conditions(
                    policy_card(config["leadResearch"])
                ),
                {
                    key: value
                    for key, value in assets.items()
                    if not key.startswith(("planner:", "core:", "lead:"))
                },
            )
            identity = autonomous.preview_identity(project, plan["provider"])
            if identities.setdefault(role, identity) != identity:
                raise ValueError(
                    "provider or research strategy changes between workpoints"
                )
            records[-1][role] = {
                "project": str(manifests[role]),
                "freeze": fingerprint([config, assets]),
                "slot": f"evaluation-{index:02}-{role}",
            }
        if common["candidate"] != common["fallback"]:
            raise ValueError(
                "comparison pair must share evaluator assets, budgets and settings"
            )
        pairs.append(manifests)
    if (
        identities["candidate"]["strategyHash"]
        == identities["fallback"]["strategyHash"]
    ):
        raise ValueError("campaign requires distinct candidate and fallback strategies")
    target = pairs[0]["candidate"].parent / plan["activation"]
    if target in seen or target.is_relative_to(workspace):
        raise ValueError("activation must name a separate owner manifest")
    freeze = {
        "version": 1,
        "planHash": sha256(source).hexdigest(),
        "isolation": isolation,
        "provider": plan["provider"],
        "identities": identities,
        "evaluations": records,
        "activation": str(target),
    }
    return freeze, pairs, target


def _prepare_slot(workspace, slot, project, freeze, trust):
    identifier = slot["slot"]
    run = workspace / identifier
    location = workspace / f"{identifier}-delivery"
    if run.is_symlink() or location.is_symlink():
        raise ValueError("campaign run and delivery paths must be ordinary directories")
    current = Project.load(project)
    sources = current.frozen()
    if fingerprint([current.config, sources]) != slot["freeze"]:
        raise ValueError("campaign evaluation project changed before the slot")
    card = autonomous.execute(
        run,
        project,
        freeze["provider"],
        trust,
        prepare_only=True,
        isolation=freeze["isolation"],
        require_pilot=current.config["intent"] == "exploration",
    )
    if card["protocolHash"] != protocol_hash(current.config, sources):
        raise ValueError("campaign prepared protocol differs from its authorized input")
    if current.config["intent"] == "exploration":
        profile = card.get("qualification") or {}
        if (
            profile.get("tier") != "real-isp"
            or profile.get("dataSplit") != "unseen-module"
        ):
            raise autonomous.Blocked("requires_unseen_real_module")
        if gap := research_lineage.qualification_gap(card):
            raise autonomous.Blocked(gap)
    return card


def _delivery(workspace, slot, project, freeze, trust):
    identifier = slot["slot"]
    run = workspace / identifier
    location = workspace / f"{identifier}-delivery"
    current = Project.load(project)
    if fingerprint([current.config, current.frozen()]) != slot["freeze"]:
        raise ValueError("campaign evaluation project changed before dispatch")
    result = autonomous.execute(
        run,
        project,
        freeze["provider"],
        trust,
        isolation=freeze["isolation"],
        require_pilot=current.config["intent"] == "exploration",
    )
    pinned = result.get("sha256sums_sha256")
    if (
        result.get("execution") != "delivered"
        or type(pinned) is not str
        or not _SHA256.fullmatch(pinned)
    ):
        raise ValueError("campaign slot did not deliver a pinned bundle")
    checked = verification.verify_delivery(location, expected_sha256=pinned)
    if not checked["passed"] or checked["trust"] != "external_digest_match":
        raise ValueError("campaign slot failed external digest verification")
    files, _ = verification._read_bundle(location, pinned)
    card = json.loads(files["task-card.json"])
    if fingerprint(card) != slot["taskCardHash"]:
        raise ValueError("campaign delivered task differs from the prepared grid")
    role = identifier.rsplit("-", 1)[-1]
    if {
        "strategyHash": card["identity"]["strategyHash"],
        "providerFingerprint": card["provider"]["fingerprint"],
    } != freeze["identities"][role]:
        raise ValueError("campaign delivery identity differs from the frozen plan")
    return {"path": location.name, "sha256": pinned}


def _check_prepared(card, ownership):
    """Bind each original asset and actual normalized graph to one evaluation family."""
    if card.get("intent") != "exploration":
        return None
    profile = card["qualification"]
    family, original, baseline = research_lineage.identities(card)
    owner = (profile["moduleId"], family)
    for source, value in (("original", original), ("baseline", baseline)):
        if not isinstance(value, str) or not _SHA256.fullmatch(value):
            raise autonomous.Blocked("requires_original_and_baseline_identity")
        if ownership.setdefault((source, value), owner) != owner:
            raise autonomous.Blocked("cross_family_original_or_baseline_reuse")
    if ownership.setdefault(("family", family), owner) != owner:
        raise autonomous.Blocked("module_identity_conflict")
    return strategy_comparison.stratum(card, profile)


def _blocked(error, slot):
    return {
        "decision": "blocked",
        "selected": None,
        "reason": error.code,
        "slot": slot,
        **({"missing": error.missing} if error.missing else {}),
        **(
            {"unrestricted_roles": error.unrestricted_roles}
            if error.unrestricted_roles
            else {}
        ),
    }


def _prepare_grid(workspace, state_path, state, pairs, trust):
    """Preflight every slot before any model sees an evaluation project."""
    freeze = state["freeze"]
    ownership = {}
    for manifests, pair in zip(pairs, freeze["evaluations"], strict=True):
        strata = []
        for role in _ROLES:
            spec = pair[role]
            slot = spec["slot"]
            if slot in state["deliveries"]:
                _check_receipt(workspace, slot, state["deliveries"][slot])
            if slot not in state["reserved"]:
                occupied = (workspace / slot, workspace / f"{slot}-delivery")
                if any(path.exists() or path.is_symlink() for path in occupied):
                    raise ValueError("campaign slot already belongs to another run")
                state["reserved"].append(slot)
                atomic_write(state_path, state)
            try:
                card = _prepare_slot(workspace, spec, manifests[role], freeze, trust)
                strata.append(_check_prepared(card, ownership))
                if len(set(strata)) != 1:
                    raise autonomous.Blocked("unmatched_workpoints_or_protocols")
            except autonomous.Blocked as error:
                return _blocked(error, slot)
            pin = fingerprint(card)
            if slot in state["prepared"]:
                if state["prepared"][slot] != pin:
                    raise ValueError("campaign prepared task changed before dispatch")
            else:
                state["prepared"][slot] = pin
                atomic_write(state_path, state)
    return None


def _check_receipt(workspace, slot, receipt):
    location = workspace / f"{slot}-delivery"
    run = workspace / slot
    checksum = location / "SHA256SUMS"
    if (
        receipt["path"] != location.name
        or not run.is_dir()
        or run.is_symlink()
        or not location.is_dir()
        or location.is_symlink()
        or not checksum.is_file()
        or checksum.is_symlink()
        or digest(checksum) != receipt["sha256"]
    ):
        raise ValueError("receipted campaign run or delivery is missing or changed")


def _activate(state, state_path, matrix_path, pairs, target, result):
    selected = result["selected"]
    if selected is None:
        if state.get("activation"):
            raise ValueError(
                "previously activated campaign evidence no longer qualifies"
            )
        return None
    role = "candidate" if result["decision"] == "promote" else "fallback"
    manifests = pairs[0]
    owner = {name: Project.load(manifest) for name, manifest in manifests.items()}
    for name, project in owner.items():
        if (
            fingerprint([project.config, project.frozen()])
            != state["freeze"]["evaluations"][0][name]["freeze"]
        ):
            raise ValueError("campaign activation inputs changed")
    expected = {
        "matrixHash": digest(matrix_path),
        "selected": selected,
        "manifestHash": fingerprint({**owner[role].config, "mode": "single"}),
    }
    activation = state.get("activation")
    if activation is None:
        if target.exists() or target.is_symlink():
            raise ValueError("activation manifest already exists")
        state["activation"] = expected
        atomic_write(state_path, state)
    elif activation != expected:
        raise ValueError("campaign activation changed")
    if not target.exists() and not target.is_symlink():
        from .evolution import activate

        activate(
            matrix_path,
            pairs[0]["candidate"],
            pairs[0]["fallback"],
            target,
            state["freeze"]["provider"],
            expected_frozen={
                name: state["freeze"]["evaluations"][0][name]["freeze"]
                for name in _ROLES
            },
        )
    if (
        target.is_symlink()
        or not target.is_file()
        or fingerprint(read_json(target)) != expected["manifestHash"]
    ):
        raise ValueError("activation manifest differs from the verified strategy")
    return {"path": str(target), "sha256": digest(target)}


def run(plan_path: Path, workspace: Path, *, trust=False) -> dict:
    """Run and resume fixed slots, then apply the existing verified promotion gate."""
    plan_path, workspace = Path(plan_path).resolve(), Path(workspace).absolute()
    if workspace.is_symlink():
        raise ValueError("campaign workspace must be an ordinary directory")
    workspace = workspace.resolve()
    freeze, pairs, target = _paired_plan(plan_path, workspace, trust)
    workspace.mkdir(parents=True, exist_ok=True, mode=0o700)
    state_path = workspace / "campaign.json"
    matrix_path = workspace / "matrix.json"
    lock = workspace / ".campaign.lock"
    if any(
        path.is_symlink() or path.exists() and not path.is_file()
        for path in (state_path, matrix_path, lock)
    ):
        raise ValueError("campaign metadata must be ordinary files")
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        if state_path.exists():
            state = read_json(state_path)
            assert_fields(
                state,
                {"freeze", "reserved", "prepared", "deliveries"},
                optional={"activation"},
            )
            if state["freeze"] != freeze:
                raise ValueError("campaign plan, inputs or provider identities changed")
            ordered = [
                pair[role]["slot"] for pair in freeze["evaluations"] for role in _ROLES
            ]
            reserved, prepared, delivered = (
                state["reserved"],
                state["prepared"],
                state["deliveries"],
            )
            if (
                type(reserved) is not list
                or type(prepared) is not dict
                or type(delivered) is not dict
                or reserved != ordered[: len(reserved)]
                or set(prepared) != set(reserved[: len(prepared)])
                or len(reserved) - len(prepared) not in (0, 1)
                or (delivered and len(prepared) != len(ordered))
                or set(delivered) != set(reserved[: len(delivered)])
            ):
                raise ValueError("campaign slot history changed")
        else:
            if any(path != lock for path in workspace.iterdir()):
                raise ValueError(
                    "new qualification campaign requires an empty workspace"
                )
            state = {"freeze": freeze, "reserved": [], "prepared": {}, "deliveries": {}}
        if "activation" not in state and (target.exists() or target.is_symlink()):
            raise ValueError("activation manifest already exists")
        if not state_path.exists():
            atomic_write(state_path, state)
        if blocked := _prepare_grid(workspace, state_path, state, pairs, trust):
            return blocked
        matrix = {
            "version": 2,
            **{
                role: {**freeze["identities"][role], "deliveries": []}
                for role in _ROLES
            },
        }
        digests = set()
        for manifests, pair in zip(pairs, freeze["evaluations"], strict=True):
            for role in _ROLES:
                slot = pair[role]["slot"]
                try:
                    evidence = _delivery(
                        workspace,
                        {**pair[role], "taskCardHash": state["prepared"][slot]},
                        manifests[role],
                        freeze,
                        trust,
                    )
                except autonomous.Blocked as error:
                    return _blocked(error, slot)
                if (
                    state["deliveries"].setdefault(slot, evidence) != evidence
                    or evidence["sha256"] in digests
                ):
                    raise ValueError("campaign delivery changed or was reused")
                digests.add(evidence["sha256"])
                atomic_write(state_path, state)
                matrix[role]["deliveries"].append(evidence)
        if matrix_path.exists():
            if read_json(matrix_path) != matrix:
                raise ValueError("campaign promotion matrix changed")
        else:
            atomic_write(matrix_path, matrix)
        result = promotion.promote(matrix_path)
        activation = _activate(state, state_path, matrix_path, pairs, target, result)
        return {
            **result,
            "matrix": str(matrix_path),
            "matrixSha256": digest(matrix_path),
            "activation": activation,
        }
