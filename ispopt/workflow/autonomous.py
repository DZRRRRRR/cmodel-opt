"""Prepare and execute a bounded frozen workflow without further prompts."""

import argparse
from base64 import b64decode, b64encode
from contextlib import contextmanager
from copy import deepcopy
import fcntl
import json
import os
from math import isfinite
from pathlib import Path
import secrets
from shutil import which
import sys
import tempfile
from time import monotonic

from ispopt.explore.decode import decode_batch
from ispopt.explore.engine import (
    EvaluationBlocked,
    PROVIDER_FAILURE_LIMIT,
    atomic_write,
    fingerprint,
    read_json,
)
from ispopt.explore.provider import OfflineProviderError, get_provider

from .runtime import (
    ManagedExperiment,
    EvidenceError,
    probe_observations,
    quality_limits,
    utc_now,
    validate_lineage,
)
from .project import (
    Project,
    STRATEGY_SOURCES,
    digest,
    lead_strategy_hash,
    protocol_hash,
    strategy_hash,
    strategy_implementation_hash,
)
from . import assurance
from .semantics import semantic_profile, validate_profile
from .worker import WorkerError

VERSION = 1
JOURNAL_REVISION = 3
FILES = frozenset(
    {
        "nodes.json",
        "summary.json",
        "report.md",
        "studio.html",
        "studio.json",
        "task-card.json",
        "task-card.md",
        "delivery.json",
    }
)
RUNTIME = (
    "autonomous.py",
    "guidance.py",
    "acceptance.py",
    "runtime.py",
    "worker.py",
    "learning.py",
    "hypothesis.py",
    "assurance.py",
    "model_context.py",
    "research.py",
    "prestudy.py",
    "study_evidence.py",
    "theory.py",
    "theory_check.py",
    "foundation.py",
    "oracle.py",
    "distinguish.py",
    "lead.py",
    "lead_evidence.py",
    "lab_probe.py",
    "lab_program.py",
    "lab_experiment.py",
    "science.py",
    "science_worker.py",
    "intervention.py",
    "development_panel.py",
    "attribution.py",
    "research_memory.py",
    "research_lineage.py",
    "research_depth.py",
    "strategy_replay.py",
    "investigation.py",
    "investigation_evidence.py",
    "research_agenda.py",
    "challenges.py",
    "../intcode.py",
    "inquiry.py",
    "factorial.py",
    "information.py",
    "state_codes.py",
    "contrasts.py",
    "parameter_flow.py",
    "source_math.py",
    "semantics.py",
    "provenance.py",
    "verification.py",
    "review.py",
    "promotion.py",
    "strategy_comparison.py",
    "area.py",
    "../studio/__main__.py",
    "../studio/data.py",
    "../studio/evolution.py",
    "../studio/review.py",
    "../studio/research.py",
    "../studio/web/index.html",
    "../studio/web/assets.json",
)
PHASES = {
    "locking": "lock",
    "locked": "audit",
    "auditing": "audit",
    "audited": "delivery",
}
GATE_KEYS = frozenset(
    {
        "mae",
        "p99",
        "max",
        "all_vs_original_mae",
        "pixel_vs_original_p99",
        "pixel_vs_original_max",
        "scene_vs_original_mae",
        "clean_scene_mae_regression",
        "static_region_mae_regression",
        "motion_region_mae_regression",
        "motion_ghost_regression",
        "read_noise_rmse_vs_input_ratio",
        "output_max_delta",
        "static_reference_min_response",
        "moving_patch_max_retention",
        "flash_max_response",
        "moving_patch_min_low_response",
        "coarse_intervention_min_changed_pixels",
    }
)


class Blocked(ValueError):
    def __init__(self, code, *, missing=None, unrestricted_roles=None):
        self.code = code
        self.missing = missing
        self.unrestricted_roles = unrestricted_roles
        super().__init__(code)


def _admit(card):
    readiness = assurance.readiness(card)
    if not readiness["ready"]:
        missing = [check["id"] for check in readiness["checks"] if not check["passed"]]
        raise Blocked(
            "pilot_requirements_unmet",
            missing=missing,
            unrestricted_roles=assurance.unrestricted_provider_roles(card),
        )


@contextmanager
def _exclusive(run):
    run.parent.mkdir(parents=True, exist_ok=True)
    with (run.parent / f".{run.name}.autonomy.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Blocked("already_running") from None
        yield


def _runtime(policy):
    from .worker import worker_identity

    base = Path(__file__).parent
    assets = read_json(base / "../studio/web/assets.json")
    names = [
        *RUNTIME,
        *(
            "../studio/web/" + item
            for kind in ("scripts", "styles")
            for item in assets[kind]
        ),
    ]
    if (base / "worker_entry.py").is_file():
        names.append("worker_entry.py")
    if any(not (base / name).is_file() for name in names):
        raise Blocked("runtime_incomplete")
    return {
        **{name: digest(base / name) for name in names},
        "workerIdentity": fingerprint(worker_identity(policy)),
        "pythonIdentity": fingerprint(
            [sys.version, digest(Path(sys.executable).resolve())]
        ),
    }


def _check_runtime(state):
    if _runtime(state["taskCard"]["executionPolicy"]) != state["runtime"]:
        raise Blocked("guidance_changed")


def _execution_policy(mode, timeout):
    if (
        mode not in ("process", "sandbox")
        or type(timeout) is not int
        or not 1 <= timeout <= 3600
    ):
        raise Blocked("invalid_execution_policy")
    return {"mode": mode, "timeoutSeconds": timeout}


def _frozen_identity(meta, first, runtime, research_card=None):
    # Keys in sources are engine-defined roles, never local asset names.
    sources = meta["sources"]
    implementation = strategy_implementation_hash(
        meta["config"], {**sources, **runtime}
    )
    bind_research = research_card is not None and all(
        "strategyFingerprint" in identity
        for identity in research_card["providers"].values()
    )
    return {
        "sources": {
            role: sources[role]
            for role in (
                "original",
                "iq",
                "train",
                "development",
                "holdout",
                "quality",
                "area_tool",
            )
        },
        "dependenciesHash": fingerprint(sources),
        "baselineHash": first["baseline"]["hash"],
        "baselineEvidenceHash": fingerprint(first["baseline"]),
        "objectiveHash": fingerprint(first["objective"]),
        "evaluatorHash": fingerprint(first["identity"]),
        "strategyHash": lead_strategy_hash(implementation, research_card)
        if bind_research
        else implementation,
        **({"strategyImplementationHash": implementation} if bind_research else {}),
        "workerHash": runtime["workerIdentity"],
        "holdoutCommitment": meta["commitment"],
    }


def _provider(kind, *, role=None, offline=False):
    if role is None:
        env = None
    else:
        if role not in ("lead", "reviewer"):
            raise ValueError("unknown research role")
        prefix = f"ISPOPT_{role.upper()}_"
        env = {
            "ISPOPT_" + k[len(prefix) :]: v
            for k, v in os.environ.items()
            if k.startswith(prefix)
        }
    try:
        provider = get_provider(kind, env=env, offline=offline or role is not None)
    except OfflineProviderError:
        raise Blocked("offline_provider_required") from None
    if kind == "local":
        # A trusted local command needs only its own role configuration. Keep any
        # other workflow endpoint keys or command lines out of its environment.
        other_roles = ("ISPOPT_LEAD_", "ISPOPT_REVIEWER_")
        if role or any(k.startswith(other_roles) for k in os.environ):
            provider.process_env = {
                k: v
                for k, v in os.environ.items()
                if not k.startswith("ISPOPT_")
                or (k.startswith(prefix) if role else not k.startswith(other_roles))
            }
        executable = which(provider.argv[0])
        if not executable:
            raise Blocked("provider_unavailable")
        executable = Path(executable).resolve()
        assets = {str(executable): digest(executable)}
        for index, arg in enumerate(provider.argv[1:], 1):
            path = Path(arg)
            if path.is_file():
                path = path.resolve()
                assets[str(path)] = digest(path)
            if arg == "-m" and index + 1 < len(provider.argv):
                name = provider.argv[index + 1].replace(".", "/")
                for entry in sys.path:
                    path = Path(entry) / f"{name}.py"
                    if path.is_file():
                        path = path.resolve()
                        assets[str(path)] = digest(path)
                        break
        identity = [provider.argv, str(Path.cwd()), assets, provider.timeout]
        if role:
            arguments = []
            for arg in provider.argv[1:]:
                path = Path(arg)
                if (file_digest := assets.get(str(path.resolve()))) is not None:
                    arguments.append(["file", file_digest])
                elif path.is_absolute() or path.is_dir():
                    arguments.append(["path"])
                else:
                    arguments.append(["argument", arg])
            strategy_identity = [
                kind,
                assets[str(executable)],
                arguments,
                sorted(assets.values()),
                provider.timeout,
            ]
        provider.argv = (str(executable), *provider.argv[1:])
    else:
        # Never persist credential material or raw endpoint configuration.
        identity = [provider.url, provider.model, provider.timeout]
        strategy_identity = [kind, *identity]
    return provider, {
        "kind": kind,
        "fingerprint": fingerprint(identity),
        **({"strategyFingerprint": fingerprint(strategy_identity)} if role else {}),
    }


def _role_identities(config):
    return {
        role: _provider(config[role], role=role)[1]
        for role in ("lead", "reviewer")
        if role in config
    }


def preview_identity(project: Project, provider_kind: str):
    """Resolve promotion identities without loading the adapter or sending a request."""
    lead = project.config.get("leadResearch")
    _, engineering = _provider(provider_kind, offline=lead is not None)
    folder = Path(__file__).parent
    sources = {
        **project.frozen(),
        **{key: digest(folder / key) for key in STRATEGY_SOURCES},
    }
    if lead is not None:
        sources.update(
            {
                f"research-provider:{role}": identity["strategyFingerprint"]
                for role, identity in _role_identities(lead).items()
            }
        )
    return {
        "strategyHash": strategy_hash(project.config, sources),
        "providerFingerprint": engineering["fingerprint"],
    }


def _research_card(config, identities=None):
    from .lead import policy_card
    from .lead_evidence import validate_policy

    data = policy_card(config)
    if identities is None:
        identities = _role_identities(config)
    if {k: v["kind"] for k, v in identities.items()} != data["providers"]:
        raise Blocked("task_card_changed")
    data["providers"] = identities
    validate_policy(data)
    return data


def _matf_profile(state):
    graph = state["baseline"]["graph"]
    objective = state["objective"]
    cost = objective["cost_model"]
    dev = objective["development"]
    motion = [
        {"level": node["level"], "t": node["t"]}
        for node in graph["nodes"]
        if node.get("id") == f"spatial_motion_{node.get('level')}"
        and type(node.get("t")) is int
    ]
    return {
        "kernelParameters": sorted(motion, key=lambda node: node["level"]),
        "allowedLevels": objective["graph"]["levels"],
        "resourceResolution": {"width": cost["width"], "height": cost["height"]},
        "development": {
            "sampleCount": len(dev["scenes"]) * dev["sequences_per_scene"] * 2,
            "unit": "frame_pairs",
        },
    }


def _task_card(run, manifest, identity, runtime, policy, role_identities=None):
    from .promotion import qualification_profile
    from .prestudy import policy_card
    from .foundation import policy_card as deep_policy

    config = manifest["config"]
    research_card = (
        _research_card(config["leadResearch"], role_identities)
        if "leadResearch" in config
        else None
    )
    group = manifest["groups"][0]["id"]
    first = read_json(run / "groups" / group / "state.json")
    objective = first["objective"]
    rules = {}
    for section in ("quality_limits", "quality_rules", "external_probe_limits"):
        values = objective.get(section)
        if isinstance(values, dict):
            rules.update(
                {
                    key: value
                    for key, value in values.items()
                    if key in GATE_KEYS
                    and type(value) in (int, float)
                    and isfinite(value)
                }
            )
    thresholds = quality_limits(objective)
    baseline = first["baseline"]
    controls = assurance.contract(objective)
    semantics = semantic_profile(baseline["graph"], objective, baseline["evaluation"])
    validate_profile(semantics)
    qualification = qualification_profile(objective)
    if "qualification" in objective and qualification is None:
        raise Blocked("invalid_qualification")
    model = objective.get("cost_model")
    probes = objective.get("external_probe_limits", {})
    unit = model.get("unit") if isinstance(model, dict) else None
    if unit not in ("matf_arch_llvm_schedule_proxy_v1", "weighted_llvm_ir_proxy"):
        unit = "adapter-cost-proxy"
    return {
        "version": VERSION,
        "protocolHash": manifest["protocol_hash"],
        "mode": config["mode"],
        "intent": config["intent"],
        "selection": config["selection"],
        **(
            {"prestudy": policy_card(config["prestudy"])}
            if "prestudy" in config
            else {}
        ),
        **(
            {"deepResearch": deep_policy(config["deepResearch"])}
            if "deepResearch" in config
            else {}
        ),
        **({"leadResearch": research_card} if research_card is not None else {}),
        "provider": identity,
        "identity": _frozen_identity(manifest, first, runtime, research_card),
        "qualification": qualification,
        "assurance": controls,
        **(
            {
                "fixedProbes": assurance.freeze_probes(
                    probes, probe_observations(baseline["evaluation"])
                )
            }
            if probes
            else {}
        ),
        "baselineChecks": assurance.development_checks(
            baseline["evaluation"], controls
        ),
        "semantics": semantics,
        "executionPolicy": policy,
        "budget": {
            **config["budget"],
            "totalSlots": config["budget"]["rounds"]
            * config["budget"]["batch"]
            * len(manifest["groups"]),
        },
        "groups": [
            {
                **row,
                "baselineCost": read_json(run / "groups" / row["id"] / "state.json")[
                    "baseline"
                ]["evaluation"]["cost"],
            }
            for row in manifest["groups"]
        ],
        "quality": {
            "thresholds": thresholds,
            "numericRules": [
                {"key": k, "value": v, "direction": "min" if "_min_" in k else "max"}
                for k, v in sorted(rules.items())
            ],
        },
        "costUnit": unit,
        "iq": {
            key: value
            for key, value in (
                objective["iq"].items() if isinstance(objective.get("iq"), dict) else ()
            )
            if key
            in ("black_level", "input_bits", "gain_numerator", "gain_denominator")
            and type(value) is int
        },
        "candidateScope": "matf-native-graph"
        if config["adapter"] == "matf-arch"
        else "adapter-native-graph",
        "interface": {"inputBits": 10, "outputBits": 10, "inputs": 2}
        if config["adapter"] == "matf-arch"
        else None,
        **(_matf_profile(first) if config["adapter"] == "matf-arch" else {}),
        "assets": {key: manifest["sources"][key] for key in ("iq", "quality")},
        "boundaries": {
            "modelMayReceiveCandidateSource": True,
            "development": "development-evidence",
            "holdout": "never-sent",
        },
        "rules": {
            "providerAttemptsPerRound": PROVIDER_FAILURE_LIMIT,
            "retention": "verify-or-original",
            "restart": "resume-frozen",
        },
    }


class Journal:
    def __init__(self, run, state):
        self.path = run / "autonomy.json"
        self.state = state

    def event(self, kind, phase, **details):
        events = self.state["events"]
        events.append(
            {
                "seq": len(events) + 1,
                "at": utc_now(),
                "kind": kind,
                "phase": phase,
                **details,
            }
        )
        atomic_write(self.path, self.state)

    def transition(self, execution, kind, phase, reason=None):
        self.state.update(execution=execution, reason=reason)
        self.event(kind, phase)


def _prepare(run, project_path, provider_kind, trust, delivery, policy, require_pilot):
    started = utc_now()
    if run.exists() or run.is_symlink():
        raise Blocked("run_conflict")
    if delivery.exists() or delivery.is_symlink():
        raise Blocked("delivery_conflict")
    lead_config = Project.load(Path(project_path)).config.get("leadResearch")
    _, identity = _provider(provider_kind, offline=lead_config is not None)
    roles = _role_identities(lead_config) if lead_config else None
    runtime = _runtime(policy)
    with tempfile.TemporaryDirectory(prefix=".autonomy-", dir=run.parent) as stage:
        staged = Path(stage) / "run"
        experiment = ManagedExperiment(staged, policy)
        experiment.init(project_path, trust_plugin=trust)
        meta = read_json(experiment.manifest)
        if (
            _runtime(policy) != runtime
            or _provider(provider_kind, offline=lead_config is not None)[1] != identity
        ):
            raise Blocked("provider_changed")
        if meta["config"].get("leadResearch") != lead_config or (
            roles is not None and roles != _role_identities(lead_config)
        ):
            raise Blocked("provider_changed")
        journal = Journal(
            staged,
            {
                "version": VERSION,
                "journalRevision": JOURNAL_REVISION,
                "protocolHash": meta["protocol_hash"],
                "provider": identity,
                "runtime": runtime,
                "deliveryId": secrets.token_hex(24),
                "runBinding": fingerprint(str(run)),
                "preparedFrom": started,
                "taskCard": _task_card(staged, meta, identity, runtime, policy, roles),
                "events": [],
                "pendingResponse": None,
            },
        )
        journal.state["freezeHash"] = _freeze_hash(journal.state)
        if require_pilot:
            _admit(journal.state["taskCard"])
        journal.transition("prepared", "prepared", "prepare")
        if run.exists() or run.is_symlink():
            raise Blocked("run_conflict")
        staged.rename(run)


def _freeze_hash(state):
    return fingerprint(
        {
            key: state[key]
            for key in (
                "deliveryId",
                "journalRevision",
                "provider",
                "preparedFrom",
                "protocolHash",
                "runBinding",
                "runtime",
                "taskCard",
                "version",
            )
        }
    )


def _validate_prepared(run, journal, project_path, provider_kind, delivery):
    state = journal.state
    metadata = read_json(run / "experiment.json")
    if (
        state.get("version") != VERSION
        or state["protocolHash"] != metadata["protocol_hash"]
        or state.get("runBinding") != fingerprint(str(run))
    ):
        raise Blocked("run_conflict")
    if provider_kind is not None and provider_kind != state["provider"]["kind"]:
        raise Blocked("provider_changed")
    identity = state["provider"]
    if (
        set(identity) != {"kind", "fingerprint"}
        or identity["kind"] not in ("local", "openai-compatible")
        or not isinstance(identity["fingerprint"], str)
        or len(identity["fingerprint"]) != 64
        or any(char not in "0123456789abcdef" for char in identity["fingerprint"])
    ):
        raise Blocked("run_conflict")
    if project_path is not None:
        project = Project.load(project_path)
        if (
            project.config != metadata["config"]
            or str(project.directory) != metadata["project_dir"]
        ):
            raise Blocked("run_conflict")
    if state.get("journalRevision") != JOURNAL_REVISION:
        if (
            state.get("journalRevision") in (None, 2)
            and metadata["phase"] == "audited"
            and _verify_delivery(delivery, journal)
        ):
            return metadata
        raise Blocked("unsupported_autonomy_journal")
    policy = state["taskCard"].get("executionPolicy", {})
    if (
        state.get("freezeHash") != _freeze_hash(state)
        or _execution_policy(policy.get("mode"), policy.get("timeoutSeconds")) != policy
    ):
        raise Blocked("task_card_changed")
    expected = _task_card(
        run,
        metadata,
        state["provider"],
        state["runtime"],
        policy,
        state["taskCard"].get("leadResearch", {}).get("providers"),
    )
    if fingerprint(expected) != fingerprint(state["taskCard"]):
        raise Blocked("task_card_changed")
    _verify_round_origins(run, journal, metadata)
    return metadata


def _cache_response(proposal):
    if isinstance(proposal, bytes):
        return {"bytes": b64encode(proposal).decode("ascii")}
    return {"json": proposal}


class GuidedProvider:
    def __init__(
        self, provider, journal, group, direct, prestudy=None, deep=None, lead=None
    ):
        self.provider = provider
        self.journal = journal
        self.group = group
        self.direct = direct
        self.prestudy = prestudy
        self.deep = deep
        self.lead = lead

    def _fresh_provider(self, role=None):
        state = self.journal.state
        try:
            expected = (
                state["taskCard"]["leadResearch"]["providers"][role]
                if role
                else state["provider"]
            )
            current, identity = _provider(
                expected["kind"],
                role=role,
                offline=self.lead is not None
                or "leadResearch" in state.get("taskCard", {}),
            )
        except Blocked:
            raise
        except (OSError, ValueError):
            raise Blocked("provider_unavailable") from None
        if identity != expected:
            raise Blocked("provider_changed")
        _check_runtime(state)
        return current

    def propose(self, request):
        state = self.journal.state
        round_number = request["context"]["round"]
        request_hash = fingerprint(request)
        cached = state.get("pendingResponse")
        if cached and cached["group"] == self.group and cached["round"] == round_number:
            if cached["requestHash"] != request_hash:
                raise Blocked("request_changed")
            payload = cached["payload"]
            return (
                b64decode(payload["bytes"]) if "bytes" in payload else payload["json"]
            )
        retry = 1 + sum(
            event["kind"] == "provider_attempt"
            and event.get("group") == self.group
            and event.get("round") == round_number
            for event in state["events"]
        )
        if retry > PROVIDER_FAILURE_LIMIT:
            raise Blocked("provider_retries_exhausted")
        sent = request
        if not self.direct:
            from .guidance import enrich_request

            sent = enrich_request(deepcopy(request))
            if self.lead:
                from .lead import guide

                try:
                    if not guide(
                        sent, self.lead, self.journal, self.group, self._fresh_provider
                    ):
                        raise Blocked("research_inconclusive")
                except Blocked:
                    raise
                except (
                    OSError,
                    KeyError,
                    ValueError,
                    TypeError,
                    IndexError,
                    RecursionError,
                    OverflowError,
                ):
                    raise Blocked("lead_research_changed") from None
            if self.deep:
                from .investigation import guide

                try:
                    guide(
                        sent, self.deep, self.journal, self.group, self._fresh_provider
                    )
                    if not sent["plan"]["investigation"]["selected"]:
                        raise Blocked("research_inconclusive")
                except Blocked:
                    raise
                except (
                    OSError,
                    KeyError,
                    ValueError,
                    TypeError,
                    IndexError,
                    RecursionError,
                    OverflowError,
                ):
                    raise Blocked("investigation_changed") from None
            if round_number == 1 and self.prestudy is not None:
                from .prestudy import guide

                try:
                    guide(
                        sent,
                        self.prestudy,
                        self.journal,
                        self.group,
                        self._fresh_provider,
                    )
                except Blocked:
                    raise
                except (
                    OSError,
                    KeyError,
                    ValueError,
                    TypeError,
                    RecursionError,
                    OverflowError,
                ):
                    raise Blocked("prestudy_changed") from None
        current = self._fresh_provider()
        details = {"group": self.group, "round": round_number, "retry": retry}
        self.journal.event(
            "provider_attempt",
            "search",
            **details,
            disposition="dispatching",
            plan=sent.get("plan"),
            requestHash=fingerprint(sent),
        )
        start = monotonic()
        try:
            proposal = current.propose(sent)
        except Exception:
            self.journal.event(
                "provider_result",
                "search",
                **details,
                disposition="transport_error",
                usage=getattr(current, "usage", {}),
                durationMs=round((monotonic() - start) * 1000),
            )
            raise
        state["pendingResponse"] = {
            "group": self.group,
            "round": round_number,
            "requestHash": request_hash,
            "payload": _cache_response(proposal),
        }
        self.journal.event(
            "provider_result",
            "search",
            **details,
            disposition="received",
            usage=getattr(current, "usage", {}),
            responseHash=fingerprint(decode_batch(proposal, request["slots"])),
            durationMs=round((monotonic() - start) * 1000),
        )
        return proposal


def _verify_round_origins(run, journal, metadata):
    state = journal.state
    events = state["events"]
    if "leadResearch" in state["taskCard"] or any(
        e["kind"] in ("lead_attempt", "lead_result") for e in events
    ):
        from .lead import verify_records as verify_lead

        try:
            verify_lead(run, state)
        except (
            OSError,
            KeyError,
            ValueError,
            TypeError,
            IndexError,
            RecursionError,
            OverflowError,
        ):
            raise Blocked("lead_research_changed") from None
    if "deepResearch" in state["taskCard"] or any(
        e["kind"] in ("investigation_attempt", "investigation_result") for e in events
    ):
        from .investigation import verify_records as verify_investigation

        try:
            if "deepResearch" not in state["taskCard"]:
                raise ValueError
            verify_investigation(run, state)
        except (
            OSError,
            KeyError,
            TypeError,
            ValueError,
            IndexError,
            RecursionError,
            OverflowError,
        ):
            raise Blocked("investigation_changed") from None
    if "prestudy" in state["taskCard"] or any(
        event["kind"] in ("prestudy_attempt", "prestudy_result") for event in events
    ):
        from .prestudy import verify_records

        try:
            verify_records(run, state)
        except (
            OSError,
            KeyError,
            TypeError,
            ValueError,
            RecursionError,
            OverflowError,
        ):
            raise Blocked("prestudy_changed") from None
    phases = {event["kind"] for event in events}
    if (
        metadata["phase"] != "search"
        and "locking" not in phases
        or metadata["phase"] in ("auditing", "audited")
        and "auditing" not in phases
    ):
        raise Blocked("external_round")
    if (
        metadata["protocol_hash"] != state["protocolHash"]
        or protocol_hash(metadata["config"], metadata["sources"])
        != state["protocolHash"]
    ):
        raise Blocked("run_conflict")
    if metadata["groups"] != [
        {k: v for k, v in row.items() if k != "baselineCost"}
        for row in state["taskCard"]["groups"]
    ]:
        raise Blocked("run_conflict")
    measurements = {
        (e["group"], e["candidate"]): e["evidenceHash"]
        for e in events
        if e["kind"] == "slot_measured"
    }
    seals = {
        (e["group"], e["round"]): e["evidenceHash"]
        for e in events
        if e["kind"] == "round_completed"
    }
    audited = {
        e["group"]: e["evidenceHash"] for e in events if e["kind"] == "audit_recorded"
    }
    received = {
        (event.get("group"), event.get("round")): event.get("responseHash")
        for event in journal.state["events"]
        if event["kind"] == "provider_result" and event.get("disposition") == "received"
    }
    for group in metadata["groups"]:
        key = group["id"]
        ledger = read_json(run / "groups" / key / "state.json")
        batch = metadata["config"]["budget"]["batch"]
        rounds = {}
        for row in ledger["attempts"]:
            rows = rounds.setdefault(row["round"], [])
            if row["slot"] != len(rows) + 1:
                raise Blocked("external_round")
            if "proposal" in row:
                rows.append((row["proposal"], None))
            elif row["status"] == "invalid" and row.get("reason"):
                rows.append((None, row["reason"]))
            else:
                raise Blocked("external_round")
        if any(
            len(rows) != batch or received.get((key, number)) != fingerprint(rows)
            for number, rows in rounds.items()
        ):
            raise Blocked("external_round")
        if (
            ledger["holdout_commitment"] != metadata["commitment"]
            or ledger["limits"]
            != {k: metadata["config"]["budget"][k] for k in ("rounds", "batch")}
            or _frozen_identity(
                metadata,
                ledger,
                state["runtime"],
                state["taskCard"].get("leadResearch"),
            )
            != state["taskCard"]["identity"]
        ):
            raise Blocked("group_identity_changed")
        for row in ledger["attempts"]:
            if "proposal" in row and row["status"] != "reserved":
                if measurements.get((key, row["id"])) != fingerprint(row):
                    raise Blocked("measurement_changed")
        for (group_id, number), seal in seals.items():
            if group_id == key and (
                number > len(ledger["rounds"])
                or _round_evidence(ledger, number) != seal
            ):
                raise Blocked("measurement_changed")
        audit_path = run / "groups" / key / "audit.json"
        begun = any(
            event["kind"] == "audit_group" and event["group"] == key for event in events
        )
        if (ledger.get("audit") is not None or audit_path.exists()) and (
            not begun or metadata["phase"] not in ("auditing", "audited")
        ):
            raise Blocked("audit_changed")
        if key in audited:
            if (
                fingerprint(ledger["audit"]) != audited[key]
                or not audit_path.is_file()
                or fingerprint(read_json(audit_path)) != audited[key]
            ):
                raise Blocked("audit_changed")
        elif metadata["phase"] == "audited":
            raise Blocked("audit_changed")
        try:
            validate_lineage(ledger)
        except (EvidenceError, KeyError, TypeError, ValueError):
            raise Blocked("lineage_changed") from None


def _round_evidence(ledger, number):
    return fingerprint(
        [
            ledger["rounds"][number - 1],
            [row for row in ledger["attempts"] if row["round"] == number],
        ]
    )


def _record_rounds(journal, status):
    state = journal.state
    completed = {
        (event["group"], event["round"])
        for event in state["events"]
        if event["kind"] == "round_completed"
    }
    for row in status["groups"]:
        for number in range(1, row["status"]["completed_rounds"] + 1):
            key = row["id"], number
            if key not in completed:
                pending = state.get("pendingResponse")
                if pending and (pending["group"], pending["round"]) == key:
                    state["pendingResponse"] = None
                ledger = read_json(
                    journal.path.parent / "groups" / key[0] / "state.json"
                )
                extra = {}
                if key[1] == 1 and "prestudy" in state["taskCard"]:
                    from .prestudy import declarations

                    extra["prestudyDeclarations"] = declarations(
                        journal.path.parent, state, key[0], ledger
                    )
                journal.event(
                    "round_completed",
                    "search",
                    group=key[0],
                    round=number,
                    evidenceHash=_round_evidence(ledger, number),
                    **extra,
                )


def _search(experiment, journal, provider, status, metadata):
    budget = metadata["config"]["budget"]["rounds"]
    while True:
        _verify_round_origins(experiment.directory, journal, metadata)
        _record_rounds(journal, status)
        if "leadResearch" in metadata["config"]:
            from .lead import reports as lead_reports

            for timeline in lead_reports(journal.state).values():
                if timeline and timeline[-1]["stop"] not in ("handoff", "in_progress"):
                    raise Blocked("research_inconclusive")
        if "deepResearch" in metadata["config"]:
            from .investigation import reports

            for timeline in reports(journal.state).values():
                if (
                    timeline
                    and timeline[-1]["stop"] != "in_progress"
                    and not timeline[-1]["selected"]
                ):
                    raise Blocked("research_inconclusive")
        group = min(status["groups"], key=lambda row: row["status"]["completed_rounds"])
        if group["status"]["completed_rounds"] >= budget:
            return
        wrapper = GuidedProvider(
            provider,
            journal,
            group["id"],
            group["strategy"] == "direct",
            metadata["config"].get("prestudy"),
            metadata["config"].get("deepResearch"),
            metadata["config"].get("leadResearch"),
        )
        for _ in range(PROVIDER_FAILURE_LIMIT):
            result = experiment.search("run", group["id"], wrapper, 1)
            if "provider_error" not in result:
                break
            for reason in (
                "provider_changed",
                "provider_unavailable",
                "offline_provider_required",
                "guidance_changed",
                "request_changed",
                "prestudy_changed",
                "investigation_changed",
                "lead_research_changed",
                "research_inconclusive",
            ):
                if result["provider_error"] == f"Blocked: {reason}":
                    raise Blocked(reason)
        else:
            raise Blocked("provider_retries_exhausted")
        status = experiment.status()


def _verify_delivery(path, journal):
    from .verification import verify_delivery

    try:
        result = verify_delivery(
            path, expected_sha256=journal.state.get("deliveryDigest")
        )
        return (
            result["valid"]
            and read_json(path / "delivery.json") == _delivery_identity(journal)
            and fingerprint(read_json(path / "task-card.json"))
            == fingerprint(journal.state["taskCard"])
        )
    except (OSError, ValueError):
        return False


def _delivery_identity(journal):
    current = journal.state.get("journalRevision") == JOURNAL_REVISION
    return {
        "version": 2 if current else 1,
        "id": journal.state["deliveryId"],
        "protocolHash": journal.state["protocolHash"],
        **({"runtimeHash": fingerprint(journal.state["runtime"])} if current else {}),
    }


def _write_delivery(experiment, journal, output):
    from ispopt.studio.__main__ import html_document, json_payload
    from ispopt.studio.data import _dataset, workflow_case
    from .review import export
    from .provenance import build_nodes

    if output.exists() or output.is_symlink():
        if not _verify_delivery(output, journal):
            raise Blocked("delivery_conflict")
        return
    with tempfile.TemporaryDirectory(prefix=".delivery-", dir=output.parent) as package:
        stage = Path(package) / "bundle"
        summary = experiment.report()
        export(summary, stage)
        delivered = {
            **journal.state,
            "execution": "delivered",
            "reason": None,
            "events": [
                *journal.state["events"],
                {
                    "seq": len(journal.state["events"]) + 1,
                    "kind": "delivered",
                    "at": utc_now(),
                    "phase": "delivery",
                },
            ],
        }
        telemetry = _dataset(
            [workflow_case(experiment.directory, 1, autonomy_record=delivered)]
        )
        card = journal.state["taskCard"]
        delivery = _delivery_identity(journal)
        evidence = build_nodes(
            experiment.directory,
            delivered,
            summary=summary,
            card=card,
            delivery=delivery,
            studio=telemetry,
        )
        telemetry["cases"][0]["evidence"] = evidence
        staged = {
            "nodes.json": json_payload(evidence) + "\n",
            "studio.json": json_payload(telemetry) + "\n",
            "studio.html": html_document(telemetry),
            "task-card.json": json.dumps(card, ensure_ascii=False, indent=2) + "\n",
            "task-card.md": _card_markdown(card),
            "delivery.json": json.dumps(_delivery_identity(journal)) + "\n",
        }
        for name, content in staged.items():
            (stage / name).write_text(content, encoding="utf-8")
        (stage / "SHA256SUMS").write_text(
            "".join(f"{digest(stage / name)}  {name}\n" for name in sorted(FILES)),
            encoding="ascii",
        )
        if not _verify_delivery(stage, journal):
            raise Blocked("delivery_invalid")
        if output.exists() or output.is_symlink():
            raise Blocked("delivery_conflict")
        # Persist the trusted digest *before* atomic publication, so even a crash
        # immediately after rename cannot turn an untrusted replacement into evidence.
        journal.state["deliveryDigest"] = digest(stage / "SHA256SUMS")
        journal.event("bundle_sealed", "delivery")
        stage.rename(output)


def _card_markdown(card):
    budget = card["budget"]
    rules = card["quality"]["numericRules"]
    lines = [
        "# Autonomous optimization task card",
        "",
        f"Protocol {card['protocolHash']}.",
        f"Provider {card['provider']['kind']} ({card['provider']['fingerprint']}).",
        *(
            [
                f"Research lead chooses actions, up to {card['leadResearch']['maxActionsPerRound']} per round.",
                *(
                    [
                        "Deep research requires preregistered competing experiments, a distinguishing measurement and a traceable selection before handoff."
                    ]
                    if card["leadResearch"].get("depth") == "deep"
                    else [
                        "The lead chooses the research sequence. A handoff requests an engineering test."
                    ]
                ),
                f"Paired development interventions enabled: {card['leadResearch'].get('developmentInterventions', False)}.",
                f"Approved brief SHA-256 {card['leadResearch']['briefHash']}. Development probe excerpts enabled: {card['leadResearch']['developmentProbes']}.",
                "Research and engineering providers use trusted local commands, loopback HTTP(S), or private IP literals over HTTPS.",
                *(
                    f"{role} — {identity['kind']} · {identity['fingerprint']}"
                    for role, identity in card["leadResearch"]["providers"].items()
                ),
            ]
            if "leadResearch" in card
            else []
        ),
        f"Selection policy {card['selection']}. Cost unit {card['costUnit']}.",
        f"Budget {budget['rounds']} rounds × {budget['batch']} slots per group. Total {budget['totalSlots']} slots.",
        *(
            [
                "Research precedes each candidate batch. Interpret the original, model its laws, challenge assumptions, and invent competing mechanisms.",
                f"Each group uses up to four foundation calls and {card['deepResearch']['maxStepsPerRound']} research steps per round. Research uses no engineering slots.",
                f"The approved behavior brief, projected source and prior development evidence are model-visible. Brief SHA-256 {card['deepResearch']['briefHash']}.",
            ]
            if "deepResearch" in card
            else []
        ),
        *(
            [
                f"Independent research adds at most 2 model calls per group ({2 * len(card['groups'])} total) before the first candidate batch.",
                f"The behavior call receives the approved brief and output limits. The critique sees the projected source. Brief SHA-256 {card['prestudy']['briefHash']}.",
            ]
            if "prestudy" in card
            else []
        ),
        f"IQ asset SHA-256 {card['assets']['iq']}. Quality asset SHA-256 {card['assets']['quality']}.",
        "",
        *[
            f"- {g['id']} · {g['strategy']} · baseline proxy {g['baselineCost']}"
            for g in card["groups"]
        ],
        "",
        "## Frozen numeric quality rules",
        "",
        *(
            [
                f"- {rule['key']} {'≥' if rule['direction'] == 'min' else '≤'} {rule['value']}"
                for rule in rules
            ]
            or ["Numeric rules are unavailable in the task record."]
        ),
        "",
        f"Candidate edit scope: {card['candidateScope']}. Preserve the frozen input/output contract and IQ.",
        *[f"- IQ {key}: {value}" for key, value in card["iq"].items()],
        *[
            f"- Frozen motion kernel L{node['level']} integer t = {node['t']}."
            for node in card.get("kernelParameters", ())
        ],
        *(
            [f"- Editable graph levels: {', '.join(map(str, card['allowedLevels']))}."]
            if "allowedLevels" in card
            else []
        ),
        *(
            [
                f"- Resource model raster: {card['resourceResolution']['width']} × {card['resourceResolution']['height']}."
                f" Development: {card['development']['sampleCount']} frame pairs."
            ]
            if "resourceResolution" in card
            else []
        ),
        *(
            ["Two 10-bit luma input frames and one 10-bit luma output."]
            if card["interface"]
            else []
        ),
        (
            "Prioritize cheaper sample-exact candidates, then quality-bounded candidates if no cheaper exact candidate exists."
            if card["selection"] == "exact-preferred"
            else "Choose the lowest-cost candidate meeting the frozen quality gates, considering both sample-exact and bounded candidates."
        ),
        "Search may disclose source embedded in the original and candidate graphs and development evidence to the selected provider. Independent holdout data and secrets are outside the model request.",
        "A group uses its frozen evaluation and selection rules for every slot. Transport is limited to three attempts per round, with no automatic provider switch.",
        "Independent acceptance is after lock. A failed or interrupted audit restores the original according to the workflow protocol.",
    ]
    if "executionPolicy" in card:
        policy, identity = card["executionPolicy"], card["identity"]
        lines.extend(
            [
                "",
                "## Execution and traceability",
                "",
                f"Evaluator isolation `{policy['mode']}`, timeout {policy['timeoutSeconds']} s per operation.",
                "Only transient development failures may be retried once. Independent acceptance has a single attempt.",
                "Process mode requires trusted local code. Sandbox mode requires an enforced OS backend.",
                f"Baseline graph SHA-256 `{identity['baselineHash']}`.",
                f"Strategy SHA-256 `{identity['strategyHash']}`.",
                f"Evaluator SHA-256 `{identity['evaluatorHash']}`.",
                "A sample-exact result concerns the measured inputs only. Physical area and RTL remain unverified.",
            ]
        )
        controls = card["assurance"]
        if controls:
            lines.extend(
                [
                    "",
                    "## Frozen regression and coverage gates",
                    "",
                    f"Development {controls['developmentSamples']} and independent acceptance "
                    f"{controls['holdoutSamples']} {controls['sampleUnit']}.",
                    f"Required regression cases {len(controls['regressions'])}. "
                    f"Structured design required {controls['requireDesign']}.",
                    f"Relative cost uncertainty limit {controls['maxRelativeCostUncertainty']}."
                    if controls["maxRelativeCostUncertainty"] is not None
                    else "No numerical uncertainty cap is configured.",
                ]
            )
        semantics = card["semantics"]
        readiness = assurance.readiness(card)
        lines.extend(
            [
                "",
                "## Software pilot admission",
                "",
                *[
                    f"- {'Met' if item['passed'] else 'Missing'} · {item['id']}"
                    for item in readiness["checks"]
                ],
            ]
        )
        lines.extend(
            [
                "",
                "## Baseline scope",
                "",
                f"Representation {semantics['representation']}. "
                f"Physical read evidence {semantics['reads']['physicalEvidence']}.",
                *[f"- {item}" for item in semantics["limitations"]],
            ]
        )
    return "\n".join(lines) + "\n"


def execute(
    run,
    project,
    provider_kind,
    trust,
    *,
    prepare_only=False,
    isolation=None,
    worker_timeout=None,
    require_pilot=False,
):
    if Path(run).is_symlink():
        raise Blocked("run_conflict")
    run = Path(run).resolve()
    delivery = run.with_name(run.name + "-delivery")
    with _exclusive(run):
        path = run / "autonomy.json"
        if not path.is_file():
            if run.exists() or run.is_symlink():
                raise Blocked("run_conflict")
            if project is None or provider_kind is None:
                raise Blocked("prepare_required")
            policy = _execution_policy(
                isolation or "process",
                180 if worker_timeout is None else worker_timeout,
            )
            _prepare(
                run, project, provider_kind, trust, delivery, policy, require_pilot
            )
        journal = Journal(run, read_json(path))
        metadata = _validate_prepared(run, journal, project, provider_kind, delivery)
        state = journal.state
        if require_pilot:
            _admit(state["taskCard"])
        policy = state["taskCard"].get("executionPolicy", {})
        if (isolation is not None and isolation != policy.get("mode")) or (
            worker_timeout is not None
            and worker_timeout != policy.get("timeoutSeconds")
        ):
            raise Blocked("execution_policy_changed")
        if prepare_only:
            return state["taskCard"]
        if delivery.exists() or delivery.is_symlink():
            if metadata["phase"] != "audited" or not _verify_delivery(
                delivery, journal
            ):
                raise Blocked("delivery_conflict")
            if state["execution"] != "delivered":
                state["deliveryDigest"] = digest(delivery / "SHA256SUMS")
                journal.transition("delivered", "delivered", "delivery")
            return {
                "execution": "delivered",
                "delivery": str(delivery),
                "sha256sums_sha256": digest(delivery / "SHA256SUMS"),
            }
        experiment = ManagedExperiment(run, policy, journal)
        phase = metadata["phase"]
        lead_config = metadata["config"].get("leadResearch")
        stage = PHASES.get(phase, "search")
        try:
            _check_runtime(state)
            if phase == "search" or lead_config is not None:
                try:
                    if lead_config is not None:
                        if (
                            _role_identities(lead_config)
                            != state["taskCard"]["leadResearch"]["providers"]
                        ):
                            raise Blocked("provider_changed")
                    provider, identity = _provider(
                        state["provider"]["kind"], offline=lead_config is not None
                    )
                except Blocked:
                    raise
                except (OSError, ValueError):
                    raise Blocked("provider_unavailable") from None
                if identity != state["provider"]:
                    raise Blocked("provider_changed")
            journal.transition("running", "started", stage)
            if phase == "search":
                _search(
                    experiment,
                    journal,
                    provider,
                    experiment.status(),
                    metadata,
                )
            if phase in ("search", "locking"):
                stage = "lock"
                _check_runtime(state)
                _verify_round_origins(run, journal, metadata)
                journal.event("locking", stage)
                experiment.lock()
                journal.event("locked", stage)
            if phase != "audited":
                stage = "audit"
                _check_runtime(state)
                _verify_round_origins(run, journal, read_json(experiment.manifest))
                journal.event("auditing", stage)
                experiment.audit()
            stage = "delivery"
            _check_runtime(state)
            _verify_round_origins(run, journal, read_json(experiment.manifest))
            # A pre-rename interruption can leave a seal but no public directory.
            # Rebuild exclusively from the already committed audit, never reopen it.
            state.pop("deliveryDigest", None)
            journal.event("delivering", stage)
            _write_delivery(experiment, journal, delivery)
            state["deliveryDigest"] = digest(delivery / "SHA256SUMS")
            journal.transition("delivered", "delivered", "delivery")
            return {
                "execution": "delivered",
                "delivery": str(delivery),
                "sha256sums_sha256": digest(delivery / "SHA256SUMS"),
            }
        except KeyboardInterrupt:
            journal.transition("blocked", "blocked", stage, "interrupted")
            raise Blocked("interrupted") from None
        except Blocked as error:
            journal.transition("blocked", "blocked", stage, error.code)
            raise
        except WorkerError as error:
            journal.transition("blocked", "blocked", stage, error.code)
            raise Blocked(error.code) from None
        except EvaluationBlocked:
            journal.transition("blocked", "blocked", stage, "frozen_inputs_changed")
            raise Blocked("frozen_inputs_changed") from None
        except Exception:
            journal.transition("blocked", "blocked", stage, "workflow_failed")
            raise Blocked("workflow_failed") from None


def main(command, argv):
    parser = argparse.ArgumentParser(
        prog=f"python3 -m ispopt.workflow {command}", description=__doc__
    )
    parser.add_argument("run", type=Path)
    parser.add_argument(
        "project", type=Path, nargs=None if command == "prepare" else "?"
    )
    parser.add_argument(
        "--provider",
        choices=("local", "openai-compatible"),
        required=command == "prepare",
    )
    parser.add_argument("--trust-local-adapter", action="store_true")
    parser.add_argument(
        "--require-pilot",
        action="store_true",
        help="refuse dispatch when the frozen software pilot gates are incomplete",
    )
    parser.add_argument(
        "--isolation",
        choices=("process", "sandbox"),
        help="freeze trusted subprocess or enforced sandbox at preparation",
    )
    parser.add_argument(
        "--worker-timeout",
        type=int,
        help="freeze wall time per evaluator operation in seconds (1..3600)",
    )
    if command == "prepare":
        parser.add_argument("--format", choices=("json", "markdown"), default="json")
    args = parser.parse_args(argv)
    try:
        result = execute(
            args.run,
            args.project,
            args.provider,
            args.trust_local_adapter,
            prepare_only=command == "prepare",
            isolation=args.isolation,
            worker_timeout=args.worker_timeout,
            require_pilot=args.require_pilot,
        )
    except (Blocked, WorkerError) as error:
        failure = {"execution": "blocked", "reason": error.code}
        if getattr(error, "missing", None):
            failure["missing"] = error.missing
        if getattr(error, "unrestricted_roles", None):
            failure["unrestricted_roles"] = error.unrestricted_roles
        print(json.dumps(failure), file=sys.stderr)
        return 2
    except EvaluationBlocked:
        print(
            json.dumps({"execution": "blocked", "reason": "frozen_inputs_changed"}),
            file=sys.stderr,
        )
        return 2
    except (OSError, ValueError, TypeError, KeyError, ImportError):
        print(
            json.dumps({"execution": "blocked", "reason": "preflight_failed"}),
            file=sys.stderr,
        )
        return 2
    if command == "prepare" and args.format == "markdown":
        print(_card_markdown(result), end="")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0
