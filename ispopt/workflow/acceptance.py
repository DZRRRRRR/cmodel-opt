"""Pure classification of a workflow acceptance ledger record."""

from math import isfinite
import re


def ident(value):
    return (
        value
        if isinstance(value, str) and re.fullmatch(r"(?:original|c[0-9]{3,8})", value)
        else None
    )


def number(value):
    if type(value) is int:
        return value if 0 <= value <= 2**53 - 1 else None
    return value if type(value) is float and isfinite(value) and value >= 0 else None


def positive_samples(audit):
    value = audit.get("frame_pairs")
    return value if type(value) is int and 0 < value <= 2**53 - 1 else None


AUDIT_REASON_CODES = {
    "locked and audit costs differ": "cost_mismatch",
    "holdout quality failed": "quality_failed",
    "locked exact track differs on holdout": "exact_required",
}


def classify_acceptance(audit, lock, baseline):
    """Return outcome, public reason code, trusted rollback flag, and effective cost."""
    locked_id = ident(lock.get("id"))
    final = ident(audit.get("retained"))
    recorded_cost = number(audit.get("retained_cost"))
    lock_cost = number(lock.get("cost"))
    status = audit.get("status")
    fallback = locked_id not in (None, "original") and final == "original"
    trusted_fallback = fallback and bool(baseline) and recorded_cost == baseline
    raw_lock = audit.get("locked")
    if raw_lock is not None and (
        not isinstance(raw_lock, dict)
        or any(
            raw_lock.get(field) != lock.get(field)
            for field in ("id", "hash", "cost", "require_exact")
        )
    ):
        return "unverified", "incomplete_evidence", False, None
    raw_evaluation = audit.get("evaluation")
    evaluation = raw_evaluation if isinstance(raw_evaluation, dict) else {}
    errors = evaluation.get("error")
    errors = errors if isinstance(errors, dict) else {}
    measured_errors = tuple(number(errors.get(key)) for key in ("mae", "p99", "max"))
    measured_cost = number(evaluation.get("cost"))
    reason = audit.get("reason")
    reason = AUDIT_REASON_CODES.get(reason) if isinstance(reason, str) else None
    if status in ("failed", "interrupted"):
        outcome, reason = (
            ("execution_error", "audit_execution_failed")
            if status == "failed"
            else ("interrupted", "audit_interrupted")
        )
    elif reason:
        outcome = "failed"
    elif (
        lock_cost is not None
        and measured_cost is not None
        and lock_cost != measured_cost
    ):
        outcome, reason = "failed", "cost_mismatch"
    elif evaluation.get("passes") is False:
        outcome, reason = "failed", "quality_failed"
    elif lock.get("require_exact") is True and evaluation.get("exact") is False:
        outcome, reason = "failed", "exact_required"
    elif evaluation.get("exact") is True and any(
        value not in (None, 0) for value in measured_errors
    ):
        outcome, reason = "failed", "inconsistent_exact"
    elif trusted_fallback:
        outcome, reason = "failed", "retained_original"
    elif (
        status == "complete"
        and locked_id is not None
        and final == locked_id
        and bool(lock_cost)
        and lock_cost == measured_cost == recorded_cost
        and (locked_id != "original" or recorded_cost == baseline)
        and evaluation.get("passes") is True
        and positive_samples(audit) is not None
        and None not in measured_errors
        and type(evaluation.get("exact")) is bool
        and (lock.get("require_exact") is not True or evaluation.get("exact") is True)
    ):
        return "passed", None, False, recorded_cost
    else:
        outcome, reason = "unverified", "incomplete_evidence"
    return outcome, reason, trusted_fallback, baseline if trusted_fallback else None
