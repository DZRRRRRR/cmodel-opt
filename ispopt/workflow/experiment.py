"""Run private Engine ledgers under one experiment-wide protocol."""

from contextlib import contextmanager
from copy import deepcopy
import fcntl
import os
from pathlib import Path
import secrets
import tempfile
from types import SimpleNamespace

from ispopt.explore.engine import (
    Engine,
    EvaluationBlocked,
    MAX_HISTORY_CONTEXT,
    MAX_PARENT_CONTEXT,
    atomic_write,
    commit_seed,
    fingerprint,
    read_json,
    without_research_metadata,
)

from .project import Project, planner


def _visible(row, *, graph=False):
    fields = ("id", "parent", "round", "slot", "status", "category", "duplicate_of")
    data = {key: row[key] for key in fields if key in row}
    if graph:
        data["graph"] = without_research_metadata(row["graph"])
    evaluation = row.get("evaluation", {})
    data["evaluation"] = {
        key: evaluation[key]
        for key in ("passes", "exact", "cost", "error")
        if key in evaluation
    }
    return data


class DirectEngine(Engine):
    """Apply the same neutral request to manual and provider-driven search."""

    def _request(self, state):
        request = super()._request(state)
        common = request["context"]
        # Select recent sources by submission order, independent of system-only
        # diagnostic signals and the system planner's repair/frontier selection.
        history = state["attempts"]
        parents = [row for row in history if "graph" in row][-MAX_PARENT_CONTEXT:]
        return {
            **request,
            "context": {
                **common,
                # Reusable operator cards are system guidance. The neutral
                # arm still sees the same executable objective and gates.
                "objective": {
                    k: v
                    for k, v in common["objective"].items()
                    if k not in ("operator_contracts", "information_columns")
                },
                "baseline": _visible(common["baseline"], graph=True),
                "parents": [_visible(row, graph=True) for row in parents],
                "history": [_visible(row) for row in history[-MAX_HISTORY_CONTEXT:]],
            },
        }


def research_request(request):
    """Keep the extension local to the research strategy, including manual ask."""
    from .inquiry import inquiry_schema

    schema = deepcopy(request["response_schema"])
    schema["candidate"]["inquiry"] = inquiry_schema()
    return {**request, "response_schema": schema}


def program_proposal(proposal):
    # Inquiry metadata has no executable meaning. The private ledger retains
    # the original declaration even if decoding the edits or compiling fails.
    if isinstance(proposal, dict) and "inquiry" in proposal:
        return {k: v for k, v in proposal.items() if k != "inquiry"}
    return proposal


class ResearchEngine(Engine):
    """Apply the same private-data projection for a manual research request."""

    def _request(self, state):
        from .model_context import model_state

        return research_request(super()._request(model_state(state, research=True)))

    def _materialize(self, proposal, parent_graphs, row):
        return super()._materialize(program_proposal(proposal), parent_graphs, row)


class CachedBaseline:
    def __init__(self, adapter):
        self.adapter = adapter
        self.original = adapter.baseline()

    def __getattr__(self, name):
        return getattr(self.adapter, name)

    def baseline(self):
        return deepcopy(self.original)


def _private_write(path, text):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())


def _public_phase(phase):
    return {"locking": "search", "auditing": "locked"}.get(phase, phase)


class Experiment:
    supports_prestudy = False

    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.manifest = self.directory / "experiment.json"

    def _load_adapter(self, project, *, trust_plugin):
        """Allow the autonomous runner to put the adapter in a bounded worker."""
        return project.load_adapter(trust_plugin=trust_plugin)

    def init(self, project_file, *, trust_plugin=False):
        self.directory.parent.mkdir(parents=True, exist_ok=True)
        # Serialize concurrent initialization without ever deleting a preexisting run.
        lock = self.directory.parent / f".{self.directory.name}.prepare.lock"
        with lock.open("a") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX)
            if self.directory.exists():
                raise ValueError("experiment directory already exists")
            return self._init(project_file, trust_plugin)

    def _init(self, project_file, trust_plugin):
        project = Project.load(project_file)
        if {
            "prestudy",
            "deepResearch",
            "leadResearch",
        } & project.config.keys() and not self.supports_prestudy:
            feature = next(
                key
                for key in ("prestudy", "deepResearch", "leadResearch")
                if key in project.config
            )
            raise ValueError(f"{feature} requires workflow prepare/auto")
        hashes = project.frozen()
        groups = project.groups()
        plans = {group["strategy"]: planner(group["strategy"]) for group in groups}
        adapter = CachedBaseline(self._load_adapter(project, trust_plugin=trust_plugin))
        seed = str(secrets.randbits(128))
        commitment = commit_seed(seed)
        config = project.config
        metadata = {
            "version": 1,
            "phase": "search",
            "project_dir": str(project.directory),
            "config": config,
            "sources": hashes,
            "groups": groups,
            "commitment": commitment,
            "task": adapter.name,
            "protocol_hash": fingerprint({"config": config, "sources": hashes}),
        }
        with tempfile.TemporaryDirectory(
            prefix=".workflow-", dir=self.directory.parent
        ) as temp:
            staged = Path(temp) / "run"
            staged.mkdir(mode=0o700)
            _private_write(staged / ".holdout.seed", seed)
            for group in groups:
                group_dir = staged / "groups" / group["id"]
                engine = Engine(group_dir, adapter, plans[group["strategy"]])
                engine.init(
                    project.budget["rounds"],
                    project.budget["batch"],
                    config["selection"],
                )
                with engine.open() as state:
                    state["holdout_commitment"] = commitment
                    (group_dir / ".holdout.seed").unlink()
                    engine.save(state)
            if project.frozen() != hashes:
                raise EvaluationBlocked("project inputs changed during initialization")
            atomic_write(staged / "experiment.json", metadata)
            if self.directory.exists():
                raise ValueError("experiment directory already exists")
            staged.rename(self.directory)
        return self.status()

    @contextmanager
    def _open(self):
        if not self.manifest.is_file():
            raise ValueError("experiment has not been initialized")
        with (self.directory / ".workflow.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            metadata = read_json(self.manifest)
            if metadata.get("version") != 1:
                raise ValueError("unsupported workflow ledger version")
            yield metadata

    def _private_engines(self, metadata):
        try:
            project = Project(metadata["config"], Path(metadata["project_dir"]))
            actual = project.frozen()
        except (OSError, ValueError) as error:
            raise EvaluationBlocked("frozen project inputs are unavailable") from error
        if actual != metadata["sources"]:
            raise EvaluationBlocked(
                "frozen project assets, adapter or strategy changed; initialize a fresh experiment"
            )
        if project.groups() != metadata["groups"]:
            raise ValueError("group configuration does not match the project")
        if (
            fingerprint({"config": project.config, "sources": metadata["sources"]})
            != metadata["protocol_hash"]
        ):
            raise ValueError("protocol identity changed")
        adapter = self._load_adapter(project, trust_plugin=True)
        return {
            group["id"]: self._engine(group, adapter) for group in metadata["groups"]
        }

    def _engine(self, group, adapter, *, readonly=False):
        group_dir = self.directory / "groups" / group["id"]
        if readonly:
            return Engine(group_dir, adapter)
        plan = planner(group["strategy"])
        cls = {"direct": DirectEngine, "research": ResearchEngine}.get(
            group["strategy"], Engine
        )
        return cls(group_dir, adapter, plan)

    def _group(self, metadata, identity):
        groups = metadata["groups"]
        if identity is None:
            if len(groups) != 1:
                raise ValueError(
                    "select --group from " + ", ".join(group["id"] for group in groups)
                )
            return groups[0]
        for group in groups:
            if group["id"] == identity:
                return group
        raise ValueError("unknown group; use status to list groups")

    def _check_state(self, metadata, state):
        budget = metadata["config"]["budget"]
        if (
            state["holdout_commitment"] != metadata["commitment"]
            or state["limits"] != {key: budget[key] for key in ("rounds", "batch")}
            or state["objective"].get("selection") != metadata["config"]["selection"]
        ):
            raise ValueError("group ledger does not match the frozen experiment")

    def search(self, command, group_id, *args):
        with self._open() as metadata:
            if metadata["phase"] != "search":
                raise ValueError("experiment is closed to search")
            group = self._group(metadata, group_id)
            engine = self._private_engines(metadata)[group["id"]]
            with engine.open() as state:
                self._check_state(metadata, state)
                if state["locked"] or state["audit"] is not None:
                    raise ValueError("group was changed outside the workflow")
                if (engine.directory / ".holdout.seed").exists():
                    raise ValueError("unexpected holdout seed in a search directory")
            result = getattr(engine, command)(*args)
            if group["strategy"] != "direct":
                return result
            if command == "tell" or (command == "resume" and "attempts" in result):
                return _neutral_round(result)
            if command == "run":
                return {
                    **result,
                    "status": _neutral_status(result["status"]),
                    "rounds": [_neutral_round(item) for item in result["rounds"]],
                }
            if command == "resume":
                return _neutral_status(result)
            return result

    def _check_complete(self, metadata, engine, *, locked=False):
        with engine.open() as state:
            self._check_state(metadata, state)
            budget = state["limits"]
            expected = [
                (number, slot, f"c{(number - 1) * budget['batch'] + slot:03}")
                for number in range(1, budget["rounds"] + 1)
                for slot in range(1, budget["batch"] + 1)
            ]
            actual = [
                (row["round"], row["slot"], row["id"]) for row in state["attempts"]
            ]
            if (
                state["pending"] is not None
                or len(state["rounds"]) != budget["rounds"]
                or actual != expected
            ):
                raise ValueError(
                    "all groups must complete the frozen budget before lock or audit"
                )
            if locked and not state["locked"]:
                raise ValueError("every group must be locked before opening holdout")
            if state["locked"] and state["locked"].get("early"):
                raise ValueError("early locks are not valid in the workflow")
            if not locked and state["audit"] is not None:
                raise ValueError("unexpected audit before the workflow lock")

    def lock(self):
        with self._open() as metadata:
            if metadata["phase"] in ("locked", "auditing", "audited"):
                return self._status(metadata)
            engines = self._private_engines(metadata)
            for engine in engines.values():
                self._check_complete(metadata, engine)
            metadata["phase"] = "locking"
            atomic_write(self.manifest, metadata)
            for engine in engines.values():
                engine.lock()
            metadata["phase"] = "locked"
            atomic_write(self.manifest, metadata)
            return self._status(metadata)

    def audit(self):
        with self._open() as metadata:
            if metadata["phase"] == "audited":
                return self._status(metadata)
            if metadata["phase"] not in ("locked", "auditing"):
                raise ValueError("lock every group before opening holdout")
            engines = self._private_engines(metadata)
            for engine in engines.values():
                self._check_complete(metadata, engine, locked=True)
            seed = (self.directory / ".holdout.seed").read_text()
            if commit_seed(seed) != metadata["commitment"]:
                raise ValueError(
                    "experiment holdout seed does not match its commitment"
                )
            metadata["phase"] = "auditing"
            atomic_write(self.manifest, metadata)
            for engine in engines.values():
                child_seed = engine.directory / ".holdout.seed"
                # Only a post-lock auditor can leave a staged seed after interruption.
                child_seed.unlink(missing_ok=True)
                try:
                    _private_write(child_seed, seed)
                    engine.audit()
                finally:
                    child_seed.unlink(missing_ok=True)
            metadata["phase"] = "audited"
            atomic_write(self.manifest, metadata)
            return self._status(metadata)

    def _group_entries(self, metadata, *, detailed):
        adapter = SimpleNamespace(name=metadata["task"])
        entries = []
        for group in metadata["groups"]:
            engine = self._engine(group, adapter, readonly=True)
            if detailed:
                result = engine.report()
                # Cross-group summaries do not expose partial independent acceptance.
                if metadata["phase"] != "audited":
                    result["audit"] = None
                if group["strategy"] == "direct" and metadata["phase"] in (
                    "search",
                    "locking",
                ):
                    result["attempts"] = [_visible(row) for row in result["attempts"]]
                    result["baseline_evaluation"] = _visible(
                        {"evaluation": result["baseline_evaluation"]}
                    )["evaluation"]
            else:
                raw = engine.status()
                fields = (
                    "phase",
                    "completed_rounds",
                    "attempted_slots",
                    "remaining_slots",
                    "baseline_cost",
                )
                result = {key: raw[key] for key in fields}
                result["locked"] = raw["locked"] is not None
                if metadata["phase"] in ("locked", "auditing"):
                    result["phase"] = "locked"
            entries.append({**group, ("report" if detailed else "status"): result})
        return entries

    def _status(self, metadata):
        return {
            "phase": metadata["phase"],
            "groups": self._group_entries(metadata, detailed=False),
        }

    def status(self):
        with self._open() as metadata:
            return self._status(metadata)

    def report(self):
        from .review import summarize

        with self._open() as metadata:
            config = metadata["config"]
            experiment = {
                key: config[key] for key in ("mode", "intent", "selection", "budget")
            }
            experiment.update(
                adapter="matf-arch" if config["adapter"] == "matf-arch" else "local",
                phase=_public_phase(metadata["phase"]),
                protocol_hash=metadata["protocol_hash"],
            )
            return summarize(experiment, self._group_entries(metadata, detailed=True))


def _neutral_round(result):
    return {
        "round": result["round"],
        "attempts": [_visible(row) for row in result["attempts"]],
        "provider_errors": len(result["provider_errors"]),
    }


def _neutral_status(result):
    fields = (
        "phase",
        "completed_rounds",
        "attempted_slots",
        "remaining_slots",
        "baseline_cost",
    )
    return {key: result[key] for key in fields}
