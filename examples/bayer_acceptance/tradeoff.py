"""Frozen PSNR concessions, independent of the native area measurement.

The unchanged Workflow 4.1 engine minimizes a declared ranking cost. Paying an
additive reserve for an approved tier makes it compete directly with stricter
routes. The measured prediction is kept separately and is never discounted.
"""

from decimal import Decimal, InvalidOperation
from fractions import Fraction
from math import gcd, isfinite
import re


def _amount(value, *, text=False):
    if (text and not isinstance(value, str)) or (
        not text and type(value) not in (float, int)
    ):
        raise ValueError("invalid numeric tradeoff field")
    try:
        decimal = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("invalid numeric tradeoff field") from None
    if not decimal.is_finite() or abs(decimal.as_tuple().exponent) > 1000:
        raise ValueError("tradeoff number out of range")
    return Fraction(decimal)


def _strict():
    return {
        "id": "strict",
        "psnr_gt_db": 50,
        "min_saving_pct": 0,
        "reserve_pp": 0,
        "authorized": True,
    }


def validate_tradeoff(task):
    """Profiles are opt-in. No profile may relax a non-PSNR requirement."""
    if "tradeoff" not in task:
        return
    spec = task["tradeoff"]
    if not isinstance(spec, dict) or set(spec) != {
        "baseline_value_decimal",
        "profiles",
    }:
        raise ValueError("invalid tradeoff configuration")
    rows = spec["profiles"]
    if not isinstance(rows, list) or len(rows) > 12:
        raise ValueError("invalid tradeoff profiles")
    previous, minimum, reserve = 50, _amount(task["target_reduction_pct"]), 0
    names = {"strict"}
    for row in rows:
        if not isinstance(row, dict) or row.keys() != _strict().keys():
            raise ValueError("invalid tradeoff profile fields")
        name = row["id"]
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name)
            or name in names
            or type(row["authorized"]) is not bool
        ):
            raise ValueError(
                "invalid or duplicate tradeoff profile id or authorization"
            )
        names.add(name)
        db = _amount(row["psnr_gt_db"])
        saving, price = _amount(row["min_saving_pct"]), _amount(row["reserve_pp"])
        if not (
            0 < db < previous
            and (db * 10).denominator == 1
            and minimum <= saving < 100
            and reserve < price < saving
        ):
            raise ValueError(
                "profiles must lower PSNR in tenths and increase area requirements and reserve"
            )
        previous, minimum, reserve = db, saving, price
    base = spec["baseline_value_decimal"]
    if base is not None:
        if not 0 < _amount(base, text=True) <= 2**53 - 1:
            raise ValueError("invalid baseline prediction")
    elif any(r["authorized"] for r in rows):
        raise ValueError("an authorized profile requires a frozen baseline prediction")


def _profiles(task):
    return [_strict(), *task.get("tradeoff", {}).get("profiles", [])]


def uses_reserve(task):
    return any(row["authorized"] for row in _profiles(task)[1:])


def _errors(quality):
    """Read the original, per-frame required PSNR values without averaging."""
    peak = (1 << quality["bit_depth"]) - 1
    for frame in quality["frames"]:
        for name, metric in frame["metrics"].items():
            if name.split(".")[0] != "psnr" or not metric["required"]:
                continue
            if "sse" not in metric and "samples" not in metric:
                # Supports earlier strict-only private reports. No exceptions
                # can be authorized from a rounded display.
                yield name, metric, None
                continue
            sse, n = metric["sse"], metric["samples"]
            if (
                type(sse) is not int
                or type(n) is not int
                or n <= 0
                or not 0 <= sse <= peak * peak * n
            ):
                raise ValueError("invalid PSNR evidence")
            yield name, metric, Fraction(sse, peak * peak * n)


def _above(ratio, db, metric):
    if ratio is None:
        if db != 50:
            raise ValueError("relaxed PSNR requires exact integer error evidence")
        return metric["passes"] is True
    # 10 log10(E / SSE) > k/10 iff E^100 > SSE^100 * 10^k.
    # Reduce the exponents first (e.g. 50 dB uses only one integer product).
    k = int(_amount(db) * 10)
    common = gcd(k, 100)
    power = 100 // common
    return ratio.denominator**power > ratio.numerator**power * 10 ** (k // common)


def _hard_reasons(quality, existing_passes):
    reasons = set()
    if not existing_passes:
        reasons.add("ip_checks")
    if quality["failures"].get("coverage"):
        reasons.add("coverage")
    if not quality["frames"] or quality["failures"].get("input"):
        reasons.add("input")
    for frame in quality["frames"]:
        for name, metric in frame["metrics"].items():
            if name.split(".")[0] != "psnr" and metric.get("passes") is False:
                reasons.add(name)
    for name, metric in quality["metrics"].items():
        if name.split(".")[0] != "psnr" and metric.get("passes") is False:
            reasons.add(name)
    return sorted(reasons)


def assess_profile(
    task, quality, area, *, profile="strict", existing_passes=True, stage="development"
):
    """Evaluate the declared tier only. Never change the strict quality object."""
    validate_tradeoff(task)
    options = {row["id"]: row for row in _profiles(task)}
    if (
        not isinstance(profile, str)
        or profile not in options
        or stage not in ("development", "baseline", "audit")
        or (stage == "baseline" and profile != "strict")
    ):
        raise ValueError("invalid declared profile or stage")
    requested = options[profile]
    active = requested if requested["authorized"] else options["strict"]
    base = task.get("tradeoff", {}).get("baseline_value_decimal")
    original = _amount(base, text=True) if base is not None else None
    raw = _amount(area["value_decimal"], text=True)
    if (
        type(area["value"]) not in (int, float)
        or not 0 < raw <= 2**53 - 1
        or float(raw) != area["value"]
    ):
        raise ValueError("invalid original-precision area prediction")
    if stage == "baseline" and original is not None and raw != original:
        raise ValueError("measured baseline differs from the approved prediction")
    price = _amount(active["reserve_pp"])
    cost = float(raw + (original * price / 100 if price else 0))
    if not isfinite(cost) or not 0 < cost <= 2**53 - 1:
        raise ValueError("ranking cost outside Workflow range")
    errors = list(_errors(quality))
    if not errors:
        raise ValueError("missing required per-frame PSNR")
    strict_failed = [name for name, m, r in errors if not _above(r, 50, m)]
    hard = _hard_reasons(quality, existing_passes)
    if not quality["passes"] and not strict_failed and not hard:
        hard.append("unclassified_quality_failure")
    failed = [name for name, m, r in errors if not _above(r, active["psnr_gt_db"], m)]
    enough = active["id"] == "strict" or 100 * (original - raw) >= original * _amount(
        active["min_saving_pct"]
    )
    return {
        "requested_profile": profile,
        "active_profile": dict(active),
        "passes": not (hard or failed) and enough,
        "strict_passes": not (hard or strict_failed) and quality["passes"] is True,
        "hard_passes": not hard,
        "cost": cost,
        "psnr_violations": len(failed),
        "strict_psnr_failures": sorted(set(strict_failed)),
        "hard_failures": hard,
        "minimum_saving_met": enough,
    }


def _worst(quality):
    metrics = [
        (m["db"], name)
        for name, m in quality["metrics"].items()
        if name.split(".")[0] == "psnr" and m["required"] and m["db"] is not None
    ]
    return min(metrics, default=(None, "psnr"))


def _sse_repair(quality, errors):
    """Largest fractional error reduction needed in a required frame/channel."""
    if any(ratio is None for _, _, ratio in errors):
        return None
    peak = (1 << quality["bit_depth"]) - 1
    needed = Fraction(0)
    for _, metric, _ in errors:
        energy = peak * peak * metric["samples"]
        allowed = (energy - 1) // 100_000
        if metric["sse"] > allowed:
            needed = max(needed, Fraction(metric["sse"] - allowed, metric["sse"]))
    return float(100 * needed)


def portfolio(original, attempts, selected_id):
    """Find representative options on development data only, before looking at audit.

    Each input is an (id, Bayer evidence) pair. This is descriptive: the
    official single lock is checked independently by Workflow.
    """
    task = original["task"]
    target = _amount(task["target_reduction_pct"])
    options = {row["id"]: row for row in _profiles(task)}
    floor = list(options.values())[-1]["psnr_gt_db"]
    base = _amount(original["area"]["value_decimal"], text=True)
    rows = []
    for identity, data in attempts:
        profile = data.get("profile", "strict")
        requested = options[profile]
        quality, area = data["quality"], data["area"]
        decision = assess_profile(
            task,
            quality,
            area,
            profile=profile,
            existing_passes=data["existing_passes"],
        )
        raw = _amount(area["value_decimal"], text=True)
        saving = 100 * (base - raw) / base
        db, metric = _worst(quality)
        readings = list(_errors(quality))
        in_range = all(_above(r, floor, m) for _, m, r in readings)
        fits = all(_above(r, requested["psnr_gt_db"], m) for _, m, r in readings)
        reasons = [*decision["hard_failures"], *decision["strict_psnr_failures"]]
        if not requested["authorized"]:
            reasons.append("not_authorized")
        if not fits:
            reasons.append("below_profile")
        if not in_range:
            reasons.append("below_floor")
        if saving < _amount(requested["min_saving_pct"]):
            reasons.append("insufficient_saving")
        # A reserve is a hypothetical selection price for a disabled profile.
        reserve = _amount(requested["reserve_pp"])
        rows.append(
            {
                "id": identity,
                "profile": profile,
                "authorized": requested["authorized"],
                "eligible": decision["passes"]
                and decision["cost"] < original["area"]["value"],
                "strict_passes": decision["strict_passes"],
                "hard_passes": decision["hard_passes"],
                "saving_pct": float(saving),
                "area_headroom_pp": float(saving - target),
                "strict_sse_repair_pct": _sse_repair(quality, readings),
                "worst_psnr_db": db,
                "worst_psnr_metric": metric,
                "psnr_deficit_db": max(0, 50 - db) if db is not None else 0,
                "reserve_pp": float(reserve),
                "net_saving_pct": float(saving - reserve),
                "frontier": False,
                "reasons": reasons,
                "within_floor": in_range,
                "_saving": saving,
                "_db": float("inf") if db is None else db,
                "_mae": quality["error"]["mae"],
            }
        )
    # A lower cost and a higher worst PSNR are both preferable. The other
    # specialists are independent hard vetoes; no weighted sum hides them.
    feasible = [
        r for r in rows if r["hard_passes"] and r["within_floor"] and r["_saving"] > 0
    ]
    by_area = sorted(
        feasible, key=lambda r: (-r["_saving"], -r["_db"], r["_mae"], r["id"])
    )
    best_db = -float("inf")
    for row in by_area:
        if row["_db"] > best_db:
            row["frontier"] = True
            best_db = row["_db"]
        else:
            row["reasons"].append("dominated")
    strict = next((r for r in by_area if r["strict_passes"]), None)
    best_quality = min(
        (r for r in by_area if r["_saving"] >= target),
        key=lambda r: (-r["_db"], -r["_saving"], r["_mae"], r["id"]),
        default=None,
    )
    strict_saving = strict["_saving"] if strict else 0
    frontier = [row for row in reversed(by_area) if row["frontier"]]
    steps = [
        {
            "from_id": left["id"],
            "to_id": right["id"],
            "extra_saving_pp": float(right["_saving"] - left["_saving"]),
            # A sample-exact point has infinite PSNR; no finite delta exists.
            "psnr_loss_db": left["_db"] - right["_db"]
            if isfinite(left["_db"])
            else None,
        }
        for left, right in zip(frontier, frontier[1:])
    ]
    for row in rows:
        row["extra_vs_strict_pp"] = float(row["_saving"] - strict_saving)
        for field in ("_saving", "_db", "_mae"):
            del row[field]
    recommendation = (
        "strict_target_available"
        if strict and strict_saving >= target
        else "repair_psnr_first"
        if best_quality
        else "seek_new_structure"
    )
    return {
        "candidates": rows,
        "development_advice": recommendation,
        "strict_best_id": strict["id"] if strict else "original",
        "target_best_quality_id": best_quality["id"] if best_quality else None,
        "max_saving_id": by_area[0]["id"] if by_area else None,
        "frontier_ids": [row["id"] for row in frontier],
        "steps": steps,
        "strict_shortfall_pp": float(max(0, target - strict_saving)),
        "target_pct": float(target),
        "selected_id": selected_id,
    }
