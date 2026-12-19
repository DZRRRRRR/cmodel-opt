"""Durable bounded exploration, with independent development and audit phases."""

from contextlib import contextmanager
from copy import deepcopy
import fcntl
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import re
import secrets
import tempfile

from .decode import RESPONSE_SCHEMA, decode, decode_batch, dump


VERSION = 1
PROVIDER_FAILURE_LIMIT = 3
MAX_ROUNDS = 20
MAX_BATCH = 8
MAX_HISTORY_CONTEXT = 12
MAX_PARENT_CONTEXT = 4


def without_research_metadata(value):
    """Remove private trace fields even inside adapter-specific source metadata."""
    if isinstance(value, dict):
        return {
            key: without_research_metadata(item)
            for key, item in value.items()
            if not isinstance(key, str)
            or re.sub("[^a-z0-9]", "", key.casefold())
            not in (
                "informationtrace",
                "informationcolumns",
                "informationstudy",
                "developmentinterventions",
            )
        }
    if isinstance(value, list):
        return [without_research_metadata(item) for item in value]
    return value


class EvaluationBlocked(ValueError):
    """The frozen evaluator or its inputs changed. No candidate can be judged."""


def fingerprint(value):
    return sha256(dump(value).encode()).hexdigest()


def commit_seed(value):
    return sha256(str(value).encode()).hexdigest()


def atomic_write(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as handle:
        try:
            json.dump(value, handle, indent=2, sort_keys=True, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(handle.name, path)
        finally:
            Path(handle.name).unlink(missing_ok=True)


def read_json(path):
    with path.open() as handle:
        return json.load(handle)


def error_text(error):
    return f"{type(error).__name__}: {str(error)[:300]}"


def check_evaluation(evaluation):
    if not isinstance(evaluation, dict):
        raise ValueError("adapter returned a non-object evaluation")
    for field in ("passes", "exact"):
        if type(evaluation.get(field)) is not bool:
            raise ValueError(f"adapter evaluation requires boolean {field}")
    cost = evaluation.get("cost")
    if type(cost) not in (float, int) or not isfinite(cost) or cost <= 0:
        raise ValueError("adapter evaluation requires a finite positive cost")
    error = evaluation.get("error")
    if not isinstance(error, dict):
        raise ValueError("adapter evaluation requires error metrics")
    for name in ("mae", "p99", "max"):
        value = error.get(name)
        if type(value) not in (float, int) or not isfinite(value) or value < 0:
            raise ValueError(f"adapter evaluation requires a finite nonnegative {name}")
    dump(evaluation)
    return evaluation


def rank(candidate):
    data = candidate["evaluation"]
    return data["cost"], data["error"]["mae"], candidate["id"]


def frontiers(state):
    eligible = [
        a
        for a in state["attempts"]
        if a["status"] == "scored" and a["evaluation"]["passes"]
    ]
    exact = sorted((a for a in eligible if a["evaluation"]["exact"]), key=rank)
    bounded = sorted((a for a in eligible if not a["evaluation"]["exact"]), key=rank)
    return {"exact": exact, "bounded": bounded}


def unique_earlier_graphs(state, round_number):
    parents = {"original": state["baseline"]["graph"]}
    parents.update(
        {
            a["id"]: a["graph"]
            for a in state["attempts"]
            if a["round"] < round_number and "graph" in a
        }
    )
    return parents


def graph_delta(before, after):
    if not isinstance(before.get("nodes"), list) or not isinstance(
        after.get("nodes"), list
    ):
        return {"changed": fingerprint(before) != fingerprint(after)}
    previous = {n["id"]: n for n in before["nodes"]}
    current = {n["id"]: n for n in after["nodes"]}
    changed = {}
    for name in sorted(previous.keys() & current.keys()):
        left, right = previous[name], current[name]
        fields = sorted(
            k for k in left.keys() | right.keys() if left.get(k) != right.get(k)
        )
        if fields:
            changed[name] = fields
    return {
        "added": sorted(current.keys() - previous.keys()),
        "removed": sorted(previous.keys() - current.keys()),
        "changed_nodes": changed,
        "output_changed": before.get("output") != after.get("output"),
    }


def summaries(evaluation):
    if not evaluation:
        return {}
    diagnostics = evaluation.get("diagnostics", {})
    small = {k: evaluation[k] for k in ("passes", "exact", "cost", "error")}
    by_gate = {}
    for row in diagnostics.get("quality_margins", []):
        gate = row["measure"]
        if gate not in by_gate or row["margin"] < by_gate[gate]["margin"]:
            by_gate[gate] = row
    smallest = sorted(by_gate.values(), key=lambda row: row["margin"])
    small["diagnostics"] = {
        "quality_failures": diagnostics.get("quality_failures", [])[:6],
        "quality_margins": smallest[:16],
        "resource_components": diagnostics.get("resource_components", {}),
        "counterexamples": diagnostics.get("counterexamples", [])[:2],
        "fixed_probes": {
            k: diagnostics.get("fixed_probes", {}).get(k)
            for k in (
                "interventions",
                "active_intervention_node",
                "max_error_positions",
            )
        },
        "node_signals": diagnostics.get("node_signals", [])[:8],
    }
    return small


def brief_row(row, include_graph=False):
    item = {
        k: v for k, v in row.items() if k not in ("graph", "proposal", "evaluation")
    }
    item.update(evaluation=summaries(row.get("evaluation")))
    if include_graph:
        item["graph"] = row["graph"]
    return item


class Engine:
    def __init__(self, directory, adapter, planner=None):
        self.directory = Path(directory).resolve()
        self.state_file = self.directory / "state.json"
        self.audit_file = self.directory / "audit.json"
        self.adapter = adapter
        self.planner = planner

    def init(self, rounds=3, batch=2, selection="exact-preferred"):
        if (
            type(rounds) is not int
            or type(batch) is not int
            or not (1 <= rounds <= MAX_ROUNDS and 1 <= batch <= MAX_BATCH)
        ):
            raise ValueError(f"rounds must be 1..{MAX_ROUNDS}, batch 1..{MAX_BATCH}")
        if selection not in ("cheapest", "exact-preferred"):
            raise ValueError("invalid selection policy")
        if self.directory.exists():
            raise ValueError("run directory already exists; choose a new path")
        identity = json.loads(dump(self.adapter.identity()))
        graph, evaluation = self.adapter.baseline()
        graph = self.adapter.normalize(graph)
        check_evaluation(evaluation)
        if not evaluation["passes"] or not evaluation["exact"]:
            raise ValueError("baseline must pass and reproduce the development oracle")
        seed = secrets.randbits(128)
        self.directory.mkdir(mode=0o700, parents=True)
        fd = os.open(
            self.directory / ".holdout.seed",
            os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            0o600,
        )
        with os.fdopen(fd, "w") as handle:
            handle.write(str(seed))
            handle.flush()
            os.fsync(handle.fileno())
        state = {
            "version": VERSION,
            "task": self.adapter.name,
            "identity": identity,
            "objective": {**self.adapter.objective, "selection": selection},
            "limits": {"rounds": rounds, "batch": batch},
            "rounds": [],
            "baseline": {
                "id": "original",
                "graph": graph,
                "hash": fingerprint(graph),
                "evaluation": evaluation,
                "status": "baseline",
                "category": "exact",
            },
            "holdout_commitment": commit_seed(seed),
            "attempts": [],
            "locked": None,
            "pending": None,
            "audit": None,
        }
        self.save(state)
        return self._status(state)

    @contextmanager
    def open(self, verify=True):
        if not self.state_file.is_file():
            raise ValueError("run has not been initialized")
        with (self.directory / ".writer.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = read_json(self.state_file)
            if state["version"] != VERSION or state["task"] != self.adapter.name:
                raise ValueError("run uses a different task or ledger version")
            if verify and state["identity"] != json.loads(
                dump(self.adapter.identity())
            ):
                raise EvaluationBlocked(
                    "run evaluator source or environment differs from its frozen identity"
                )
            yield state

    def save(self, state):
        atomic_write(self.state_file, state)

    def _status(self, state):
        pending = state["pending"]
        leaders = frontiers(state)
        budget = state["limits"]["rounds"] * state["limits"]["batch"]
        consumed = len(state["attempts"])
        return {
            "task": state["task"],
            "phase": (
                "audited"
                if state["audit"] and state["audit"]["status"] != "running"
                else "auditing"
                if state["audit"]
                else "locked"
                if state["locked"]
                else "evaluating"
                if pending and pending["response_received"]
                else "awaiting_proposal"
                if pending
                else "ready"
            ),
            "holdout_commitment": state["holdout_commitment"],
            "completed_rounds": len(state["rounds"]),
            "round_limit": state["limits"]["rounds"],
            "batch": state["limits"]["batch"],
            "attempted_slots": consumed,
            "remaining_slots": budget - consumed,
            "provider_errors": [] if pending is None else pending["provider_errors"],
            "baseline_cost": state["baseline"]["evaluation"]["cost"],
            "best": {
                lane: brief_row(rows[0]) if rows else None
                for lane, rows in leaders.items()
            },
            "locked": state["locked"],
            "audit": state["audit"],
        }

    def status(self):
        with self.open(verify=False) as state:
            return self._status(state)

    def _request(self, state):
        round_number = len(state["rounds"]) + 1
        slots = state["limits"]["batch"]
        leaders = frontiers(state)
        repairable = next(
            (
                a
                for a in reversed(state["attempts"])
                if "graph" in a and a["category"] in ("quality_failed", "error")
            ),
            None,
        )
        candidates = [*(rows[0] for rows in leaders.values() if rows), repairable]
        available = {
            a["id"]: a
            for a in state["attempts"]
            if "graph" in a and a["status"] != "reserved"
        }
        initial = [a for a in candidates if a is not None]
        context = {
            "task": state["task"],
            "objective": deepcopy(state["objective"]),
            "baseline": brief_row(state["baseline"], True),
            "history": [brief_row(a) for a in state["attempts"]],
            "parents": [brief_row(a, True) for a in initial],
            "round": round_number,
            "slots": slots,
            "remaining": {
                "rounds": state["limits"]["rounds"] - round_number + 1,
                "slots": (state["limits"]["rounds"] - round_number + 1) * slots,
            },
        }
        dev_context = context["objective"].get("development", {})
        dev_context.pop("seed", None)
        # Neutral and legacy manual adapters may also carry research data.
        # Only the research planner's separately projected baseline receives
        # the computed study. No public task description contains trace fields.
        context = without_research_metadata(context)
        if self.planner is None:
            from .planner import plan

            planner = plan
        else:
            planner = self.planner
        planner_context = deepcopy(context)
        planner_context["baseline"]["evaluation"] = deepcopy(
            state["baseline"]["evaluation"]
        )
        for row, original in zip(
            planner_context["history"], state["attempts"], strict=True
        ):
            if "evaluation" in original:
                row["evaluation"] = deepcopy(original["evaluation"])
        if not getattr(planner, "study_information", False):
            planner_context = without_research_metadata(planner_context)
        # Some strategies need to inspect the code of a measured failure BEFORE
        # recommending a repair. Resolve IDs against this group's earlier graphs
        # only. Keep full diagnostics in history, never in the transmitted parents.
        select = getattr(planner, "select_graphs", None)
        if callable(select):
            available_ids = [
                name
                for name, row in available.items()
                if row.get("round", round_number) < round_number
            ]
            requested = select(
                {**planner_context, "available_graph_ids": available_ids}
            )
            if not isinstance(requested, list) or any(
                not isinstance(name, str) or name not in available_ids
                for name in requested
            ):
                raise ValueError("planner requested an unavailable development graph")
            ids = list(dict.fromkeys(requested))[:MAX_PARENT_CONTEXT]
            planner_context["parents"] = [
                deepcopy(brief_row(available[name], True)) for name in ids
            ]
        proposal_plan = planner(planner_context)
        if not isinstance(proposal_plan, dict):
            raise ValueError("planner must return a JSON object")
        recommendations = proposal_plan.get("recommended_parents", [])
        if not isinstance(recommendations, list):
            raise ValueError("planner recommended_parents must be a list")
        ids = list(
            dict.fromkeys(
                [
                    *(
                        name
                        for name in recommendations
                        if isinstance(name, str) and name in available
                    ),
                    *(a["id"] for a in initial),
                ]
            )
        )
        context["parents"] = without_research_metadata(
            [brief_row(available[name], True) for name in ids[:MAX_PARENT_CONTEXT]]
        )
        keep = set(ids[:MAX_PARENT_CONTEXT])
        history = context["history"]
        context["history"] = [
            a for a in history[:-MAX_HISTORY_CONTEXT] if a["id"] in keep
        ] + history[-MAX_HISTORY_CONTEXT:]
        return {
            "context": context,
            "plan": proposal_plan,
            "slots": slots,
            "response_schema": RESPONSE_SCHEMA,
        }

    def _ask(self, state):
        if state["locked"]:
            raise ValueError("run is locked")
        if state["pending"] is not None:
            return state["pending"]
        if len(state["rounds"]) >= state["limits"]["rounds"]:
            raise ValueError("round budget exhausted; lock the run")
        request = self._request(state)
        pending = {
            "round": request["context"]["round"],
            "request": request,
            "response_received": False,
            "provider_errors": [],
        }
        state["pending"] = pending
        self.save(state)
        return pending

    def ask(self):
        with self.open() as state:
            pending = self._ask(state)
            if pending["response_received"]:
                raise ValueError(
                    "a response was accepted; resume without submitting again"
                )
            return pending["request"]

    def _reserve(self, state, value):
        pending = state["pending"]
        if not pending or pending["response_received"]:
            raise ValueError(
                "ask before tell; resume if a proposal was accepted already"
            )
        proposals = decode_batch(value, state["limits"]["batch"])
        for slot, (proposal, invalid) in enumerate(proposals, 1):
            result = {
                "id": f"c{len(state['attempts']) + 1:03}",
                "round": pending["round"],
                "slot": slot,
                "status": "reserved",
                "category": "reserved",
            }
            if invalid:
                result.update(status="invalid", category="invalid", reason=invalid)
            else:
                result["proposal"] = proposal
            state["attempts"].append(result)
        pending["response_received"] = True
        self.save(state)

    def _materialize(self, proposal, parent_graphs, row):
        """Decode and normalize once before a slot can be measured."""
        parent, hypothesis, graph = decode(proposal, parent_graphs)
        row.update(parent=parent, hypothesis=hypothesis)
        return parent, self.adapter.normalize(graph)

    def _evaluate(self, state, row):
        parent_graphs = unique_earlier_graphs(state, row["round"])
        try:
            parent, graph = self._materialize(row["proposal"], parent_graphs, row)
            digest = fingerprint(graph)
            row.update(
                hash=digest,
                graph=graph,
                graph_delta=graph_delta(parent_graphs[parent], graph),
            )
        except EvaluationBlocked:
            # Preserve the accepted batch and the durably reserved slot. A change
            # of frozen inputs is not a malformed model proposal.
            raise
        except (KeyError, TypeError, ValueError, RecursionError) as error:
            row.update(status="invalid", category="invalid", reason=error_text(error))
            return
        earlier = next(
            (
                a
                for a in state["attempts"]
                if a["id"] != row["id"]
                and a.get("hash") == digest
                and a["status"] != "reserved"
            ),
            None,
        )
        if digest == state["baseline"]["hash"] or earlier:
            row.update(
                status="duplicate",
                category="duplicate",
                duplicate_of=earlier["id"] if earlier else "original",
            )
            return
        try:
            data = check_evaluation(self.adapter.evaluate(graph))
            category = (
                ("exact" if data["exact"] else "bounded")
                if data["passes"]
                else "quality_failed"
            )
            row.update(status="scored", category=category, evaluation=data)
        except EvaluationBlocked:
            raise
        except Exception as error:
            row.update(status="error", category="error", reason=error_text(error))
            diagnose = getattr(self.adapter, "failure_guidance", None)
            if diagnose is not None:
                try:
                    guidance = diagnose(error, graph, row["graph_delta"])
                    if guidance:
                        dump(guidance)
                        row["failure_guidance"] = guidance
                except EvaluationBlocked:
                    raise
                except Exception as failure:
                    row["diagnostic_error"] = error_text(failure)

    def _finish(self, state):
        pending = state["pending"]
        if not pending or not pending["response_received"]:
            raise ValueError("no accepted round to evaluate")
        pair = [a for a in state["attempts"] if a["round"] == pending["round"]]
        if len(pair) != state["limits"]["batch"]:
            raise ValueError("round ledger has wrong slot count")
        for row in pair:
            if row["status"] != "reserved":
                continue
            self._evaluate(state, row)
            self.save(state)
        result = {
            "round": pending["round"],
            "attempts": [a["id"] for a in pair],
            "leaders": {
                lane: rows[0]["id"] if rows else None
                for lane, rows in frontiers(state).items()
            },
            "provider_errors": pending["provider_errors"],
            "plan": pending["request"]["plan"],
        }
        state["rounds"].append(result)
        state["pending"] = None
        self.save(state)
        return {**result, "attempts": [brief_row(a) for a in pair]}

    def tell(self, value):
        with self.open() as state:
            self._reserve(state, value)
            return self._finish(state)

    def resume(self):
        with self.open() as state:
            if state["pending"] and state["pending"]["response_received"]:
                return self._finish(state)
            return self._status(state)

    def run(self, provider, max_rounds=None):
        if max_rounds is not None and (type(max_rounds) is not int or max_rounds < 1):
            raise ValueError("max rounds must be positive")
        finished = []
        with self.open() as state:
            if state["locked"]:
                raise ValueError("run is locked")
            while len(state["rounds"]) < state["limits"]["rounds"] and (
                max_rounds is None or len(finished) < max_rounds
            ):
                pending = self._ask(state)
                if not pending["response_received"]:
                    if len(pending["provider_errors"]) >= PROVIDER_FAILURE_LIMIT:
                        return {
                            "rounds": finished,
                            "status": self._status(state),
                            "provider_error": "automatic attempt limit reached; use manual tell",
                        }
                    try:
                        proposal = provider.propose(deepcopy(pending["request"]))
                    except Exception as error:
                        message = error_text(error)
                        pending["provider_errors"].append(message)
                        self.save(state)
                        return {
                            "rounds": finished,
                            "status": self._status(state),
                            "provider_error": message,
                        }
                    self._reserve(state, proposal)
                finished.append(self._finish(state))
            return {"rounds": finished, "status": self._status(state)}

    def lock(self, early=False):
        with self.open() as state:
            if state["locked"]:
                return state["locked"]
            if state["pending"]:
                raise ValueError("finish the pending round before locking")
            if not early and len(state["rounds"]) != state["limits"]["rounds"]:
                raise ValueError("round budget remains; use --early to stop explicitly")
            leaders = frontiers(state)
            base = state["baseline"]
            floor = base["evaluation"]["cost"]
            exact = [
                row for row in leaders["exact"] if row["evaluation"]["cost"] < floor
            ]
            bounded = [
                row for row in leaders["bounded"] if row["evaluation"]["cost"] < floor
            ]
            policy = state["objective"]["selection"]
            compare_rows = (
                exact if exact and policy == "exact-preferred" else exact + bounded
            )
            chosen = min(compare_rows, key=rank) if compare_rows else base
            state["locked"] = {
                "id": chosen["id"],
                "hash": chosen["hash"],
                "cost": chosen["evaluation"]["cost"],
                "policy": policy,
                "require_exact": bool(
                    chosen is not base and exact and policy == "exact-preferred"
                ),
                "early": len(state["rounds"]) != state["limits"]["rounds"],
            }
            self.save(state)
            return state["locked"]

    def audit(self):
        with self.open() as state:
            locked = state["locked"]
            if locked is None:
                raise ValueError("lock the run before opening holdout")
            base = state["baseline"]["evaluation"]["cost"]
            if self.audit_file.exists():
                result = read_json(self.audit_file)
                if (
                    result["locked"] != locked
                    or result["seed_commitment"] != state["holdout_commitment"]
                ):
                    raise ValueError(
                        "audit artifact does not match the lock or seed commitment"
                    )
                if state["audit"] != result:
                    state["audit"] = result
                    self.save(state)
                return result
            if state["audit"] is not None:
                result = {
                    "status": "interrupted",
                    "locked": locked,
                    "retained": "original",
                    "retained_cost": base,
                    "fraction_savings": 0.0,
                    "seed_commitment": state["holdout_commitment"],
                    "reason": "audit attempt interrupted before its result was recorded",
                }
            else:
                chosen = next(
                    (a for a in state["attempts"] if a["id"] == locked["id"]),
                    state["baseline"],
                )
                if (
                    chosen["id"] != locked["id"]
                    or chosen["hash"] != locked["hash"]
                    or fingerprint(chosen["graph"]) != locked["hash"]
                ):
                    raise ValueError("locked graph hash changed")
                raw = (self.directory / ".holdout.seed").read_text()
                if commit_seed(raw) != state["holdout_commitment"]:
                    raise ValueError("holdout seed differs from the public commitment")
                state["audit"] = {"status": "running"}
                self.save(state)
                retained = "original"
                result = {
                    "status": "complete",
                    "locked": locked,
                    "seed_commitment": state["holdout_commitment"],
                    "decimal_seed": raw,
                }
                try:
                    graph = chosen["graph"] if chosen["id"] != "original" else None
                    data, pairs = self.adapter.audit(graph, int(raw))
                    check_evaluation(data)
                    result.update(evaluation=data, frame_pairs=pairs)
                    if data["cost"] != locked["cost"]:
                        result["reason"] = "locked and audit costs differ"
                    elif not data["passes"]:
                        result["reason"] = "holdout quality failed"
                    elif locked["require_exact"] and not data["exact"]:
                        result["reason"] = "locked exact track differs on holdout"
                    else:
                        retained = chosen["id"]
                except EvaluationBlocked:
                    # The one-shot audit was already marked running. A later
                    # recovery must classify the interruption without replaying it.
                    raise
                except Exception as error:
                    result.update(status="failed", reason=error_text(error))
                retained_cost = locked["cost"] if retained != "original" else base
                result.update(
                    retained=retained,
                    retained_cost=retained_cost,
                    fraction_savings=(base - retained_cost) / base,
                )
            atomic_write(self.audit_file, result)
            state["audit"] = result
            self.save(state)
            return result

    def graph(self, identity):
        with self.open(verify=False) as state:
            records = (state["baseline"], *state["attempts"])
            target = next(
                (row for row in records if row["id"] == identity and "graph" in row),
                None,
            )
            if target is None:
                raise ValueError("unknown candidate graph")
            if fingerprint(target["graph"]) != target["hash"]:
                raise ValueError("saved candidate graph hash changed")
            return target["graph"]

    def report(self):
        with self.open(verify=False) as state:
            return {
                **self._status(state),
                "objective": state["objective"],
                "baseline_evaluation": summaries(state["baseline"]["evaluation"]),
                "rounds": state["rounds"],
                "attempts": [brief_row(row) for row in state["attempts"]],
            }
