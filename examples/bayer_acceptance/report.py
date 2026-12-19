"""Reconcile an offline Bayer audit with its frozen Workflow 4.1 auto delivery.

No CModel, predictor, adapter, provider or holdout is executed by this module.
The detailed report is for the local IQ team. Keep it outside the delivery.
"""

from pathlib import Path
from math import log10
import re

from ispopt.explore.engine import commit_seed, fingerprint
from ispopt.workflow.acceptance import classify_acceptance
from ispopt.workflow.runtime import checked_measurement, validate_lineage
from ispopt.workflow.verification import verify_delivery

from .gate import _limits, _require_coverage, digest, read_json, validate_task
from .predictor import compare
from .quality import RGB, _aggregate
from .tradeoff import assess_profile, portfolio, uses_reserve


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _same(left, right):
    # JSON identity should distinguish False from zero, unlike Python equality.
    return digest(left) == digest(right)


def _one(rows, group):
    matches = [row for row in rows if row["id"] == group]
    _check(len(matches) == 1, "missing or ambiguous workflow group")
    return matches[0]


def _quality(quality, task, policy, stage):
    frames = quality["frames"]
    _check(
        type(quality["count"]) is int
        and quality["count"] == len(frames)
        and len({frame["id"] for frame in frames}) == len(frames)
        and quality["mode"] == policy["mode"]
        and quality["bit_depth"] == policy["bit_depth"],
        "inconsistent frame set or output format",
    )
    _require_coverage(task, quality, stage)
    channels = RGB if policy["mode"] == "rgb" else ("G",)
    for frame in frames:
        expected = {"psnr", "border", "texture", "false_color", "zipper.x", "zipper.y"}
        if policy.get("diagonal_edges"):
            expected.add("zipper.diagonal")
        if channels == RGB:
            expected.update(f"psnr.{channel}" for channel in channels)
        for index, channel in enumerate(frame["pattern"]):
            if channel in channels:
                expected.add(f"cfa_site.{channel}.{index // 2}{index % 2}")
        _check(
            set(frame["metrics"]) == expected and frame["channels"] == list(channels),
            "missing or unexpected Bayer metric",
        )
        failed = set()
        for name, metric in frame["metrics"].items():
            if name == "false_color" and channels != RGB:
                _check(
                    metric == {"status": "not_applicable"}, "invalid green-only metric"
                )
            elif name.startswith("psnr"):
                required = name == "psnr" or policy["require_channel_psnr"]
                _check(
                    metric["required"] is required
                    and type(metric["passes"]) is bool
                    and metric["exact"] is (metric["db"] is None)
                    and (metric["db"] is not None or metric["passes"]),
                    "invalid PSNR evidence",
                )
                if "sse" in metric or "samples" in metric or "diagonal_edges" in policy:
                    sse, samples = metric["sse"], metric["samples"]
                    peak = (1 << policy["bit_depth"]) - 1
                    _check(
                        type(sse) is int
                        and sse >= 0
                        and type(samples) is int
                        and samples > 0
                        and sse <= peak * peak * samples,
                        "invalid PSNR error energy",
                    )
                    energy = peak * peak * samples
                    _check(
                        metric["exact"] is (sse == 0)
                        and metric["passes"] is (energy > sse * 100_000)
                        and (
                            not sse
                            or abs(metric["db"] - 10 * log10(energy / sse)) < 1e-10
                        ),
                        "PSNR disagrees with its integer error energy",
                    )
                elif metric["db"] is not None and metric["db"] != policy["psnr_gt_db"]:
                    _check(
                        metric["passes"] is (metric["db"] > policy["psnr_gt_db"]),
                        "PSNR result conflicts with its limit",
                    )
                if required and not metric["passes"]:
                    failed.add(name)
            else:
                limits = policy[name.split(".")[0]]
                support = metric["support"]
                _check(type(support) is int and support >= 0, "invalid metric support")
                if support:
                    p99, maximum = metric["p99_10bit"], metric["max_10bit"]
                    passed = (
                        p99 <= limits["p99_limit_10bit"]
                        and maximum <= limits["max_limit_10bit"]
                    )
                    _check(
                        0 <= p99 <= maximum and metric["passes"] is passed,
                        "specialist reading conflicts with its limit",
                    )
                    if not passed:
                        failed.add(name)
                else:
                    _check(
                        metric["passes"] is None
                        and metric["max_10bit"] is None
                        and metric["p99_10bit"] is None,
                        "unsupported measurement has a result",
                    )
        _check(
            frame["passes"] is (not failed)
            and set(frame["failures"]) == failed
            and frame["exact"] is frame["metrics"]["psnr"]["exact"],
            "frame decision conflicts with its measurements",
        )
    metrics, uncovered = _aggregate(frames, channels, policy)
    failures = {}
    failed_frames = {f["id"]: f["failures"] for f in frames if f["failures"]}
    if failed_frames:
        failures["frames"] = failed_frames
    if uncovered:
        failures["coverage"] = uncovered
    _check(
        _same(quality["metrics"], metrics)
        and _same(quality["failures"], failures)
        and quality["passes"] is (not failures)
        and quality["exact"] is all(f["exact"] for f in frames),
        "Bayer aggregate conflicts with individual frames",
    )


def _evidence(evaluation, stage, identity):
    diagnostics = evaluation["diagnostics"]
    data = diagnostics["bayer_evidence"]
    payload = {key: value for key, value in data.items() if key != "sha256"}
    _check(
        data["version"] == 1
        and data["stage"] == stage
        and digest(payload) == data["sha256"],
        "invalid Bayer evidence digest or measurement stage",
    )
    task, policy, area, quality = (
        data["task"],
        data["policy"],
        data["area"],
        data["quality"],
    )
    validate_task(task, policy)
    _check(
        digest(task) == data["task_sha256"]
        and digest(policy) == data["policy_sha256"]
        and _same(
            identity,
            {key: data[key] for key in ("task_sha256", "policy_sha256", "predictor")},
        ),
        "Bayer evidence differs from the frozen evaluator identity",
    )
    _check(
        _same(data["predictor"], {key: area[key] for key in data["predictor"]})
        and _sha(area["cmodel_sha256"])
        and _sha(area["report_sha256"])
        and isinstance(area["value_decimal"], str),
        "prediction identity or cost mismatch",
    )
    _quality(quality, task, policy, stage)
    inputs = data["inputs"]
    _check(
        len(inputs) == quality["count"]
        and inputs == sorted(set(inputs))
        and all(_sha(key) for key in inputs)
        and _sha(data["golden_sha256"]),
        "invalid Bayer sample identity",
    )
    if stage == "audit":
        _check(
            diagnostics["sample_set_hash"] == digest(inputs),
            "audit sample digest mismatch",
        )
    else:
        _check(
            diagnostics["development_sample_count"] == quality["count"],
            "development sample count mismatch",
        )
    decision = assess_profile(
        task,
        quality,
        area,
        profile=data.get("profile", "strict"),
        existing_passes=data["existing_passes"],
        stage=stage,
    )
    _check(
        type(data["existing_passes"]) is bool
        and type(data["existing_exact"]) is bool
        and ("tradeoff" not in task or _same(data["profile_decision"], decision))
        and evaluation["passes"] is decision["passes"]
        and evaluation["cost"] == decision["cost"]
        and evaluation["exact"] is (data["existing_exact"] and quality["exact"])
        and evaluation["error"] == quality["error"],
        "Bayer measurements disagree with IP checks or Workflow decision",
    )
    return data


def _verified_delivery(run, group, meta, state, delivery, expected_sha256):
    journal = read_json(run / "autonomy.json")
    anchor = journal["deliveryDigest"]
    _check(
        _sha(anchor) and (expected_sha256 is None or expected_sha256 == anchor),
        "unexpected delivery digest",
    )
    verified = verify_delivery(delivery, expected_sha256=anchor)
    _check(verified["valid"], "Workflow delivery verification failed")
    summary = read_json(delivery / "summary.json")
    card = read_json(delivery / "task-card.json")
    _check(
        _same(card, journal["taskCard"])
        and summary["protocol_hash"]
        == meta["protocol_hash"]
        == journal["protocolHash"]
        == card["protocolHash"],
        "workflow protocol mismatch",
    )
    frozen = card["identity"]
    _check(
        fingerprint(state["baseline"]) == frozen["baselineEvidenceHash"]
        and fingerprint(state["identity"]) == frozen["evaluatorHash"]
        and fingerprint(state["objective"]) == frozen["objectiveHash"]
        and fingerprint(meta["sources"]) == frozen["dependenciesHash"]
        and meta["commitment"]
        == state["holdout_commitment"]
        == frozen["holdoutCommitment"],
        "private baseline, inputs or evaluator do not match the frozen task",
    )
    public = _one(summary["groups"], group)
    lock = state["locked"]
    _check(
        _same(
            public["lock"],
            {key: lock[key] for key in ("id", "hash", "cost", "require_exact")},
        )
        and public["baseline_cost"] == state["baseline"]["evaluation"]["cost"],
        "delivery does not match the private lock or baseline",
    )
    return public["acceptance"], anchor


def _development(state):
    """Read only development measurements. The lock, if any, was chosen without holdout."""
    baseline = state["baseline"]["evaluation"]
    lock = state.get("locked") or {"id": None}
    identity = state["identity"]["gate"]
    original = _evidence(baseline, "baseline", identity)
    task, policy = original["task"], original["policy"]
    objective = state["objective"]
    _check(
        objective["cost_model"]["metric"]
        == ("prediction_plus_quality_reserve" if uses_reserve(task) else task["metric"])
        and objective["cost_model"]["target_reduction_pct"]
        == task["target_reduction_pct"]
        and all(
            objective["quality_limits"][k] == v for k, v in _limits(policy).items()
        ),
        "task does not match the frozen optimization objective",
    )
    selected = original
    candidates = []
    for attempt in state["attempts"]:
        if attempt["status"] != "scored":
            continue
        data = _evidence(attempt["evaluation"], "development", identity)
        _check(
            data.get("profile", "strict") == attempt["graph"].get("profile", "strict"),
            "quality profile differs from the submitted graph",
        )
        candidates.append((attempt["id"], data))
        _check(
            data["inputs"] == original["inputs"]
            and data["golden_sha256"] == original["golden_sha256"],
            "development inputs or original outputs changed between candidates",
        )
        if attempt["id"] == lock["id"]:
            selected = data
    return original, candidates, selected


def development_frontier(run, group="single-01"):
    """Return an advisory snapshot, including strictly rejected development variants."""
    try:
        run = Path(run)
        _check(
            isinstance(group, str) and re.fullmatch(r"[A-Za-z0-9_-]+", group),
            "invalid group id",
        )
        meta = read_json(run / "experiment.json")
        _one(meta["groups"], group)
        state = read_json(run / "groups" / group / "state.json")
        state.pop("audit", None)
        validate_lineage(state)
        frozen = read_json(run / "autonomy.json")["taskCard"]["identity"]
        _check(
            fingerprint(state["baseline"]) == frozen["baselineEvidenceHash"]
            and fingerprint(state["identity"]) == frozen["evaluatorHash"]
            and fingerprint(state["objective"]) == frozen["objectiveHash"]
            and fingerprint(meta["sources"]) == frozen["dependenciesHash"],
            "development ledger differs from frozen task",
        )
        original, candidates, _ = _development(state)
        chosen = state.get("locked") or {}
        return {
            "stage": "development_only",
            "fixture": original["area"]["fixture"],
            "group": group,
            "portfolio": portfolio(original, candidates, chosen.get("id")),
        }
    except (
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        OverflowError,
        RecursionError,
    ) as exc:
        raise ValueError("incomplete or malformed development evidence") from exc


def _build(run, group, delivery, expected_sha256):
    _check(
        isinstance(group, str) and re.fullmatch(r"[A-Za-z0-9_-]+", group),
        "invalid group id",
    )
    meta = read_json(run / "experiment.json")
    _check(meta["phase"] == "audited", "independent audit has not finished")
    _one(meta["groups"], group)
    group_dir = run / "groups" / group
    state = read_json(group_dir / "state.json")
    audit = read_json(group_dir / "audit.json")
    lock = state["locked"]
    _check(
        _same(state["audit"], audit)
        and _same(audit["locked"], lock)
        and audit["status"] == "complete"
        and audit["seed_commitment"] == meta["commitment"]
        and commit_seed(audit["decimal_seed"]) == meta["commitment"],
        "missing or inconsistent independent audit",
    )
    validate_lineage(state)
    checked_measurement(audit["evaluation"], state["objective"])
    public, anchor = _verified_delivery(
        run, group, meta, state, delivery, expected_sha256
    )
    baseline = state["baseline"]["evaluation"]
    outcome, reason, fallback, effective = classify_acceptance(
        audit, lock, baseline["cost"]
    )
    _check(
        outcome == "passed" or (outcome == "failed" and fallback),
        "audit does not establish a retained implementation",
    )
    reading = audit["evaluation"]
    _check(
        public["outcome"] == outcome
        and public["reason_code"] == reason
        and public["cost"] == effective
        and public["retained"] == audit["retained"]
        and public["sample_count"] == audit["frame_pairs"]
        and public["sample_set_hash"] == reading["diagnostics"]["sample_set_hash"]
        and all(
            _same(public["evaluation"][k], reading[k])
            for k in ("passes", "exact", "cost", "error")
        ),
        "delivery and private audit disagree",
    )
    original, candidates, selected = _development(state)
    task, policy, identity = (
        original["task"],
        original["policy"],
        state["identity"]["gate"],
    )
    held = _evidence(reading, "audit", identity)
    _check(
        selected.get("profile", "strict") == held.get("profile", "strict"),
        "locked quality profile changed during audit",
    )
    _check(
        audit["frame_pairs"] == held["quality"]["count"]
        and set(original["inputs"]).isdisjoint(held["inputs"]),
        "holdout count mismatch or overlap with development RAW frames",
    )
    for field in ("cmodel_sha256", "value_decimal"):
        _check(
            selected["area"][field] == held["area"][field],
            "locked CModel or prediction changed on audit",
        )
    comparison = compare(original["area"], held["area"], task["target_reduction_pct"])
    fixture = original["area"]["fixture"]
    options = portfolio(original, candidates, lock["id"])
    status = assess_profile(
        task,
        held["quality"],
        held["area"],
        stage="audit",
        existing_passes=held["existing_passes"],
        profile=held.get("profile", "strict"),
    )
    if outcome != "passed":
        decision = reason
    elif audit["retained"] == "original":
        decision = "retained_original"
    elif not comparison["passed"]:
        decision = "area_shortfall"
    elif not status["strict_passes"] or not selected["quality"]["passes"]:
        _check(
            status["active_profile"]["id"] != "strict",
            "quality exception lacks an authorized tier",
        )
        decision = "authorized_tradeoff"
    else:
        decision = "target_met"
    result = {
        "version": 1,
        "scope": "fixture" if fixture else "cmodel_prediction",
        "fixture": fixture,
        "group": group,
        "decision": decision,
        "target_met": decision == "target_met",
        "approval_met": decision in ("target_met", "authorized_tradeoff"),
        "strict_quality_passed": status["strict_passes"],
        "active_profile": status["active_profile"],
        "ranking_cost": reading["cost"],
        "portfolio": options,
        "locked_id": lock["id"],
        "retained_id": audit["retained"],
        "quality": held["quality"],
        "ip_checks_passed": held["existing_passes"],
        "audit_passed": outcome == "passed",
        "area": comparison,
        "baseline_area": original["area"],
        "candidate_area": held["area"],
        "retained_saving_pct": 0
        if audit["retained"] == "original"
        else comparison["saving_pct"],
        "task": task,
        "policy": policy,
        "delivery_sha256": anchor,
        "protocol_sha256": meta["protocol_hash"],
        "evidence_sha256": {
            "baseline": original["sha256"],
            "locked": selected["sha256"],
            "audit": held["sha256"],
        },
    }
    return {**result, "report_sha256": digest(result)}


def from_run(run, group="single-01", *, delivery=None, expected_sha256=None):
    """Read a local auto run and its verified delivery. Never reopen the holdout.

    expected_sha256 optionally pins the original Workflow SHA256SUMS digest
    held by a separate custodian. It is not a signature on the private report.
    """
    run = Path(run).resolve()
    delivery = (
        Path(delivery)
        if delivery is not None
        else run.with_name(run.name + "-delivery")
    )
    try:
        return _build(run, group, delivery, expected_sha256)
    except (
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        OverflowError,
        RecursionError,
    ) as exc:
        raise ValueError("incomplete or malformed Bayer workflow evidence") from exc
