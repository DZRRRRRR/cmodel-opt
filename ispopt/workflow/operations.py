"""Create a smoke project and read public operational summaries."""

import argparse
from contextlib import ExitStack, contextmanager
from importlib.metadata import PackageNotFoundError, version
from itertools import combinations
import json
import os
from pathlib import Path
from shutil import which
import stat
import sys

from ispopt.explore.decode import parse
from ispopt.explore.engine import MAX_BATCH, MAX_ROUNDS, PROVIDER_FAILURE_LIMIT

from .project import ASSETS, MAX_REPEATS, ROOT, STRATEGIES, Project, _PLUGIN, owner_file


SMOKE_FILES = (
    "adapter.py",
    "original.c",
    "iq.json",
    "train.json",
    "dev.json",
    "holdout.py",
    "quality.json",
    "area.py",
    "fake_provider.py",
    "project.json",
)
CHECKLIST = """# 点核工作流接入模板

此目录是合成点核和预写提案的 smoke 夹具。需从包含 ispopt 的发行包或仓库根运行 CLI。
模板不含真实样本、私有留出种子或凭据。

1. 审阅 adapter.py 及其依赖，替换 original、IQ、训练、开发、留出、质量规则和面积工具。
2. 在 project.json 中声明适配器读取的本地依赖、预算和选择规则。开发用于反馈，留出由锁定后的验收独立使用。
3. 审阅提供方能接收的数据、工具链与质量门槛。真实探索项目将 intent 改为 exploration。
4. 用 doctor 检查；确认接入、预算、信任和数据边界后再执行 prepare 和 auto。

可按发行包 docs/operations.md 中的命令配置本目录的 fake_provider.py；
该本机提供方返回固定提案，只用于演示流程。
"""


class SnapshotError(ValueError):
    """A stable, sanitized code for an unavailable inspection snapshot."""


def scaffold(directory):
    source = ROOT / "examples/workflow"
    files = {}
    for name in SMOKE_FILES:
        path = source / name
        if path.resolve() != path or not path.is_file():
            raise ValueError("scaffold_source_invalid")
        files[name] = path.read_bytes()
    files["README.md"] = CHECKLIST.encode()
    # Publish the entry point only after all its project files and the checklist.
    files["project.json"] = files.pop("project.json")
    directory = Path(directory)
    directory.mkdir(mode=0o700)
    with _directory(directory) as target:
        for name, content in files.items():
            fd = os.open(
                name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=target,
            )
            with os.fdopen(fd, "wb") as handle:
                handle.write(content)
    return {"status": "created", "intent": "smoke", "manifest": "project.json"}


def _fixture_adapter(project):
    if not project.plugin or project.config["intent"] != "smoke":
        return False
    fixture = ROOT / "examples/workflow/adapter.py"
    return (
        fixture.is_file()
        and project.paths["adapter"].read_bytes() == fixture.read_bytes()
    )


def _manifest_file(manifest):
    path = Path(manifest).resolve(strict=True)
    if not path.is_file():
        raise ValueError("manifest must be a regular file")
    return path


def _role_name(role):
    if role.startswith("core:ispopt/"):
        name = role.removeprefix("core:ispopt/").removesuffix(".py").replace("/", ".")
        return f"core:{name}"
    return role


def _invalid_asset_roles(manifest):
    """Identify missing roles when Project.load cannot proceed."""
    try:
        path = _manifest_file(manifest)
        data = parse(path.read_bytes())
        assets = data.get("assets")
        if not isinstance(assets, dict):
            return []
    except (OSError, ValueError, AttributeError, RuntimeError):
        return []
    roles = {role: assets.get(role) for role in ASSETS}
    spec = data.get("adapter")
    if isinstance(spec, str) and (plugin := _PLUGIN.fullmatch(spec)):
        roles["adapter"] = plugin[1]
    deps = assets.get("dependencies")
    if isinstance(deps, list):
        roles.update({f"dependency-{index}": value for index, value in enumerate(deps)})
    missing = []
    for role, value in sorted(roles.items()):
        try:
            owner_file(path.parent, value)
        except (OSError, ValueError, RuntimeError):
            missing.append(role)
    return missing


def doctor(manifest, provider_kind=None, *, isolation="process", worker_timeout=180):
    """Static check. Never initialize the adapter or send a provider request."""
    report = {
        "status": "checked",
        "environment": {
            "platform": sys.platform,
            "python": ".".join(map(str, sys.version_info[:3])),
            "clangxxOnPath": bool(which("clang++")),
            "packages": {},
        },
        "project": None,
        "assets": {},
        "provider": {"kind": provider_kind, "state": "not_selected"},
        "worker": None,
        "blockers": [],
        "warnings": [],
        "prepareChecks": [],
    }

    def add(level, code, message, **details):
        report[level].append({"code": code, "message": message, **details})

    if sys.version_info < (3, 10) or sys.platform not in ("darwin", "linux"):
        add(
            "blockers",
            "unsupported_environment",
            "Use macOS or Linux with Python 3.10+.",
        )
    for package in ("numpy", "pycparser"):
        try:
            report["environment"]["packages"][package] = version(package)
        except PackageNotFoundError:
            report["environment"]["packages"][package] = None

    lead_config = None
    try:
        project = Project.load(_manifest_file(manifest))
    except (OSError, ValueError, TypeError, RecursionError, RuntimeError):
        add(
            "blockers",
            "invalid_project",
            "Project manifest or a required project file cannot be loaded under the workflow schema.",
        )
        for role in _invalid_asset_roles(manifest):
            add(
                "blockers",
                "asset_unavailable",
                "Required role must resolve to an existing project file.",
                role=role,
            )
    else:
        groups = project.groups()
        budget = project.budget
        report["project"] = {
            **project.public,
            "strategy": project.strategy,
            "groups": len(groups),
            "totalSlots": len(groups) * budget["rounds"] * budget["batch"],
            "declaredDependencies": sum(
                key.startswith("dependency-") for key in project.paths
            ),
            "requiresTrustLocalAdapter": bool(project.plugin),
        }
        if "prestudy" in project.config:
            from .prestudy import policy_card

            report["project"]["prestudy"] = {
                **policy_card(project.config["prestudy"]),
                "maxTotalCalls": 2 * len(groups),
            }
        if "leadResearch" in project.config:
            from .autonomous import _provider
            from .lead import policy_card

            lead_config = project.config["leadResearch"]
            research = report["project"]["leadResearch"] = policy_card(lead_config)
            identities = {}
            for role, kind in research["providers"].items():
                try:
                    _, identities[role] = _provider(kind, role=role)
                except (OSError, ValueError, TypeError, RecursionError) as error:
                    offline = (
                        getattr(error, "code", None) == "offline_provider_required"
                    )
                    add(
                        "blockers",
                        "offline_provider_required"
                        if offline
                        else "invalid_research_provider",
                        "Research providers must use trusted local commands, loopback HTTP(S), or private IP literals over HTTPS."
                        if offline
                        else "Configure the research role using its own environment namespace.",
                        role=role,
                    )
            if identities.keys() == research["providers"].keys():
                research["providers"] = identities
            if lead_config.get("developmentProbes"):
                add(
                    "prepareChecks",
                    "lead_probe_disclosure",
                    "Selected roles may see signal names, ranges, aggregate statistics and limited witnesses derived from the declared original development observations.",
                )
        if "deepResearch" in project.config:
            from .foundation import policy_card

            report["project"]["deepResearch"] = policy_card(
                project.config["deepResearch"]
            )
        try:
            hashes = project.frozen()
            fixture = _fixture_adapter(project)
        except (OSError, ValueError, RuntimeError):
            add(
                "blockers",
                "asset_identity_unavailable",
                "A project, planner or workflow source could not be fingerprinted.",
            )
        else:
            report["assets"] = {
                _role_name(role): {"sha256": identity}
                for role, identity in hashes.items()
            }
            for left, right in combinations(("train", "development", "holdout"), 2):
                if hashes[left] == hashes[right]:
                    add(
                        "warnings",
                        "split_identity_overlap",
                        "Split roles share a file identity. Review how disjoint samples are generated.",
                        roles=[left, right],
                    )
            if (fixture or not project.plugin) and not report["environment"][
                "clangxxOnPath"
            ]:
                add(
                    "blockers",
                    "clangxx_unavailable",
                    "The selected built-in evaluator or point fixture requires clang++ on PATH.",
                )
            for package in (
                ("pycparser",) if fixture else ("numpy",) if not project.plugin else ()
            ):
                if report["environment"]["packages"][package] is None:
                    add(
                        "blockers",
                        "python_dependency_unavailable",
                        "Install the workflow Python dependency.",
                        package=package,
                    )
        if project.config["intent"] == "smoke":
            add(
                "warnings",
                "smoke_intent",
                "This project is marked smoke. Its results are workflow evidence.",
            )
        if project.plugin:
            add(
                "prepareChecks",
                "local_adapter_trust",
                "Review adapter and declared dependencies before allowing --trust-local-adapter.",
            )
            add(
                "prepareChecks",
                "dependency_coverage",
                "Confirm all project-owned runtime dependencies are declared; imports are evaluated during prepare.",
            )
        add(
            "prepareChecks",
            "split_independence",
            "Confirm development and holdout sample independence, and keep holdout content and seed private.",
        )
        add(
            "prepareChecks",
            "baseline_checks",
            "Prepare checks the evaluator and baseline with the real toolchain and quality rules.",
        )

    from .worker import WorkerError, worker_identity

    try:
        worker = worker_identity({"mode": isolation, "timeoutSeconds": worker_timeout})
    except WorkerError as error:
        add(
            "blockers",
            error.code,
            "Selected evaluator worker or sandbox backend is not available under the static configuration.",
        )
    else:
        report["worker"] = {
            key: worker[key] for key in ("mode", "timeoutSeconds", "backend")
        }
        if isolation == "sandbox":
            if report["project"] and report["project"]["adapter"] == "matf-arch":
                add(
                    "blockers",
                    "sandbox_adapter_unsupported",
                    "The built-in MATF preset needs process isolation or a separately declared sandbox adapter.",
                )
            add(
                "prepareChecks",
                "sandbox_application",
                "Prepare tests whether the operating system can enforce the sandbox and stage the project assets.",
            )

    if provider_kind is not None:
        from .autonomous import _provider

        try:
            _, identity = _provider(provider_kind, offline=lead_config is not None)
        except (OSError, ValueError, TypeError, RecursionError) as error:
            offline = getattr(error, "code", None) == "offline_provider_required"
            report["provider"]["state"] = "invalid"
            add(
                "blockers",
                "offline_provider_required"
                if offline
                else "invalid_provider_configuration",
                "The engineering provider must use a trusted local command, loopback HTTP(S), or a private IP literal over HTTPS."
                if offline
                else "Check the selected provider environment variables, local executable or endpoint syntax.",
            )
        else:
            report["provider"].update(
                state="configured", fingerprint=identity["fingerprint"]
            )
            add(
                "prepareChecks",
                "provider_data_boundary",
                "Approve what the provider may receive. Live transport and model behavior are checked only when dispatching proposals.",
            )
    else:
        add(
            "prepareChecks",
            "provider_not_selected",
            "Select and configure a provider before prepare.",
        )
    if report["blockers"]:
        report["status"] = "blocked"
    return report


@contextmanager
def _directory(path, *, parent=None):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read_ledger(directory, name, observed, *, optional=False):
    try:
        fd = os.open(
            name,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=directory,
        )
    except FileNotFoundError:
        if not optional:
            raise
        observed.append((directory, name, None))
        return None
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise SnapshotError("unsafe_run_ledger")
        # The workflow replaces complete ledgers atomically. Compare file identities
        # again after the whole read, including an optional missing journal.
        observed.append((directory, name, _stamp(info)))
        value = json.load(handle)
        if not isinstance(value, dict):
            raise SnapshotError("invalid_run_ledger")
        return value


def _current_stamp(directory, name):
    try:
        return _stamp(os.stat(name, dir_fd=directory, follow_symlinks=False))
    except FileNotFoundError:
        return None


def _int(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise SnapshotError("invalid_run_ledger")
    return value


def _group_definitions(metadata):
    if type(metadata["version"]) is not int or metadata["version"] != 1:
        raise SnapshotError("unsupported_run_ledger")
    config = metadata["config"]
    budget = config["budget"]
    rounds = _int(budget["rounds"], 1, MAX_ROUNDS)
    batch = _int(budget["batch"], 1, MAX_BATCH)
    repeats = _int(budget["repeats"], 1, MAX_REPEATS)
    mode, strategy = config["mode"], config["strategy"]
    if mode not in ("single", "comparison") or strategy not in STRATEGIES:
        raise SnapshotError("invalid_run_ledger")
    arms = ("direct", "system") if mode == "comparison" else ("single",)
    groups = [
        {
            "id": f"{arm}-{repeat:02}",
            "arm": arm,
            "repeat": repeat,
            "strategy": "direct" if arm == "direct" else strategy,
        }
        for repeat in range(1, repeats + 1)
        for arm in arms
    ]
    if metadata["groups"] != groups:
        raise SnapshotError("invalid_run_groups")
    return groups, rounds, batch


def _group_progress(ledger, group, rounds, batch, phase):
    from .acceptance import classify_acceptance, ident, number

    if ledger["version"] != 1 or ledger["limits"] != {"rounds": rounds, "batch": batch}:
        raise SnapshotError("invalid_group_ledger")
    if not isinstance(ledger["rounds"], list) or not isinstance(
        ledger["attempts"], list
    ):
        raise SnapshotError("invalid_group_ledger")
    completed = _int(len(ledger["rounds"]), 0, rounds)
    consumed = _int(len(ledger["attempts"]), 0, rounds * batch)
    pending = ledger["pending"]
    result = {
        **group,
        "completedRounds": completed,
        "totalRounds": rounds,
        "attemptedSlots": consumed,
        "totalSlots": rounds * batch,
        "pending": None,
        "locked": ledger["locked"] is not None,
        "acceptance": "awaiting_lock" if phase in ("search", "locking") else "pending",
        "lockedCandidate": ident(ledger["locked"].get("id"))
        if ledger["locked"]
        else None,
        "retained": None,
        "retentionEvidence": None,
    }
    if pending is not None:
        if not isinstance(pending["provider_errors"], list):
            raise SnapshotError("invalid_group_ledger")
        round_number = _int(pending["round"], 1, rounds)
        if (
            round_number != completed + 1
            or type(pending["response_received"]) is not bool
        ):
            raise SnapshotError("invalid_group_ledger")
        result["pending"] = {
            "round": round_number,
            "stage": "evaluating"
            if pending["response_received"]
            else "awaiting_proposal",
            "providerFailures": len(pending["provider_errors"]),
        }
    expected_slots = (
        completed + bool(pending and pending["response_received"])
    ) * batch
    if consumed != expected_slots:
        raise SnapshotError("invalid_group_ledger")
    if phase == "audited":
        lock = ledger["locked"]
        audit = ledger["audit"]
        if not isinstance(lock, dict) or not isinstance(audit, dict):
            raise SnapshotError("invalid_group_ledger")
        baseline = number(ledger["baseline"]["evaluation"]["cost"])
        outcome, reason, _, effective = classify_acceptance(audit, lock, baseline)
        result.update(acceptance=outcome, acceptanceCode=reason)
        retained = ident(audit.get("retained"))
        if retained in ("original", ident(lock.get("id"))) and retained is not None:
            result["retained"] = retained
            result["retentionEvidence"] = (
                "classified" if effective is not None else "recorded"
            )
    return result


_BLOCK_CODES = frozenset(
    {
        "already_running",
        "delivery_conflict",
        "delivery_invalid",
        "external_round",
        "guidance_changed",
        "guidance_unavailable",
        "interrupted",
        "prepare_required",
        "preflight_failed",
        "provider_changed",
        "provider_retries_exhausted",
        "provider_unavailable",
        "offline_provider_required",
        "request_changed",
        "run_conflict",
        "task_card_changed",
        "unsupported_autonomy_journal",
        "workflow_failed",
        "audit_changed",
        "execution_policy_changed",
        "group_identity_changed",
        "invalid_execution_policy",
        "invalid_qualification",
        "lineage_changed",
        "measurement_changed",
        "runtime_incomplete",
        "sandbox_unavailable",
        "sandbox_path_overlap",
        "sandbox_holdout_alias",
        "sandbox_adapter_unsupported",
        "worker_unavailable",
        "worker_policy_invalid",
        "worker_timeout",
        "worker_crashed",
        "worker_protocol",
        "worker_setup",
        "worker_limit",
        "adapter_error",
        "adapter_trust_required",
        "sandbox_project_paths",
        "sandbox_project_unavailable",
        "sandbox_source_changed",
        "frozen_inputs_changed",
        "prestudy_changed",
        "investigation_changed",
        "lead_research_changed",
        "research_inconclusive",
    }
)


def _journal_progress(journal, metadata, groups):
    if journal is None:
        return None, None, None, None
    if (
        type(journal["version"]) is not int
        or journal["version"] != 1
        or journal["protocolHash"] != metadata["protocol_hash"]
        or journal.get("journalRevision") not in (None, 2, 3)
    ):
        raise SnapshotError("invalid_autonomy_journal")
    execution = journal["execution"]
    if execution not in ("prepared", "running", "blocked", "delivered"):
        raise SnapshotError("invalid_autonomy_journal")
    if execution == "delivered" and metadata["phase"] != "audited":
        raise SnapshotError("invalid_autonomy_journal")
    reason = journal.get("reason")
    blocker = None
    if execution == "blocked":
        blocker = (
            reason
            if isinstance(reason, str) and reason in _BLOCK_CODES
            else "recorded_blocker"
        )
    kind = journal["provider"]["kind"]
    if kind not in ("local", "openai-compatible"):
        raise SnapshotError("invalid_autonomy_journal")
    active = {
        (row["id"], row["pending"]["round"]): row["pending"]
        for row in groups
        if row["pending"] is not None
    }
    last_attempt = {}
    for event in journal["events"]:
        if event["kind"] not in ("provider_attempt", "provider_result"):
            continue
        key = event.get("group"), event.get("round")
        if key not in active:
            continue
        retry = _int(event["retry"], 1, PROVIDER_FAILURE_LIMIT)
        disposition = event.get("disposition")
        if disposition not in ("dispatching", "transport_error", "received"):
            continue
        last_attempt[key] = (retry, disposition)
    pending_response = journal.get("pendingResponse")
    for key, pending in active.items():
        retry, disposition = last_attempt.get(key, (0, None))
        pending["providerAttempts"] = retry
        if pending["stage"] != "evaluating":
            if pending_response and key == (
                pending_response["group"],
                pending_response["round"],
            ):
                pending["stage"] = "response_cached"
            elif disposition == "dispatching":
                pending["stage"] = "dispatch_recorded"
        pending["retryExhausted"] = (
            pending["stage"] == "awaiting_proposal"
            and retry == PROVIDER_FAILURE_LIMIT
            and disposition == "transport_error"
        )
    return (
        execution,
        blocker,
        kind,
        "recorded" if execution == "delivered" else "pending",
    )


def _journal_worker(journal):
    if journal is None:
        return None
    policy = journal.get("taskCard", {}).get("executionPolicy")
    if not policy:
        return None
    mode = policy.get("mode")
    if mode not in ("process", "sandbox"):
        raise SnapshotError("invalid_autonomy_journal")
    return {"mode": mode, "timeoutSeconds": _int(policy["timeoutSeconds"], 1, 3600)}


def _recovery(phase, execution, blocker, groups):
    if execution == "delivered":
        return "verify_delivery"
    if blocker == "research_inconclusive":
        return "inspect_research_no_candidate_dispatched"
    if blocker == "provider_retries_exhausted" or (
        execution is not None
        and any(row["pending"] and row["pending"]["retryExhausted"] for row in groups)
    ):
        return "retry_budget_spent"
    if blocker in (
        "external_round",
        "request_changed",
        "run_conflict",
        "task_card_changed",
        "unsupported_autonomy_journal",
        "audit_changed",
        "group_identity_changed",
        "lineage_changed",
        "measurement_changed",
        "prestudy_changed",
        "investigation_changed",
        "lead_research_changed",
    ):
        return "review_ledger_integrity"
    if blocker in (
        "guidance_changed",
        "provider_changed",
        "provider_unavailable",
        "offline_provider_required",
        "execution_policy_changed",
        "runtime_incomplete",
        "sandbox_unavailable",
        "sandbox_source_changed",
        "frozen_inputs_changed",
        "worker_unavailable",
    ):
        return "restore_frozen_configuration_then_auto"
    if blocker == "delivery_conflict":
        return "review_delivery_conflict_then_auto"
    if execution is not None:
        return "auto_after_current_writer_exits"
    if phase in ("locked", "auditing"):
        return "manual_audit"
    if phase == "audited":
        return "manual_export"
    if any(row["pending"] for row in groups):
        return "manual_resume_or_tell"
    if all(row["completedRounds"] == row["totalRounds"] for row in groups):
        return "manual_lock"
    return "manual_ask_or_run"


def _snapshot(run, root):
    with ExitStack() as stack:
        observed = []
        metadata = _read_ledger(root, "experiment.json", observed)
        journal = _read_ledger(root, "autonomy.json", observed, optional=True)
        definitions, rounds, batch = _group_definitions(metadata)
        phase = metadata["phase"]
        if phase not in ("search", "locking", "locked", "auditing", "audited"):
            raise SnapshotError("invalid_run_ledger")
        groups_fd = stack.enter_context(_directory("groups", parent=root))
        groups = []
        group_fds = []
        for group in definitions:
            key = group["id"]
            fd = stack.enter_context(_directory(key, parent=groups_fd))
            group_fds.append((key, fd))
            ledger = _read_ledger(fd, "state.json", observed)
            groups.append(_group_progress(ledger, group, rounds, batch, phase))
        if not all(_current_stamp(fd, name) == stamp for fd, name, stamp in observed):
            return None
        directories = [
            (None, run, root),
            (root, "groups", groups_fd),
            *((groups_fd, key, fd) for key, fd in group_fds),
        ]
        if not all(
            (_current_stamp(parent, name) or ())[:2] == _stamp(os.fstat(fd))[:2]
            for parent, name, fd in directories
        ):
            return None

    execution, blocker, provider, delivery = _journal_progress(
        journal, metadata, groups
    )
    if execution is None:
        for row in groups:
            if row["pending"]:
                row["pending"]["retryExhausted"] = (
                    row["pending"]["stage"] == "awaiting_proposal"
                    and row["pending"]["providerFailures"] >= PROVIDER_FAILURE_LIMIT
                )
    completed = sum(row["completedRounds"] for row in groups)
    attempted = sum(row["attemptedSlots"] for row in groups)
    if journal and "leadResearch" in metadata["config"]:
        from .lead import reports as lead_reports

        lab = lead_reports(journal)
        for row in groups:
            if row["id"] not in lab:
                continue
            row["leadResearch"] = [
                {
                    "round": r["round"],
                    "stop": r["stop"],
                    "actions": len(r["steps"]),
                    "selected": r["selected"],
                    "lastAction": r["steps"][-1]["action"],
                    "lastStatus": r["steps"][-1]["status"],
                }
                for r in lab[row["id"]]
            ]
    if journal and "deepResearch" in metadata["config"]:
        from .investigation import reports as investigations

        deep = investigations(journal)
        for row in groups:
            row["investigation"] = [
                {
                    "round": r["round"],
                    "stop": r["stop"],
                    "steps": len(r["steps"]),
                    "selected": r["selected"],
                }
                for r in deep[row["id"]]
            ]
    if journal and "prestudy" in metadata["config"]:
        from .prestudy import reports

        study = reports(journal)
        for row in groups:
            report = study[row["id"]]
            row["prestudy"] = {k: report[k] for k in ("status", "calls", "selected")}
    return {
        "status": "observed",
        "phase": phase,
        "execution": execution,
        "blocker": blocker,
        "provider": provider,
        "delivery": delivery,
        "worker": _journal_worker(journal),
        "progress": {
            "completedRounds": completed,
            "totalRounds": rounds * len(groups),
            "attemptedSlots": attempted,
            "totalSlots": rounds * batch * len(groups),
            "remainingSlots": rounds * batch * len(groups) - attempted,
        },
        "groups": groups,
        "recovery": _recovery(phase, execution, blocker, groups),
        "activity": "recorded_state_only",
    }


def inspect(run):
    """Read an optimistic snapshot without creating or taking a workflow lock."""
    run = Path(run).absolute()
    try:
        with _directory(run) as root:
            for _ in range(3):
                result = _snapshot(run, root)
                if result is not None:
                    return result
    except SnapshotError:
        raise
    except FileNotFoundError as error:
        raise SnapshotError("run_not_ready") from error
    except OSError as error:
        raise SnapshotError("run_ledger_unavailable") from error
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        RecursionError,
    ) as error:
        raise SnapshotError("invalid_run_ledger") from error
    raise SnapshotError("snapshot_changing")


def _markdown(report, command):
    if report.get("status") == "unavailable":
        return f"# Workflow inspection unavailable\n\n- Code: `{report['code']}`"
    if command == "doctor":
        lines = ["# Workflow preflight", "", f"Status: **{report['status']}**"]
        env = report["environment"]
        lines.append(
            f"- Environment: {env['platform']}, Python {env['python']}; clang++ on PATH: {env['clangxxOnPath']}"
        )
        lines.extend(
            f"- {package}: {installed or 'not detected'}"
            for package, installed in env["packages"].items()
        )
        project = report["project"]
        if project:
            lines.append(
                f"- Project: {project['intent']}, {project['adapter']}, {project['mode']}, {project['strategy']}"
            )
            budget = project["budget"]
            lines.append(
                f"- Budget: {project['groups']} groups × {budget['rounds']} rounds × {budget['batch']} slots = {project['totalSlots']} slots"
            )
            lines.append(f"- Declared dependencies: {project['declaredDependencies']}")
            if lead := project.get("leadResearch"):
                lines.append(
                    f"- Lead-directed research · {', '.join(lead['providers'])} · up to {lead['maxActionsPerRound']} actions per round · development probes {lead['developmentProbes']}"
                )
            if deep := project.get("deepResearch"):
                lines.append(
                    f"- Independent research uses four preparation calls and up to {deep['maxStepsPerRound']} mathematical research steps before each batch."
                )
            if study := project.get("prestudy"):
                lines.append(
                    f"- Behavior-first research adds up to {study['maxTotalCalls']} calls across all groups."
                )
        if worker := report["worker"]:
            lines.append(
                f"- Worker: {worker['mode']}, {worker['backend']}, {worker['timeoutSeconds']} seconds per operation"
            )
        provider = report["provider"]
        lines.append(
            f"- Provider: {provider['kind'] or 'unselected'}, {provider['state']}"
        )
        for key, title in (
            ("blockers", "Blockers"),
            ("warnings", "Warnings"),
            ("prepareChecks", "Confirm before prepare or dispatch"),
        ):
            if report[key]:
                lines.extend(("", f"## {title}", ""))
                for check in report[key]:
                    context = (
                        check.get("role")
                        or ", ".join(check.get("roles", ()))
                        or check.get("package")
                    )
                    detail = f" ({context})" if context else ""
                    lines.append(f"- `{check['code']}`{detail} {check['message']}")
        if report["assets"]:
            lines.extend(("", "## File identities", ""))
            lines.extend(
                f"- {role} — `{asset['sha256']}`"
                for role, asset in report["assets"].items()
            )
        return "\n".join(lines)
    progress = report["progress"]
    lines = [
        "# Workflow inspection",
        "",
        f"- Phase: {report['phase']}; execution: {report['execution'] or 'manual'}",
        f"- Progress: {progress['completedRounds']}/{progress['totalRounds']} rounds, {progress['attemptedSlots']}/{progress['totalSlots']} slots",
        f"- Blocker: {report['blocker'] or 'none recorded'}",
        f"- Delivery: {report['delivery'] or 'manual'}",
        f"- Recovery: `{report['recovery']}`",
        "- Activity reflects saved records. Confirm the current writer has exited before resuming.",
        "",
        "## Groups",
        "",
    ]
    for row in report["groups"]:
        lines.append(
            f"- {row['id']} — {row['completedRounds']}/{row['totalRounds']} rounds, "
            f"{row['attemptedSlots']}/{row['totalSlots']} slots; lock: "
            f"{'recorded' if row['locked'] else 'pending'}; acceptance: {row['acceptance']}; "
            f"retained: {row['retained'] or 'pending/uncertain'}"
        )
        if study := row.get("prestudy"):
            lines.append(
                f"  - Behavior-first research used {study['calls']} calls · {study['status']}"
            )
        for turn in row.get("leadResearch", []):
            lines.append(
                f"  - Lead research round {turn['round']} · {turn['actions']} actions · {turn['lastAction']} {turn['lastStatus']} · {turn['stop']} · selected {', '.join(turn['selected']) or 'none'}"
            )
        for deep in row.get("investigation", []):
            lines.append(
                f"  - Research round {deep['round']} · {deep['steps']} steps · {deep['stop']} · selected {', '.join(deep['selected']) or 'none'}"
            )
        if pending := row["pending"]:
            attempts = pending.get("providerAttempts", pending["providerFailures"])
            lines.append(
                f"  - Round {pending['round']}: `{pending['stage']}`; attempts: "
                f"{attempts}; retry budget spent: {pending['retryExhausted']}"
            )
    return "\n".join(lines)


def main(command, argv):
    descriptions = {
        "scaffold": "Create a private, editable point-kernel smoke template in a fresh directory.",
        "doctor": "Check a project and optional provider configuration without executing them.",
        "inspect": "Observe committed run progress without waiting for a workflow lock.",
    }
    parser = argparse.ArgumentParser(
        prog=f"python3 -m ispopt.workflow {command}",
        description=descriptions[command],
    )
    target = {"scaffold": "directory", "doctor": "project", "inspect": "run"}[command]
    parser.add_argument(target, type=Path)
    if command == "doctor":
        parser.add_argument("--provider", choices=("local", "openai-compatible"))
        parser.add_argument(
            "--isolation", choices=("process", "sandbox"), default="process"
        )
        parser.add_argument("--worker-timeout", type=int, default=180)
    if command != "scaffold":
        parser.add_argument("--format", choices=("json", "markdown"), default="json")
    args = parser.parse_args(argv)
    if command == "scaffold":
        try:
            result = scaffold(args.directory)
        except (OSError, ValueError, RuntimeError) as error:
            code = (
                "scaffold_exists"
                if isinstance(error, FileExistsError)
                else "scaffold_failed"
            )
            print(json.dumps({"status": "blocked", "code": code}), file=sys.stderr)
            return 2
    elif command == "doctor":
        result = doctor(
            args.project,
            args.provider,
            isolation=args.isolation,
            worker_timeout=args.worker_timeout,
        )
    else:
        try:
            result = inspect(args.run)
        except SnapshotError as error:
            result = {"status": "unavailable", "code": str(error)}
    if getattr(args, "format", "json") == "markdown":
        print(_markdown(result, command))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if result["status"] in ("blocked", "unavailable") else 0
