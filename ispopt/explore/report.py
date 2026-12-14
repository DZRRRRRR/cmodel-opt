"""Render the report ledger as a bounded Markdown summary."""

import html
from itertools import groupby
import re


_COMPONENTS = ("logic", "routing", "memory", "traffic")
_LABELS = {
    "exact": "Pass, sample-exact",
    "bounded": "Pass, within limits",
    "quality_failed": "Quality failed",
    "error": "Evaluation error",
    "duplicate": "Duplicate",
    "invalid": "Invalid",
    "reserved": "Pending evaluation",
}
_CREDENTIAL = re.compile(
    r"""(?ix)\b(?:authorization|api[_ -]?key|token|password|credential|secret|(?:decimal[_ -])?seed
        |[a-z][a-z0-9_]*(?:_api_key|_access_key(?:_id)?|_token|_password|_secret))
        ["']?\s*[:=]\s*(?:(?:bearer|basic)\s+)?(?:'[^']*'|"[^"]*"|[^\s,;|}\]]+)"""
)
_BEARER = re.compile(
    r"(?i)\bbearer\s+\S+|\b(?:sk-[\w-]{8,}|gh[pousr]_[\w-]{8,}|github_pat_[\w-]+)"
)
_URL = re.compile(r"(?i)\b(?:https?|file|ssh)://[^\s<>\"'`|]+")
_PATH_ROOT = r"(?:[A-Za-z]:[/\\]|\\\\|~?\.{0,2}/|~?\.{1,2}\\)"
_PATH = re.compile(
    r"""(?<![\w/\\<])(?:["'`]"""
    + _PATH_ROOT
    + r"""[^"'`]+["'`]|"""
    + _PATH_ROOT
    + r"""[^\s"'`<>|;,)\]]+)"""
)
_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
_MARKDOWN = str.maketrans({c: f"&#{ord(c)};" for c in "\\`*_{}[]()#+!|~$=:"})


def _text(value, limit=210):
    if not isinstance(value, str):
        return "—"
    value = _CONTROL.sub("", value)
    value = _CREDENTIAL.sub("(redacted)", value)
    value = _BEARER.sub("(redacted)", value)
    value = _URL.sub("(redacted URL)", value)
    value = _PATH.sub("(redacted path)", value)
    value = " ".join(value.split())
    if len(value) > limit:
        value = value[: limit - 1] + "…"
    return html.escape(value, quote=False).translate(_MARKDOWN)


def _num(value):
    if type(value) is int:
        return f"{value:,}"
    if type(value) is float:
        return f"{value:.5g}"
    return "—"


def _errors(evaluation):
    errors = evaluation.get("error", {})
    return " / ".join(_num(errors.get(key)) for key in ("mae", "p99", "max"))


def _components(evaluation):
    return evaluation.get("diagnostics", {}).get("resource_components", {})


def _component_cell(value, original):
    base = _num(value)
    if type(value) is int and type(original) is int and value != original:
        return f"{base} ({value - original:+,})"
    return base


def _cost_cell(cost, original):
    label = _num(cost)
    if type(cost) in (int, float) and type(original) in (int, float) and original > 0:
        return f"{label} ({(cost - original) / original:+.2%})"
    return label


def _failures(evaluation):
    rows = evaluation.get("diagnostics", {}).get("quality_failures", [])
    notes = [
        f"{_text(row.get('measure'), 90)} observed {_num(row.get('observed'))}, "
        f"limit {_num(row.get('limit'))}"
        for row in rows[:3]
        if isinstance(row, dict)
    ]
    if len(rows) > 3:
        notes.append(f"{len(rows) - 3} more recorded")
    return " · ".join(notes)


def _candidate_note(row):
    duplicates = row.get("duplicate_of")
    if duplicates:
        return f"Same graph as {_text(duplicates)}."
    if failures := _failures(row.get("evaluation", {})):
        return failures + "."
    guidance = row.get("failure_guidance", {})
    reason = row.get("reason")
    if not guidance and not reason:
        return ""
    details = []
    if guidance.get("stage"):
        details.append(_text(guidance["stage"], 40))
    if reason:
        details.append(_text(reason))
    elif guidance.get("advice"):
        details.append(_text(guidance["advice"]))
    return " · ".join(details)


def _round_rows(rows, original_cost, original_components):
    lines = [
        "| Slot | Candidate | Parent | Result | Cost (vs original) | Logic | Routing | Memory | Traffic | MAE / P99 / max |",
        "|---:|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    notes = []
    for row in rows:
        evaluation = row.get("evaluation", {})
        parts = _components(evaluation)
        fields = [
            _num(row.get("slot")),
            _text(row.get("id")),
            _text(row.get("parent")),
            _LABELS.get(row.get("category"), "—"),
            _cost_cell(evaluation.get("cost"), original_cost),
            *(
                _component_cell(parts.get(k), original_components.get(k))
                for k in _COMPONENTS
            ),
            _errors(evaluation),
        ]
        lines.append("| " + " | ".join(fields) + " |")
        note = _candidate_note(row)
        hypothesis = row.get("hypothesis")
        if hypothesis or note:
            notes.append(
                f"- **{fields[1]}** "
                + " ".join(
                    filter(None, (_text(hypothesis) if hypothesis else "", note))
                )
            )
    if notes:
        lines.extend(["", *notes])
    return lines


def _frontiers(report):
    lines = ["## Development frontiers", ""]
    for lane, label in (
        ("exact", "Sample-exact"),
        ("bounded", "Within quality limits"),
    ):
        row = report.get("best", {}).get(lane)
        if row:
            data = row.get("evaluation", {})
            lines.append(
                f"- **{label}** {_text(row.get('id'))}, "
                f"cost {_cost_cell(data.get('cost'), report.get('baseline_cost'))}, "
                f"MAE / P99 / max {_errors(data)}."
            )
        else:
            lines.append(f"- **{label}** No passing candidate yet.")
    return lines


def _acceptance(report):
    lines = ["## Lock and independent acceptance", ""]
    lock = report.get("locked")
    if lock:
        digest = lock.get("hash", "")
        sha = f"`{digest}`" if re.fullmatch(r"[0-9a-f]{64}", digest) else "—"
        lines.extend(
            [
                f"Locked **{_text(lock.get('id'))}** at {_num(lock.get('cost'))} proxy points "
                f"using {_text(lock.get('policy'))}.",
                f"Graph SHA-256 {sha}.",
                "",
            ]
        )
        if lock.get("require_exact"):
            lines.extend(["Acceptance requires sample-exact output.", ""])
    else:
        lines.extend(["Selection is open.", ""])
    audit = report.get("audit")
    if not lock or not audit:
        return [*lines, "Independent acceptance has not run."]
    if audit.get("status") == "running":
        return [*lines, "Independent acceptance is in progress."]
    evaluation = audit.get("evaluation", {})
    retained = audit.get("retained")
    reason = audit.get("reason")
    if retained and retained != lock.get("id"):
        verdict = f"Rolled back to **{_text(retained)}**."
    elif reason or audit.get("status") != "complete":
        verdict = "Independent acceptance did not pass."
    else:
        verdict = f"Accepted and retained **{_text(retained)}**."
    lines.append(verdict)
    if retained:
        lines.extend(
            [
                "",
                f"Retained cost {_cost_cell(audit.get('retained_cost'), report.get('baseline_cost'))}.",
            ]
        )
    if reason:
        lines.extend(["", f"Reason {_text(reason)}."])
    if evaluation:
        count = audit.get("frame_pairs")
        metrics = evaluation.get("diagnostics", {}).get("scene_metrics", {})
        scope = (
            f" across {len(metrics) - 1} synthetic scene classes"
            if "overall" in metrics and len(metrics) > 1
            else ""
        )
        lines.extend(
            [
                "",
                f"Independent sample {_num(count)} frame pairs{scope}.",
                f"Locked graph MAE / P99 / max against original {_errors(evaluation)}.",
            ]
        )
        if failures := _failures(evaluation):
            lines.extend(["", f"Failed gates {failures}."])
    return lines


def markdown(report):
    """Render public findings without serializing the internal report object."""
    original = report.get("baseline_cost")
    baseline = _components(report.get("baseline_evaluation", {}))
    lines = [
        f"# Exploration report for {_text(report.get('task'))}",
        "",
        f"Phase {_text(report.get('phase'))}. "
        f"Completed rounds {_num(report.get('completed_rounds'))} / {_num(report.get('round_limit'))}. "
        f"Slots used {_num(report.get('attempted_slots'))}.",
        f"Original cost {_num(original)} proxy points.",
    ]
    if baseline:
        lines.append(
            "Original resource breakdown "
            + ", ".join(f"{key} {_num(baseline.get(key))}" for key in _COMPONENTS)
            + "."
        )
    development = report.get("objective", {}).get("development", {})
    scenes = development.get("scenes")
    sequences = development.get("sequences_per_scene")
    if scenes and type(sequences) is int:
        lines.append(
            f"Development sample {len(scenes)} synthetic scene classes, "
            f"{sequences} sequences per scene, plus fixed probes."
        )
    lines.extend(
        [
            "",
            "Resource scores are LLVM schedule proxies. Quality errors use 10-bit code values.",
        ]
    )
    for number, rows in groupby(
        report.get("attempts", []), key=lambda row: row.get("round")
    ):
        lines.extend(["", f"## Round {_num(number)}", ""])
        lines.extend(_round_rows(rows, original, baseline))
    lines.extend(["", *_frontiers(report), "", *_acceptance(report)])
    return "\n".join(lines) + "\n"
