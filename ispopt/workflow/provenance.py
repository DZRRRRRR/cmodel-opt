"""Generate and independently reconstruct the redacted N0–N11 evidence graph.

The independent reader needs only the public delivery, never a plugin, the
private ledger, a provider or the held-out samples. An externally pinned
SHA256SUMS digest is the trust anchor for the original measurements.
"""

from collections import defaultdict
from datetime import datetime
import re

from ispopt.explore.engine import fingerprint, read_json
from . import assurance
from .hypothesis import validate_design_evidence
from .learning import frontier_archive
from .project import ASSETS
from .runtime import NUMBER_LIMIT, probe_observations
from .semantics import validate_profile

_DIGEST = re.compile("[0-9a-f]{64}")
_CALL_FIELDS = {
    "group",
    "round",
    "retry",
    "disposition",
    "requestHash",
    "responseHash",
    "startedAt",
    "endedAt",
    "durationMs",
    "requestBytes",
    "responseBytes",
    "inputTokens",
    "outputTokens",
}
_SLOT_FIELDS = {
    "design",
    "checks",
    "historicalGates",
    "gateOutcomes",
    "group",
    "id",
    "parent",
    "graphHash",
    "structureHash",
    "startedAt",
    "endedAt",
    "elapsedMs",
    "compileMs",
    "failureClass",
    "probeStatus",
    "probeHash",
    "steps",
    "proposalHash",
    "hypothesisHash",
    "deltaHash",
    "measurementHash",
}
_IDENTITY = {
    "sources",
    "dependenciesHash",
    "baselineHash",
    "baselineEvidenceHash",
    "objectiveHash",
    "evaluatorHash",
    "strategyHash",
    "workerHash",
    "holdoutCommitment",
}
_STEPS = {"operation", "attempt", "startedAt", "endedAt", "elapsedMs", "outcome"}
_FAILURES = {
    "invalid": {"invalid", "infra_error"},
    "error": {
        "infra_error",
        "invalid_measurement",
        "evaluation_error",
        "compile_error",
    },
    "duplicate": {"duplicate"},
    "quality_failed": {"quality_failed"},
    "exact": {None},
    "bounded": {None},
}


def _require(condition):
    if not condition:
        raise ValueError("inconsistent workflow node evidence")


def _keys(row, keys):
    _require(isinstance(row, dict) and set(row) == set(keys))


def _hash(value):
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def _count(value):
    return type(value) is int and 0 <= value <= NUMBER_LIMIT


def _time(value):
    _require(isinstance(value, str) and len(value) == 27 and value.endswith("Z"))
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")


def _interval(start, end):
    _require(_time(start) <= _time(end))


def _structure(graph):
    """Anonymize node identity and ignore numeric tuning in the mechanism signature."""
    if not graph or not isinstance(graph.get("nodes"), list):
        return None  # no known structural representation
    aliases = {node["id"]: i for i, node in enumerate(graph["nodes"])}
    skeleton = []
    for node in graph["nodes"]:
        inputs = []
        for port in node.get("inputs", []):
            port = {"source": port} if isinstance(port, str) else dict(port)
            if "source" in port:
                port["source"] = aliases.get(port["source"], port["source"])
            inputs.append(port)
        # Strip comments, names and literals. This is a syntactic diversity
        # measure and cannot establish that two functions are equivalent.
        body = node.get("body")
        syntax = None
        if isinstance(body, str):
            stripped = re.sub(r"/\*.*?\*/|//[^\n]*", "", body, flags=re.S)
            syntax = re.findall(
                r"\b(?:if|else|for|while|return)\b|>>|<<|&&|\|\||[+*/%&|^<>?:~-]",
                stripped,
            )
        skeleton.append(
            [node.get("kind"), node.get("level"), node.get("storage"), inputs, syntax]
        )
    return fingerprint([skeleton, aliases.get(graph.get("output"))])


def _slot(key, row, objective):
    measurement = row.get("measurement", {})
    steps = measurement.get("steps", [])
    category = row["category"]
    failure = None if category in ("exact", "bounded") else category
    last = steps[-1] if steps else {}
    if last.get("outcome") in ("infra_error", "invalid_measurement"):
        failure = last["outcome"]
    elif category == "error":
        failure = "evaluation_error"
        if row.get("failure_guidance", {}).get("code") == "unsupported_llvm_intrinsic":
            failure = "compile_error"
    result = row.get("evaluation", {})
    probes = probe_observations(result)
    limits = objective.get("external_probe_limits", {})
    status = "unknown"
    readings = {}
    if limits and all(k in probes for k in limits):
        readings = assurance.public_probes(limits, probes)
        status = (
            "passed"
            if all(
                probes[k] >= v if "_min_" in k else probes[k] <= v
                for k, v in limits.items()
            )
            else "failed"
        )
    compile_ms = result.get("diagnostics", {}).get("compile_ms")
    return {
        "group": key,
        "id": row["id"],
        "parent": row.get("parent"),
        "graphHash": row.get("hash"),
        "structureHash": _structure(row.get("graph")),
        "design": row.get("designEvidence"),
        "checks": row.get("checks"),
        "historicalGates": row.get("historicalGates"),
        "gateOutcomes": assurance.gate_outcomes(row, limits.get("output_max_delta")),
        "startedAt": measurement.get("startedAt"),
        "endedAt": measurement.get("endedAt"),
        "elapsedMs": measurement.get("elapsedMs"),
        "compileMs": compile_ms if _count(compile_ms) else None,
        "failureClass": failure,
        "probeStatus": status,
        "probeHash": fingerprint(readings) if readings else None,
        **({"probeReadings": readings} if readings else {}),
        "steps": steps,
        "proposalHash": fingerprint(row["proposal"]) if "proposal" in row else None,
        "hypothesisHash": fingerprint(row["hypothesis"])
        if "hypothesis" in row
        else None,
        "deltaHash": fingerprint(row["graph_delta"]) if "graph_delta" in row else None,
        "measurementHash": fingerprint(result) if result else None,
    }


def _trace(run, journal, summary):
    from .prestudy import declarations, reports
    from .investigation import reports as investigations
    from .lead import reports as lead_reports

    calls, slots, audit = [], [], []
    by_key = {}
    events = journal["events"]
    _require(events[0]["kind"] == "prepared")
    for index, event in enumerate(events, 1):
        _require(event["seq"] == index)
        kind = event["kind"]
        if kind not in ("provider_attempt", "provider_result"):
            continue
        key = (event["group"], event["round"], event["retry"])
        if kind == "provider_attempt":
            _require(key not in by_key)
            call = dict.fromkeys(sorted(_CALL_FIELDS))
            call.update(
                group=key[0],
                round=key[1],
                retry=key[2],
                startedAt=event["at"],
                requestHash=event["requestHash"],
                disposition="interrupted",
            )
            by_key[key] = call
            calls.append(call)
        else:
            call = by_key[key]
            _require(call["disposition"] == "interrupted")
            call.update(
                endedAt=event["at"],
                disposition=event["disposition"],
                durationMs=event["durationMs"],
                responseHash=event.get("responseHash"),
            )
            for name in (
                "inputTokens",
                "outputTokens",
                "requestBytes",
                "responseBytes",
            ):
                call[name] = event.get("usage", {}).get(name)
    for group in summary["groups"]:
        key = group["id"]
        state = read_json(run / "groups" / key / "state.json")
        declared = (
            declarations(run, journal, key, state)
            if "prestudy" in journal["taskCard"]
            else {}
        )
        for row in state["attempts"]:
            slot = _slot(key, row, state["objective"])
            if row["id"] in declared:
                slot["prestudyRoute"] = declared[row["id"]]
            slots.append(slot)
        opened = [e for e in events if e["kind"] == "audit_group" and e["group"] == key]
        recorded = [
            e for e in events if e["kind"] == "audit_recorded" and e["group"] == key
        ]
        sample_set = (
            (state["audit"].get("evaluation") or {})
            .get("diagnostics", {})
            .get("sample_set_hash")
        )
        audit.append(
            {
                "group": key,
                "startedAt": opened[0]["at"],
                "endedAt": recorded[0]["at"],
                "evidenceHash": recorded[0]["evidenceHash"],
                **({"sampleSetHash": sample_set} if sample_set is not None else {}),
            }
        )
    locked = [e for e in events if e["kind"] == "locked"]
    return {
        "preparedFrom": journal["preparedFrom"],
        "preparedAt": events[0]["at"],
        "lockingAt": next(e["at"] for e in events if e["kind"] == "locking"),
        # A killed coordinator may recover a committed lock with no finish timestamp.
        "lockedAt": locked[-1]["at"] if locked else None,
        "calls": calls,
        **({"prestudy": reports(journal)} if "prestudy" in journal["taskCard"] else {}),
        **(
            {"investigation": investigations(journal)}
            if "deepResearch" in journal["taskCard"]
            else {}
        ),
        **(
            {"leadResearch": lead_reports(journal)}
            if "leadResearch" in journal["taskCard"]
            else {}
        ),
        **(
            {"leadSeals": lead_seals(journal)}
            if journal["taskCard"].get("leadResearch", {}).get("version") == 2
            else {}
        ),
        "slots": slots,
        "audit": audit,
    }


def lead_seals(journal):
    """Commit to the private development lineage without publishing graphs."""
    from .lead_evidence import research_group_ids

    keys = research_group_ids(journal["taskCard"]["groups"])
    return {
        key: [
            e["evidenceHash"]
            for e in journal["events"]
            if e["kind"] == "round_completed" and e["group"] == key
        ]
        for key in keys
    }


def _check_card(card, summary):
    from .promotion import qualification_profile

    identity, policy = card["identity"], card["executionPolicy"]
    validate_profile(card["semantics"])
    if "fixedProbes" in card:
        definitions = card["fixedProbes"]
        assurance.check_probes(definitions)
        for rule in card["quality"]["numericRules"]:
            record = definitions.get(assurance.probe_id(rule["key"]))
            if record is not None:
                _require(
                    record["direction"] == rule["direction"]
                    and record["limit"] == rule["value"]
                )
    controls = card["assurance"]
    if controls is not None:
        assurance.contract({"assurance": controls})
        for group in summary["groups"]:
            accepted = group["acceptance"]
            _require(accepted["sample_unit"] == controls["sampleUnit"])
            if accepted["status"] == "complete":
                assurance.check_holdout(accepted["sample_count"], controls)
    assurance.check_public(card["baselineChecks"], controls, scored=True, passes=True)
    recorded = card["semantics"]["hotspots"]["componentProxy"]
    _require(
        all(
            recorded.get(k) == v
            for k, v in summary["groups"][0]["baseline_resources"].items()
        )
    )
    extra = (
        {"strategyImplementationHash"}
        if "strategyImplementationHash" in identity
        else set()
    )
    _keys(identity, _IDENTITY | extra)
    lead = card.get("leadResearch")
    if lead is not None:
        from .project import lead_strategy_hash

        bound = all(
            "strategyFingerprint" in value for value in lead["providers"].values()
        )
        _require(bound == bool(extra) and (card["mode"] == "single" or bound))
        if bound:
            _require(
                identity["strategyHash"]
                == lead_strategy_hash(identity["strategyImplementationHash"], lead)
            )
    else:
        _require(not extra)
    _keys(identity["sources"], ASSETS)
    _require(all(_hash(v) for k, v in identity.items() if k != "sources"))
    _require(all(_hash(v) for v in identity["sources"].values()))
    _require(all(identity["sources"][k] == v for k, v in card["assets"].items()))
    _require(
        all(
            g["acceptance"]["seed_commitment"] == identity["holdoutCommitment"]
            and g["baseline_cost"] == summary["groups"][0]["baseline_cost"]
            and g["baseline_resources"] == summary["groups"][0]["baseline_resources"]
            for g in summary["groups"]
        )
    )
    _keys(policy, {"mode", "timeoutSeconds"})
    _require(
        policy["mode"] in ("process", "sandbox")
        and _count(policy["timeoutSeconds"])
        and 1 <= policy["timeoutSeconds"] <= 3600
    )
    profile = card["qualification"]
    _require(
        profile is None
        or fingerprint(profile) == fingerprint(qualification_profile(card))
    )


def _check_calls(trace, case, groups, budget):
    _require(isinstance(trace["calls"], list))
    recorded = [
        event
        for event in case["autonomy"]["events"]
        if event["kind"] in ("provider_attempt", "provider_result")
    ]
    calls = defaultdict(list)
    dispatches = []
    for call in trace["calls"]:
        _keys(call, _CALL_FIELDS)
        key = (call["group"], call["round"])
        tries = calls[key]
        _require(
            key[0] in groups and _count(key[1]) and 1 <= key[1] <= budget["rounds"]
        )
        _require(_count(call["retry"]) and call["retry"] == len(tries) + 1 <= 3)
        _require(
            not tries
            or (
                tries[-1]["disposition"] != "received"
                and tries[-1]["requestHash"] == call["requestHash"]
            )
        )
        _require(_hash(call["requestHash"]))
        for field in (
            "durationMs",
            "inputTokens",
            "outputTokens",
            "requestBytes",
            "responseBytes",
        ):
            _require(call[field] is None or _count(call[field]))
        disposition = call["disposition"]
        _require(disposition in ("interrupted", "transport_error", "received"))
        _require(
            _hash(call["responseHash"])
            if disposition == "received"
            else call["responseHash"] is None
        )
        _interval(trace["preparedAt"], call["startedAt"])
        _interval(call["startedAt"], trace["lockingAt"])
        dispatches.append(
            ("provider_attempt", *key, call["retry"], "dispatching", None)
        )
        if disposition == "interrupted":
            _require(
                all(
                    call[k] is None
                    for k in (
                        "durationMs",
                        "endedAt",
                        "inputTokens",
                        "outputTokens",
                        "requestBytes",
                        "responseBytes",
                    )
                )
            )
        else:
            _interval(call["startedAt"], call["endedAt"])
            _interval(call["endedAt"], trace["lockingAt"])
            _require(_count(call["durationMs"]))
            dispatches.append(
                (
                    "provider_result",
                    *key,
                    call["retry"],
                    disposition,
                    call["durationMs"],
                )
            )
        tries.append(call)
    observed = [
        (
            e["kind"],
            e["group"],
            e["round"],
            e["retry"],
            e["disposition"],
            e["durationMs"],
        )
        for e in recorded
    ]
    _require(fingerprint(observed) == fingerprint(dispatches))
    for group in groups:
        for turn in range(1, budget["rounds"] + 1):
            _require(
                calls[group, turn]
                and calls[group, turn][-1]["disposition"] == "received"
            )
    return calls


def _check_steps(slot):
    _require(isinstance(slot["steps"], list) and len(slot["steps"]) <= 4)
    for key in ("elapsedMs", "compileMs"):
        _require(slot[key] is None or _count(slot[key]))
    if slot["startedAt"] is None:
        _require(
            slot["endedAt"] is None and slot["elapsedMs"] is None and not slot["steps"]
        )
    else:
        _interval(slot["startedAt"], slot["endedAt"])
        _require(_count(slot["elapsedMs"]))
    previous = None
    for step in slot["steps"]:
        _keys(step, _STEPS)
        _require(step["operation"] in ("normalize", "evaluate"))
        _require(
            step["outcome"]
            in (
                "infra_error",
                "adapter_error",
                "completed",
                "invalid",
                "invalid_measurement",
            )
        )
        _require(_count(step["attempt"]) and _count(step["elapsedMs"]))
        _interval(step["startedAt"], step["endedAt"])
        _interval(
            previous["endedAt"] if previous else slot["startedAt"], step["startedAt"]
        )
        _interval(step["endedAt"], slot["endedAt"])
        if previous and previous["operation"] == step["operation"]:
            _require(
                previous["outcome"] == "infra_error"
                and previous["attempt"] == 1
                and step["attempt"] == 2
            )
        else:
            _require(
                step["attempt"] == 1
                and (
                    (not previous and step["operation"] == "normalize")
                    or (
                        previous
                        and previous["operation"] == "normalize"
                        and previous["outcome"] == "completed"
                        and step["operation"] == "evaluate"
                    )
                )
            )
        previous = step
    return previous


def _check_slot(slot, group, row, display, known, calls, trace):
    _keys(slot, _SLOT_FIELDS | (slot.keys() & {"probeReadings", "prestudyRoute"}))
    if "prestudyRoute" in slot or "prestudyRoute" in display:
        _require(
            row["round"] == 1
            and "prestudy" in trace
            and slot["proposalHash"] is not None
            and slot.get("prestudyRoute") == display.get("prestudyRoute")
            and slot.get("prestudyRoute") in trace["prestudy"][group["id"]]["selected"]
        )
    _require(slot["group"] == group["id"] and slot["id"] == row["id"])
    _require(slot["parent"] == display["parent"])
    _require(slot["failureClass"] in _FAILURES[row["category"]])
    _require(slot["probeStatus"] in ("passed", "failed", "unknown"))
    _require(
        slot["probeHash"] is None
        if slot["probeStatus"] == "unknown"
        else _hash(slot["probeHash"])
    )
    for name in (
        "structureHash",
        "graphHash",
        "deltaHash",
        "measurementHash",
        "proposalHash",
        "hypothesisHash",
    ):
        _require(slot[name] is None or _hash(slot[name]))
    last = _check_steps(slot)
    if slot["startedAt"] is not None:
        _interval(calls[group["id"], row["round"]][-1]["endedAt"], slot["startedAt"])
        _interval(slot["endedAt"], trace["lockingAt"])
    _require((slot["proposalHash"] is not None) == (slot["startedAt"] is not None))
    parent = slot["parent"]
    if parent is not None:
        _require(
            parent in known
            and known[parent][0] < row["round"]
            and display["usableParent"] is True
        )
    else:
        _require(display["usableParent"] is False)
    if slot["graphHash"] is not None:
        _require(
            parent is not None
            and slot["deltaHash"] is not None
            and slot["hypothesisHash"] is not None
        )
        duplicates = [
            key for key, (_, digest) in known.items() if digest == slot["graphHash"]
        ]
        _require((row["category"] == "duplicate") == bool(duplicates))
        if duplicates:
            # Engine keeps the first earlier attempt ahead of the original.
            first = next((key for key in duplicates if key != "original"), "original")
            _require(display.get("duplicateOf") == first)
        known[row["id"]] = (row["round"], slot["graphHash"])
    else:
        _require(
            row["category"] == "invalid"
            and slot["deltaHash"] is None
            and slot["structureHash"] is None
        )
    scored = row["category"] in ("exact", "bounded", "quality_failed")
    _require(scored == (slot["measurementHash"] is not None))
    if scored:
        _require(
            last is not None
            and last["operation"] == "evaluate"
            and last["outcome"] == "completed"
        )
        _require(slot["probeStatus"] != "failed" or row["category"] == "quality_failed")
    else:
        _require(slot["probeStatus"] == "unknown" and slot["compileMs"] is None)
    if last and last["outcome"] in ("infra_error", "invalid_measurement"):
        _require(slot["failureClass"] == last["outcome"])
    if row["category"] == "error":
        _require(
            last is not None
            and last["operation"] == "evaluate"
            and last["outcome"] != "completed"
        )
    if row["category"] == "duplicate":
        _require(
            last and last["operation"] == "normalize" and last["outcome"] == "completed"
        )


def _check_trace(trace, summary, card, case):
    _keys(
        trace,
        {
            "preparedFrom",
            "preparedAt",
            "lockingAt",
            "lockedAt",
            "calls",
            "slots",
            "audit",
            *({"prestudy"} if "prestudy" in card else set()),
            *({"investigation"} if "deepResearch" in card else set()),
            *({"leadResearch"} if "leadResearch" in card else set()),
            *(
                {"leadSeals"}
                if card.get("leadResearch", {}).get("version") == 2
                else set()
            ),
        },
    )
    _interval(trace["preparedFrom"], trace["preparedAt"])
    _interval(trace["preparedAt"], trace["lockingAt"])
    if trace["lockedAt"] is not None:
        _interval(trace["lockingAt"], trace["lockedAt"])
    groups = {g["id"]: g for g in summary["groups"]}
    views = {g["id"]: g for g in case["groups"]}
    calls = _check_calls(trace, case, groups, summary["budget"])
    if "leadResearch" in card:
        from .lead_evidence import research_group_ids, validate_rounds

        _keys(trace["leadResearch"], research_group_ids(summary["groups"]))
        if "leadSeals" in trace:
            _keys(trace["leadSeals"], trace["leadResearch"].keys())
            for seals in trace["leadSeals"].values():
                _require(
                    type(seals) is list
                    and len(seals) == summary["budget"]["rounds"]
                    and all(_hash(v) for v in seals)
                )
        _require(
            fingerprint(trace["leadResearch"])
            == fingerprint(case["autonomy"].get("leadResearch"))
        )
        for key, rounds in trace["leadResearch"].items():
            validate_rounds(rounds, card["leadResearch"], complete=True)
            _require(len(rounds) == summary["budget"]["rounds"])
            earliest = trace["preparedAt"]
            for turn, report in enumerate(rounds, 1):
                _interval(earliest, report["steps"][0]["startedAt"])
                _interval(
                    report["steps"][-1]["endedAt"], calls[key, turn][0]["startedAt"]
                )
                earliest = calls[key, turn][-1]["endedAt"]
    else:
        _require("leadResearch" not in case["autonomy"])
    if "deepResearch" in card:
        from .investigation_evidence import validate_round

        _keys(trace["investigation"], groups)
        _require(
            fingerprint(trace["investigation"])
            == fingerprint(case["autonomy"].get("investigation"))
        )
        for key, rounds in trace["investigation"].items():
            _require(
                isinstance(rounds, list) and len(rounds) == summary["budget"]["rounds"]
            )
            earliest = trace["preparedAt"]
            for turn, report in enumerate(rounds, 1):
                validate_round(
                    report,
                    limit=card["deepResearch"]["maxStepsPerRound"],
                    complete=True,
                )
                _require(
                    report["round"] == turn
                    and report["stop"] == "concluded"
                    and report["selected"]
                )
                _interval(earliest, report["steps"][0]["startedAt"])
                last = report["steps"][-1]
                _interval(
                    last["endedAt"] or last["startedAt"],
                    calls[key, turn][0]["startedAt"],
                )
                earliest = calls[key, turn][-1]["endedAt"]
    else:
        _require("investigation" not in case["autonomy"])
    if "prestudy" in card:
        from .study_evidence import validate_report

        _keys(trace["prestudy"], groups)
        _require(
            fingerprint(trace["prestudy"])
            == fingerprint(case["autonomy"].get("prestudy"))
        )
        for key, report in trace["prestudy"].items():
            validate_report(report, complete=True)
            _interval(trace["preparedAt"], report["stages"][0]["startedAt"])
            last = report["stages"][-1]
            _interval(
                last["endedAt"] or last["startedAt"], calls[key, 1][0]["startedAt"]
            )
    else:
        _require("prestudy" not in case["autonomy"])
    _require(
        isinstance(trace["slots"], list)
        and len(trace["slots"]) == card["budget"]["totalSlots"]
    )
    _require(isinstance(trace["audit"], list) and len(trace["audit"]) == len(groups))
    offset = 0
    for group, independent in zip(groups.values(), trace["audit"], strict=True):
        key = group["id"]
        witnesses, pending_failed, turn = set(), set(), 0
        known = {"original": (0, card["identity"]["baselineHash"])}
        readings = {
            "original": {
                "id": "original",
                "evaluation": {
                    "cost": group["baseline_cost"],
                    "resources": group["baseline_resources"],
                },
            }
        }
        for row, shown in zip(group["attempts"], views[key]["attempts"], strict=True):
            # Candidates in one batch cannot see sibling outcomes. Only a completed
            # earlier round in this same group may contribute a counterexample.
            if row["round"] != turn:
                witnesses.update(pending_failed)
                pending_failed.clear()
                turn = row["round"]
            slot = trace["slots"][offset]
            _check_slot(slot, group, row, shown, known, calls, trace)
            scored = slot["measurementHash"] is not None
            if scored and "fixedProbes" in card:
                probe_readings = slot.get("probeReadings")
                passed = assurance.probe_passes(card["fixedProbes"], probe_readings)
                _require(slot["probeHash"] == fingerprint(probe_readings))
                _require(slot["probeStatus"] == ("passed" if passed else "failed"))
            else:
                _require(
                    "probeReadings" not in slot and slot["probeStatus"] == "unknown"
                )
            controls = card["assurance"]
            assurance.check_public(
                slot["checks"],
                controls,
                scored=scored,
                passes=row["evaluation"]["passes"],
            )
            if slot["graphHash"] is not None and controls and controls["requireDesign"]:
                _require(slot["design"] is not None)
            if slot["graphHash"] is None:
                _require(slot["design"] is None)
            validate_design_evidence(slot["design"], row, readings.get(slot["parent"]))
            readings[row["id"]] = row
            outcomes = slot["gateOutcomes"]
            _require(
                isinstance(outcomes, dict)
                and all(_hash(k) and type(v) is bool for k, v in outcomes.items())
                and (scored or not outcomes)
                and (not row["evaluation"]["passes"] or all(outcomes.values()))
            )
            if row["category"] == "quality_failed":
                pending_failed.update(k for k, v in outcomes.items() if not v)
            history = slot["historicalGates"]
            if slot["proposalHash"] is None:
                _require(history is None)
            else:
                _require(
                    fingerprint(history)
                    == fingerprint(assurance.coverage(witnesses, outcomes))
                )
            offset += 1
        _require(known[group["lock"]["id"]][1] == group["lock"]["hash"])
        audit_fields = {"group", "startedAt", "endedAt", "evidenceHash"}
        if "sample_set_hash" in group["acceptance"]:
            audit_fields.add("sampleSetHash")
            _require(
                _hash(independent.get("sampleSetHash"))
                and independent["sampleSetHash"]
                == group["acceptance"]["sample_set_hash"]
            )
        _keys(independent, audit_fields)
        _require(key == independent["group"] and _hash(independent["evidenceHash"]))
        _interval(trace["lockedAt"] or trace["lockingAt"], independent["startedAt"])
        _interval(independent["startedAt"], independent["endedAt"])


def _assemble(trace, summary, card, delivery, studio):
    case = studio["cases"][0]
    _check_card(card, summary)
    _check_trace(trace, summary, card, case)
    frontiers = {g["id"]: frontier_archive(g) for g in summary["groups"]}
    identity = card["identity"]
    policy = card["executionPolicy"]
    run_id = delivery["id"]
    nodes, artifacts = [], {}
    calls = defaultdict(list)
    slots = {(slot["group"], slot["id"]): slot for slot in trace["slots"]}
    for call in trace["calls"]:
        calls[call["group"], call["round"]].append(call)
    views = {g["id"]: g for g in case["groups"]}

    def add(
        stage,
        name,
        parents,
        values,
        *,
        status="passed",
        failure=None,
        group=None,
        candidate=None,
        started=None,
        ended=None,
        owner="controller",
        tool="ispopt.workflow",
        tool_version=None,
    ):
        node_id = f"N{stage}/{name}"
        _require(
            "hash" not in values
            and node_id not in artifacts
            and all(p in artifacts for p in parents)
        )
        _require((status == "passed") == (failure is None))
        refs = [{"nodeId": k, "hash": artifacts[k]} for k in dict.fromkeys(parents)]
        tool_identity = {
            "id": tool,
            "version": tool_version or delivery["runtimeHash"],
            "configHash": delivery["protocolHash"],
        }
        inputs = [ref["hash"] for ref in refs] or [delivery["protocolHash"]]
        digest = fingerprint(
            [run_id, node_id, refs, tool_identity, status, failure, values]
        )
        nodes.append(
            {
                "runId": run_id,
                "nodeId": node_id,
                "stage": f"N{stage}",
                "group": group,
                "candidateId": candidate,
                "owner": owner,
                "toolIdentity": tool_identity,
                "parentArtifacts": refs,
                "inputHashes": inputs,
                "status": status,
                "startedAt": started,
                "endedAt": ended,
                "failureClass": failure,
                "artifacts": {"hash": digest, **values},
            }
        )
        artifacts[node_id] = digest
        return node_id

    n0 = add(
        0,
        "spec",
        [],
        {
            "cardHash": fingerprint(card),
            "selection": card["selection"],
            "slots": card["budget"]["totalSlots"],
        },
        started=trace["preparedFrom"],
        ended=trace["preparedAt"],
        owner="project",
    )
    evaluator = {
        "tool": "adapter",
        "tool_version": identity["evaluatorHash"],
        "owner": "evaluator",
    }
    n1 = add(
        1,
        "original",
        [n0],
        {
            "graphHash": identity["baselineHash"],
            "measurementHash": identity["baselineEvidenceHash"],
            "cost": summary["groups"][0]["baseline_cost"],
            "reproductions": 2 if policy["mode"] == "sandbox" else 1,
            "checks": card["baselineChecks"],
            "scope": "development",
            "formalProof": None,
        },
        **evaluator,
    )
    n2 = add(
        2,
        "semantics",
        [n1],
        {
            "objectiveHash": identity["objectiveHash"],
            "scope": card["candidateScope"],
            "originalHash": identity["sources"]["original"],
            "genericSourceLowering": None,
            "structureHash": card["semantics"]["structureHash"],
            "profileHash": fingerprint(card["semantics"]),
        },
        **evaluator,
    )
    parts = summary["groups"][0]["baseline_resources"]
    n3 = add(
        3,
        "resources",
        [n1, n2],
        {
            "unit": card["costUnit"],
            "sourceHash": identity["sources"]["area_tool"],
            "components": parts,
            "costUncertainty": (card["baselineChecks"] or {}).get("costUncertainty"),
            "hardware": "unrecorded",
        },
        status="passed" if parts else "blocked",
        failure=None if parts else "missing_breakdown",
        **evaluator,
    )

    selection = {}
    for group in summary["groups"]:
        key = group["id"]
        review = {"original": n2}
        selection[key] = []
        previous_round = []
        lead_nodes = {}
        if "prestudy" in trace:
            report = trace["prestudy"][key]
            for stage in report["stages"]:
                success = stage["status"] == "completed"
                critique = stage["phase"] == "critique"
                study_node = add(
                    4,
                    f"{key}/prestudy/{stage['phase']}",
                    [n2, *previous_round] if critique else [n0],
                    {
                        "stage": stage,
                        "routes": report["routes"] if critique else [],
                        "selected": report["selected"] if critique else [],
                    },
                    group=key,
                    status="passed" if success else "failed",
                    failure=None if success else stage["status"],
                    owner="provider",
                    started=stage["startedAt"],
                    ended=stage["endedAt"],
                    tool=card["provider"]["kind"],
                    tool_version=card["provider"]["fingerprint"],
                )
                previous_round = [study_node]
        for turn in range(1, summary["budget"]["rounds"] + 1):
            if key in trace.get("leadResearch", {}):
                report = trace["leadResearch"][key][turn - 1]
                for step in report["steps"]:
                    provider = card["leadResearch"]["providers"][step["role"]]
                    dependencies = [lead_nodes[parent] for parent in step["parents"]]
                    depth = step.get("depth") or {}
                    if depth.get("kind") == "selection":
                        dependencies.extend(
                            lead_nodes[depth[role]]
                            for role in ("rival", "challenge")
                            if depth[role] not in step["parents"]
                        )
                    if step["index"] == 1:
                        dependencies = [n0, n3, *previous_round, *dependencies]
                    else:
                        dependencies = [*previous_round, *dependencies]
                    lab_node = add(
                        4,
                        f"{key}/r{turn}/lead/{step['index']}",
                        dependencies,
                        {"round": turn, "step": step},
                        group=key,
                        owner="provider",
                        tool=provider["kind"],
                        tool_version=provider["fingerprint"],
                        started=step["startedAt"],
                        ended=step["endedAt"],
                    )
                    lead_nodes[step["id"]] = lab_node
                    previous_round = [lab_node]
            if "investigation" in trace:
                report = trace["investigation"][key][turn - 1]
                for step in report["steps"]:
                    failed = step["status"] in (
                        "invalid_response",
                        "transport_error",
                        "interrupted",
                    )
                    research_node = add(
                        4,
                        f"{key}/r{turn}/investigate/{step['index']}",
                        [n0, n3, *previous_round]
                        if step["index"] == 1
                        else previous_round,
                        {"round": turn, "step": step},
                        group=key,
                        status="failed" if failed else "passed",
                        failure=step["status"] if failed else None,
                        owner="provider",
                        tool=card["provider"]["kind"],
                        tool_version=card["provider"]["fingerprint"],
                        started=step["startedAt"],
                        ended=step["endedAt"],
                    )
                    previous_round = [research_node]
            dispatched = None
            for call in calls[key, turn]:
                success = call["disposition"] == "received"
                parents = [dispatched] if dispatched else [n0, n3, *previous_round]
                dispatched = add(
                    4,
                    f"{key}/r{turn}/a{call['retry']}",
                    parents,
                    {
                        "requestHash": call["requestHash"],
                        "responseHash": call["responseHash"],
                        "attempt": call["retry"],
                        "round": turn,
                        "durationMs": call["durationMs"],
                        "inputTokens": call["inputTokens"],
                        "outputTokens": call["outputTokens"],
                    },
                    group=key,
                    status="passed" if success else "failed",
                    failure=None if success else call["disposition"],
                    owner="provider",
                    started=call["startedAt"],
                    ended=call["endedAt"],
                    tool=card["provider"]["kind"],
                    tool_version=card["provider"]["fingerprint"],
                )
            previous_round = []
            for row, shown in zip(
                group["attempts"], views[key]["attempts"], strict=True
            ):
                if row["round"] != turn:
                    continue
                cid = row["id"]
                name = f"{key}/{cid}"
                kwargs = {"group": key, "candidate": cid}
                slot = slots[key, cid]
                failure = slot["failureClass"]
                category = row["category"]
                parent = slot["parent"]
                static_ok = slot["graphHash"] is not None
                evaluated = slot["measurementHash"] is not None
                stages = defaultdict(list)
                for step in slot["steps"]:
                    stages[step["operation"]].append(step)
                steps = stages["normalize"]
                s5 = add(
                    5,
                    name,
                    [dispatched, *([review[parent]] if parent else [])],
                    {
                        "parent": parent,
                        "graphHash": slot["graphHash"],
                        "proposalHash": slot["proposalHash"],
                        "attempts": steps,
                    },
                    status="passed" if static_ok else "failed",
                    failure=None if static_ok else failure,
                    started=steps[0]["startedAt"] if steps else None,
                    ended=steps[-1]["endedAt"] if steps else None,
                    **kwargs,
                    **evaluator,
                )
                probe = slot["probeStatus"]
                s6 = add(
                    6,
                    name,
                    [s5],
                    {
                        "split": "fixed_probes",
                        "probeHash": slot["probeHash"],
                        "scope": "sampled" if probe != "unknown" else None,
                        "formalProof": None,
                    },
                    status="blocked" if probe == "unknown" else probe,
                    failure={
                        "passed": None,
                        "failed": "quality_failed",
                        "unknown": "not_measured",
                    }[probe],
                    **kwargs,
                    **evaluator,
                )
                steps = stages["evaluate"]
                s7 = add(
                    7,
                    name,
                    [s5, s6],
                    {
                        "split": "development",
                        "measurementHash": slot["measurementHash"],
                        "reading": row["evaluation"] if evaluated else None,
                        "checks": slot["checks"],
                        "historicalGates": slot["historicalGates"],
                        "gateOutcomesHash": fingerprint(slot["gateOutcomes"]),
                        "attempts": steps,
                        "compileMs": slot["compileMs"],
                        "unit": card["costUnit"],
                    },
                    status="passed"
                    if evaluated and row["evaluation"]["passes"]
                    else ("failed" if steps else "blocked"),
                    failure=failure,
                    started=steps[0]["startedAt"] if steps else None,
                    ended=steps[-1]["endedAt"] if steps else None,
                    **kwargs,
                    **evaluator,
                )
                s8 = add(
                    8,
                    name,
                    [s7],
                    {
                        "eligible": row["eligible"],
                        "category": category,
                        "baselineCost": group["baseline_cost"],
                        "selection": card["selection"],
                        "snapshotHash": fingerprint(frontiers[key]["rounds"][turn - 1]),
                    },
                    status="passed" if row["eligible"] else "blocked",
                    failure=None if row["eligible"] else failure or "not_cheaper",
                    **kwargs,
                )
                s9 = add(
                    9,
                    name,
                    [s5, s8],
                    {
                        "parent": parent,
                        "deltaHash": slot["deltaHash"],
                        "structureHash": slot["structureHash"],
                        "hypothesisHash": slot["hypothesisHash"],
                        **(
                            {"prestudyRoute": slot["prestudyRoute"]}
                            if "prestudyRoute" in slot
                            else {}
                        ),
                        "design": slot["design"],
                        "measurementHash": slot["measurementHash"],
                        "reviewHash": fingerprint(
                            [
                                shown.get("changes"),
                                shown.get("parentChanges"),
                                shown.get("proposalEvidence"),
                            ]
                        ),
                    },
                    status="passed" if static_ok else "blocked",
                    failure=None if static_ok else "no_valid_graph",
                    **kwargs,
                )
                review[cid] = s9
                previous_round.append(s9)
                selection[key].append(s9)

    # All groups must finish both their frozen slots and their lock before any audit.
    all_reviews = [item for group in selection.values() for item in group]
    locks = []
    for group in summary["groups"]:
        key, lock = group["id"], group["lock"]
        route = (
            "exact_preferred" if card["selection"] == "exact-preferred" else "cheapest"
        )
        _require(
            frontiers[key]["final"]["lock_routes"][route]["selected"] == lock["id"]
        )
        locks.append(
            add(
                10,
                key,
                all_reviews,
                {
                    "id": lock["id"],
                    "lockedHash": lock["hash"],
                    "cost": lock["cost"],
                    "requireExact": lock["require_exact"],
                    "allSlotsComplete": True,
                    "frontierHash": fingerprint(frontiers[key]),
                },
                group=key,
                candidate=lock["id"],
                started=trace["lockingAt"],
                ended=trace["lockedAt"],
            )
        )
    for group, execution in zip(summary["groups"], trace["audit"], strict=True):
        accepted = group["acceptance"]
        passed = accepted["outcome"] == "passed"
        locked = group["lock"]
        retained = accepted["retained"]
        level = (
            "holdout_qualified"
            if passed and summary["intent"] == "exploration"
            else ("smoke" if summary["intent"] == "smoke" else "unqualified")
        )
        add(
            11,
            group["id"],
            locks,
            {
                "split": "holdout",
                "evidenceHash": execution["evidenceHash"],
                **(
                    {"sampleSetHash": execution["sampleSetHash"]}
                    if "sampleSetHash" in execution
                    else {}
                ),
                "commitment": accepted["seed_commitment"],
                "lockedHash": locked["hash"],
                "outcome": accepted["outcome"],
                "retained": retained,
                "retainedHash": identity["baselineHash"]
                if retained == "original"
                else locked["hash"],
                "fallback": accepted["fallback"],
                "releaseState": level,
                "sampleCount": accepted["sample_count"],
                "sampleUnit": accepted["sample_unit"],
                "effectiveCost": accepted["cost"],
                "hardware": "unrecorded",
            },
            group=group["id"],
            candidate=locked["id"],
            status="passed" if passed else "failed",
            failure=None if passed else accepted["reason_code"],
            started=execution["startedAt"],
            ended=execution["endedAt"],
            **evaluator,
        )
    return {
        "version": 1,
        "runId": run_id,
        "protocolHash": delivery["protocolHash"],
        "runtimeHash": delivery["runtimeHash"],
        "identity": identity,
        "executionPolicy": policy,
        "semantics": card["semantics"],
        "assurance": card["assurance"],
        "readiness": assurance.readiness(card),
        "frontiers": frontiers,
        "trace": trace,
        "nodes": nodes,
    }


def build_nodes(run, journal, *, summary, card, delivery, studio):
    return _assemble(_trace(run, journal, summary), summary, card, delivery, studio)


def validate_nodes(nodes, *, summary, card, delivery, studio):
    """Reject omitted/extra nodes, altered links, unknown facts, and divergent embedded views."""
    expected = _assemble(nodes["trace"], summary, card, delivery, studio)
    _require(fingerprint(nodes) == fingerprint(expected))
    _require(fingerprint(studio["cases"][0].get("evidence")) == fingerprint(expected))
