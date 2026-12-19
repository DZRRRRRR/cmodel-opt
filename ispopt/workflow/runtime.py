"""Write-side safeguards for managed runs. No trusted plugin runs in this process."""

from copy import deepcopy
from datetime import datetime, timezone
from math import isfinite
from time import monotonic

from ispopt.explore.engine import (
    Engine,
    check_evaluation,
    fingerprint,
    graph_delta,
    rank,
)
from .experiment import DirectEngine, Experiment, program_proposal, research_request
from .project import planner
from . import assurance
from .hypothesis import design_schema, validate_design, design_evidence
from .model_context import model_state

NUMBER_LIMIT = 2**53 - 1
LIMIT_NAMES = {
    "mae": "all_vs_original_mae",
    "p99": "pixel_vs_original_p99",
    "max": "pixel_vs_original_max",
}


def utc_now():
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def elapsed(start):
    return round((monotonic() - start) * 1000)


def _number(value):
    return (
        type(value) in (int, float) and abs(value) <= NUMBER_LIMIT and isfinite(value)
    )


class EvidenceError(ValueError):
    """A measurement cannot support the claim made by the evaluator."""


def quality_limits(objective):
    rules = {}
    for section in ("quality_limits", "quality_rules", "external_probe_limits"):
        data = objective.get(section, {})
        if isinstance(data, dict):
            for name, value in data.items():
                if name in LIMIT_NAMES or name in LIMIT_NAMES.values():
                    if not _number(value) or value < 0:
                        raise EvidenceError("invalid frozen error limit")
                    if name in rules and rules[name] != value:
                        raise EvidenceError("conflicting error limits")
                    rules[name] = value
    thresholds = {}
    for metric, alias in LIMIT_NAMES.items():
        if alias in rules and metric in rules and rules[alias] != rules[metric]:
            raise EvidenceError("ambiguous frozen error limit")
        if alias in rules or metric in rules:
            thresholds[metric] = rules.get(alias, rules.get(metric))
    return thresholds


def checked_measurement(data, objective):
    """Validate actual values before a candidate can be ranked or retained."""
    try:
        check_evaluation(data)
    except (ValueError, TypeError, OverflowError) as exc:
        raise EvidenceError("invalid evaluation") from exc
    errors = data["error"]
    if not all(_number(x) for x in (data["cost"], *(errors[k] for k in LIMIT_NAMES))):
        raise EvidenceError("measurement outside portable numeric range")
    if data["exact"] and any(errors[k] != 0 for k in LIMIT_NAMES):
        raise EvidenceError("nonzero error for sample-exact measurement")
    if data["passes"] and any(
        errors[k] > bound for k, bound in quality_limits(objective).items()
    ):
        raise EvidenceError("measurement conflicts with frozen quality threshold")
    diagnostics = data.get("diagnostics", {})
    if not isinstance(diagnostics, dict):
        raise EvidenceError("invalid diagnostics")
    components = diagnostics.get("resource_components", {})
    if not isinstance(components, dict) or any(
        not _number(value) or value < 0 for value in components.values()
    ):
        raise EvidenceError("invalid resource components")
    margins = diagnostics.get("quality_margins", [])
    if not isinstance(margins, list):
        raise EvidenceError("invalid quality margins")
    for item in margins:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("measure"), str)
            or not _number(item.get("margin"))
        ):
            raise EvidenceError("invalid quality margin")
        if data["passes"] and item["margin"] < 0:
            raise EvidenceError("negative margin recorded as passing")
    for key in ("quality_failures", "counterexamples", "node_signals"):
        if not isinstance(diagnostics.get(key, []), list):
            raise EvidenceError("invalid development diagnostic list")
    if diagnostics.get("quality_failures") and data["passes"]:
        raise EvidenceError("recorded quality failure marked as passing")
    # Validate optional probe shapes even when the task has no mandatory probe.
    observed = probe_observations(data)
    probes = objective.get("external_probe_limits", {})
    if not isinstance(probes, dict):
        raise EvidenceError("invalid probe contract")
    if probes:
        for name, limit in probes.items():
            if not isinstance(name, str) or name not in observed:
                raise EvidenceError("required probe result missing")
            direction = "min" if "_min_" in name else "max"
            try:
                assurance.check_probe_limit(assurance.probe_id(name), limit, direction)
            except ValueError as error:
                raise EvidenceError(str(error)) from error
            if data["passes"] and (
                observed[name] < limit if direction == "min" else observed[name] > limit
            ):
                raise EvidenceError("probe result conflicts with frozen limit")
    return data


def probe_observations(data):
    diagnostics = data.get("diagnostics", {})
    fixed = diagnostics.get("fixed_probes", {})
    if not isinstance(fixed, dict) or not isinstance(
        fixed.get("interventions", {}), dict
    ):
        raise EvidenceError("invalid probe observations")
    values = dict(fixed.get("interventions", {}))
    # This aggregate must come from per-image maxima. A self-asserted value in
    # the intervention table is not evidence of any image measurement.
    if "output_max_delta" in values or any(
        not isinstance(name, str) or not name for name in values
    ):
        raise EvidenceError("invalid probe intervention")
    images = fixed.get("image_probe_summary", {})
    if not isinstance(images, dict):
        raise EvidenceError("invalid image probe summary")
    if images:
        if any(
            not isinstance(item, dict)
            or not _number(item.get("max"))
            or item["max"] < 0
            for item in images.values()
        ):
            raise EvidenceError("invalid image probe summary")
        values["output_max_delta"] = max(item["max"] for item in images.values())
    try:
        assurance.check_probe_readings(
            {assurance.probe_id(name): value for name, value in values.items()}
        )
    except ValueError as error:
        raise EvidenceError(str(error)) from error
    return values


def graph_contract(graph, objective):
    """Verify common DAG semantics when the adapter uses the nodes/inputs dialect."""
    if not isinstance(graph, dict):
        raise EvidenceError("expected a normalized object")
    if "nodes" not in graph:
        return graph  # A task-native representation is validated by its adapter.
    nodes = graph["nodes"]
    if not isinstance(nodes, list) or not nodes:
        raise EvidenceError("a graph must contain nodes")
    contract = objective.get("graph", {})
    declared = contract.get("input_frames", []) if isinstance(contract, dict) else []
    if not isinstance(declared, list) or any(not isinstance(x, str) for x in declared):
        raise EvidenceError("invalid declared frame inputs")
    external = set(declared)
    if len(external) != len(declared) or "" in external:
        raise EvidenceError("ambiguous external input")
    seen = set()
    for node in nodes:
        if not isinstance(node, dict):
            raise EvidenceError("invalid graph node")
        key = node.get("id")
        if not isinstance(key, str) or not key or key in seen or key in external:
            raise EvidenceError("invalid or ambiguous node identity")
        if "bits" in node and (type(node["bits"]) is not int or node["bits"] < 1):
            raise EvidenceError("invalid integer width")
        inputs = node.get("inputs", [])
        if not isinstance(inputs, list):
            raise EvidenceError("invalid input ports")
        for port in inputs:
            if isinstance(port, str) or isinstance(port, dict) and "source" in port:
                source = port if isinstance(port, str) else port["source"]
                if not isinstance(source, str) or source not in seen | external:
                    raise EvidenceError("port must name an input or a preceding node")
            elif not isinstance(port, dict) or port.get("coord") not in (
                "pixels",
                "phase_x",
                "phase_y",
            ):
                raise EvidenceError("unknown port representation")
        seen.add(key)
    if "output" in graph and (
        not isinstance(graph["output"], str) or graph["output"] not in seen
    ):
        raise EvidenceError("undeclared graph output")
    return graph


def expected_lock(state):
    """Independent recomputation of the only admissible complete-budget lock."""
    base = state["baseline"]
    eligible = [
        r
        for r in state["attempts"]
        if r.get("status") == "scored"
        and r["evaluation"]["passes"]
        and r["evaluation"]["cost"] < base["evaluation"]["cost"]
    ]
    exact = [r for r in eligible if r["evaluation"]["exact"]]
    policy = state["objective"]["selection"]
    require_exact = policy == "exact-preferred" and bool(exact)
    chosen = min(exact if require_exact else eligible, key=rank, default=base)
    return {
        "id": chosen["id"],
        "hash": chosen["hash"],
        "cost": chosen["evaluation"]["cost"],
        "policy": policy,
        "require_exact": require_exact,
        "early": False,
    }


def validate_lineage(state):
    """Only the recorded earlier graph in this group can justify a parent edge."""
    base = state["baseline"]
    if base["id"] != "original" or base["hash"] != fingerprint(base["graph"]):
        raise EvidenceError("baseline identity mismatch")
    graph_contract(base["graph"], state["objective"])
    checked_measurement(base["evaluation"], state["objective"])
    if not base["evaluation"]["passes"] or not base["evaluation"]["exact"]:
        raise EvidenceError("baseline no longer reproduces reference")
    known = {"original": base}
    hashes = {}
    batch = state["limits"]["batch"]
    for index, row in enumerate(state["attempts"]):
        if (
            row["id"] != f"c{index + 1:03}"
            or type(row["round"]) is not int
            or type(row["slot"]) is not int
            or [row["round"], row["slot"]] != [index // batch + 1, index % batch + 1]
        ):
            raise EvidenceError("slot sequence changed")
        parent = row.get("parent")
        status = row["status"]
        if parent is not None and (
            parent not in known or known[parent].get("round", 0) >= row["round"]
        ):
            raise EvidenceError("parent is not an earlier available graph")
        if "graph" in row:
            graph = graph_contract(row["graph"], state["objective"])
            if (
                parent is None
                or row.get("hash") != fingerprint(graph)
                or row.get("graph_delta") != graph_delta(known[parent]["graph"], graph)
            ):
                raise EvidenceError("graph identity or parent delta changed")
            duplicate = hashes.get(
                row["hash"], "original" if row["hash"] == base["hash"] else row["id"]
            )
            hashes.setdefault(row["hash"], row["id"])
            if (duplicate != row["id"]) != (status == "duplicate") or (
                status == "duplicate" and row.get("duplicate_of") != duplicate
            ):
                raise EvidenceError("duplicate identity changed")
            known[row["id"]] = row
        elif status not in ("invalid", "reserved") or "hash" in row:
            raise EvidenceError("missing graph identity")
        if status == "scored":
            data = checked_measurement(row["evaluation"], state["objective"])
            category = (
                ("exact" if data["exact"] else "bounded")
                if data["passes"]
                else "quality_failed"
            )
            if row.get("category") != category:
                raise EvidenceError("score category mismatch")
        elif (
            "evaluation" in row
            or status not in ("invalid", "reserved", "duplicate", "error")
            or row["category"] != status
        ):
            raise EvidenceError("invalid candidate disposition")
    if state.get("locked") is not None and fingerprint(state["locked"]) != fingerprint(
        expected_lock(state)
    ):
        raise EvidenceError("lock is inconsistent with frozen selection")


class CheckedAdapter:
    """Keep worker faults separate from ordinary rejection and bad evidence."""

    def __init__(self, worker, policy, *, development_interventions=False):
        self.worker = worker
        self.policy = policy
        self.development_interventions = development_interventions
        self.name = worker.name
        self.objective = worker.objective
        self.controls = assurance.contract(self.objective)
        if self.controls is not None:
            self.objective = {
                **self.objective,
                "audit_sample_unit": self.controls["sampleUnit"],
            }
        self.checks = None
        self.activity = []

    def identity(self):
        return self.worker.identity()

    def baseline(self):
        def reproduce():
            graph, result = self.worker.baseline()
            self._check_development(result)
            graph = graph_contract(graph, self.objective)
            reading = checked_measurement(result, self.objective)
            if self.development_interventions:
                from . import development_panel

                try:
                    development_panel.validate(
                        reading.get("diagnostics", {}).get(
                            development_panel.DIAGNOSTIC
                        ),
                        graph=graph,
                    )
                except ValueError as error:
                    raise EvidenceError(
                        "invalid frozen development intervention panel"
                    ) from error
                if not reading["passes"] or not reading["exact"]:
                    raise EvidenceError(
                        "development intervention requires exact baseline"
                    )
            return graph, reading

        baseline = reproduce()
        if self.policy["mode"] == "sandbox":
            repeat = reproduce()

            # Timing and transient diagnostics are not part of numerical reproduction.
            def facts(record):
                graph, reading = record
                return fingerprint(
                    [
                        graph,
                        *(reading[k] for k in ("passes", "exact", "cost", "error")),
                        reading.get("diagnostics", {}).get("resource_components"),
                        assurance.development_checks(reading, self.controls),
                        probe_observations(reading),
                        assurance.gate_outcomes({"evaluation": reading}),
                        reading.get("diagnostics", {}).get("information_trace"),
                        reading.get("diagnostics", {}).get("development_interventions"),
                    ]
                )

            if facts(baseline) != facts(repeat):
                raise EvidenceError("baseline reproduction mismatch")
        return baseline

    def _check_development(self, result):
        try:
            self.checks = assurance.development_checks(result, self.controls)
            assurance.check_public(
                self.checks, self.controls, scored=True, passes=result["passes"]
            )
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise EvidenceError("development assurance mismatch") from error

    def _development(self, operation, graph):
        from .worker import WorkerError

        for attempt in (1, 2):
            started = monotonic()
            stage = {"operation": operation, "attempt": attempt, "startedAt": utc_now()}
            self.activity.append(stage)
            try:
                result = getattr(self.worker, operation)(graph)
                if operation == "normalize":
                    result = graph_contract(result, self.objective)
                else:
                    result = checked_measurement(result, self.objective)
                    self._check_development(result)
                stage["outcome"] = "completed"
                return result
            except WorkerError as exc:
                stage["outcome"] = (
                    "adapter_error" if exc.code == "adapter_error" else "infra_error"
                )
                if attempt == 2 or not exc.retryable:
                    raise
            except EvidenceError:
                stage["outcome"] = (
                    "invalid" if operation == "normalize" else "invalid_measurement"
                )
                raise
            finally:
                stage.update(endedAt=utc_now(), elapsedMs=elapsed(started))

    def normalize(self, graph):
        return self._development("normalize", graph)

    def evaluate(self, graph):
        return self._development("evaluate", graph)

    def failure_guidance(self, error, graph, delta):
        if self.activity and self.activity[-1].get("outcome") != "adapter_error":
            return None
        return self.worker.failure_guidance(error, graph, delta)

    def audit(self, graph, seed):
        # No retry here, including an infrastructure failure.
        result, samples = self.worker.audit(graph, seed)
        try:
            assurance.check_holdout(samples, self.controls)
        except ValueError as error:
            raise EvidenceError(str(error)) from error
        reading = checked_measurement(result, self.objective)
        diagnostics = reading.get("diagnostics", {})
        if "sample_set_hash" in diagnostics:
            identity = diagnostics["sample_set_hash"]
            if not isinstance(identity, str) or not assurance.valid_digest(identity):
                raise EvidenceError("invalid independent sample set identity")
        return reading, samples


class _Monitored:
    def _ask(self, state):
        pending = state.get("pending")
        if pending and not pending["response_received"]:
            if fingerprint(pending["request"]) != fingerprint(self._request(state)):
                raise EvidenceError("pending request changed before dispatch")
        return super()._ask(state)

    def _request(self, state):
        # Sanitize *before* the planner constructs any recommendations. Scrubbing
        # history afterwards alone leaves its copies of adapter errors exposed.
        projected = model_state(
            state, research=getattr(self.planner, "study_information", False)
        )
        result = super()._request(projected)
        objective = result["context"]["objective"]
        result["response_schema"] = deepcopy(result["response_schema"])
        candidate = result["response_schema"]["candidate"]
        candidate["design"] = design_schema()
        controls = self.adapter.controls
        if controls and controls["requireDesign"]:
            candidate["required"].append("design")
        candidate["design"]["description"] = (
            "Deltas are candidate minus actual parent, in proxy units. A true falsifier "
            "disproves the prediction. Use other for an unlisted mechanism."
        )
        if not isinstance(self, DirectEngine):
            from .semantics import semantic_context

            base = projected["baseline"]
            result["plan"]["semantic_context"] = semantic_context(
                base["graph"], objective, base["evaluation"]
            )
            if controls:
                result["plan"]["development_requirements"] = {
                    "regression_count": len(controls["regressions"]),
                    "max_relative_cost_uncertainty": controls[
                        "maxRelativeCostUncertainty"
                    ],
                }
        if getattr(self.planner, "study_information", False):
            return research_request(result)
        return result

    def _materialize(self, proposal, parent_graphs, row):
        controls = self.adapter.controls
        if getattr(self.planner, "study_information", False):
            proposal = program_proposal(proposal)
        if isinstance(proposal, dict) and "design" in proposal:
            candidate = {k: v for k, v in proposal.items() if k != "design"}
            parent, graph = super()._materialize(candidate, parent_graphs, row)
            validate_design(proposal["design"], parent_graphs[parent], graph)
            return parent, graph
        if controls and controls["requireDesign"]:
            raise EvidenceError("frozen task requires a structured design")
        return super()._materialize(proposal, parent_graphs, row)

    def _evaluate(self, state, row):
        started = monotonic()
        at = utc_now()
        self.adapter.activity = []
        self.adapter.checks = None
        super()._evaluate(state, row)
        earlier = [r for r in state["attempts"] if r["round"] < row["round"]]
        parents = {"original": state["baseline"], **{r["id"]: r for r in earlier}}
        row["designEvidence"] = design_evidence(row, parents.get(row.get("parent")))
        row["checks"] = self.adapter.checks
        row["historicalGates"] = assurance.historical_checks(
            earlier,
            row,
            state["objective"].get("external_probe_limits", {}).get("output_max_delta"),
        )
        row["measurement"] = {
            "startedAt": at,
            "endedAt": utc_now(),
            "elapsedMs": elapsed(started),
            "steps": self.adapter.activity,
        }
        self.journal.event(
            "slot_measured",
            "search",
            group=self.directory.name,
            candidate=row["id"],
            round=row["round"],
            evidenceHash=fingerprint(row),
        )

    def audit(self):
        self.journal.event("audit_group", "audit", group=self.directory.name)
        result = super().audit()
        # Never place the seed or evaluation in the supervisor journal.
        self.journal.event(
            "audit_recorded",
            "audit",
            group=self.directory.name,
            evidenceHash=fingerprint(result),
        )
        return result


class _Direct(_Monitored, DirectEngine):
    pass


class _Guided(_Monitored, Engine):
    pass


class ManagedExperiment(Experiment):
    supports_prestudy = True

    def __init__(self, directory, policy, journal=None):
        super().__init__(directory)
        self.policy = policy
        self.journal = journal

    def _load_adapter(self, project, *, trust_plugin):
        from .worker import WorkerAdapter

        adapter = WorkerAdapter(
            project,
            trust_plugin=trust_plugin,
            policy=self.policy,
            private_paths=(self.directory,),
        )
        return CheckedAdapter(
            adapter,
            self.policy,
            development_interventions=project.config.get("leadResearch", {}).get(
                "developmentInterventions", False
            ),
        )

    def _engine(self, group, adapter, *, readonly=False):
        if readonly:
            return super()._engine(group, adapter, readonly=True)
        cls = _Direct if group["strategy"] == "direct" else _Guided
        engine = cls(
            self.directory / "groups" / group["id"], adapter, planner(group["strategy"])
        )
        engine.journal = self.journal
        return engine

    def _check_complete(self, metadata, engine, *, locked=False):
        super()._check_complete(metadata, engine, locked=locked)
        with engine.open() as state:
            validate_lineage(state)
