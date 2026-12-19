"""Compare qualified policies on matched workpoints, not on pooled raw repeats."""

from collections import defaultdict
from math import floor, fsum, sqrt
from statistics import mean, variance

from ispopt.explore.engine import fingerprint


def research_conditions(lead):
    """Use the same preflight and delivery matching rules for research inputs."""
    return {
        "version": lead.get("version"),
        "briefHash": lead.get("briefHash"),
        "maxActionsPerRound": lead.get("maxActionsPerRound"),
        "developmentProbes": lead.get("developmentProbes", False),
        "developmentInterventions": lead.get("developmentInterventions", False),
        "roles": {
            role: [value["kind"], value.get("strategyFingerprint")]
            if isinstance(value, dict)
            else [value, None]
            for role, value in lead.get("providers", {}).items()
        },
    }


def stratum(card, profile):
    """Freeze everything shared by the two policies; exclude library and search policy."""
    lead = card.get("leadResearch") or {}
    identity = card["identity"]
    return fingerprint(
        {
            "workpoint": profile,
            "inputs": {
                k: identity.get(k)
                for k in (
                    "sources",
                    "baselineHash",
                    "objectiveHash",
                    "evaluatorHash",
                    "workerHash",
                )
            },
            "settings": {
                k: card.get(k)
                for k in (
                    "selection",
                    "provider",
                    "quality",
                    "executionPolicy",
                    "budget",
                    "assurance",
                )
            },
            "research": research_conditions(lead),
        }
    )


def _quality(rows):
    systems = [system for row in rows for _, system, _ in row["pairs"]]
    return (
        mean(int(not system["exact"]) for system in systems),
        *(
            summary(system["error"][key] for system in systems)
            for key in ("mae", "p99", "max")
            for summary in (mean, max)
        ),
    )


def _regressed(candidate, fallback):
    return any(
        a > b for a, b in zip(_quality(candidate), _quality(fallback), strict=True)
    )


def _saving(row):
    # The direct arm can itself improve or deteriorate. Compare retained savings
    # between systems as well as preserving the absolute gates against direct.
    return mean(system["saving_pp"] for _, system, _ in row["pairs"])


def _interval(effects, terms, critical):
    """Equal-stratum mean and a Welch–Satterthwaite interval for a fixed grid."""
    center = mean(effects)
    total = fsum(v for v, _ in terms)
    if not total:
        return center, [center, center], None
    # Normalizing first also handles tiny, nonzero variances without squaring
    # them into a zero denominator.
    denominator = fsum((v / total) ** 2 / df for v, df in terms)
    # Round down to a tabulated degree of freedom for a conservative critical value.
    df = max(1, min(len(critical) - 1, floor(1 / denominator)))
    radius = critical[df] * sqrt(total) / len(effects)
    return center, [center - radius, center + radius], df


def compare(candidate, fallback, critical):
    """Only call after both absolute release gates and sample-uniqueness checks pass."""
    result = {
        "metric": "equal_workpoint_retained_system_saving_difference_pp",
        "passed": False,
        "gaps": [],
        "matched_workpoints": 0,
        "paired_workpoints": 0,
        "independent_workpoints": 0,
        "mean_pp": None,
        "ci95_pp": None,
        "critical_df": None,
        "families": [],
        "workpoints": [],
    }
    gaps = set()
    arms = []
    owners, commitments = {}, {}
    for rows in (candidate, fallback):
        cells = defaultdict(dict)
        for row in rows:
            key, sample = row["stratum"], row["sample_set"]
            if (
                not sample
                or sample in cells[key]
                or owners.setdefault(sample, key) != key
            ):
                gaps.add("sample_set_workpoint_conflict")
            for seal in row["commitments"]:
                if commitments.setdefault(seal, sample) != sample:
                    gaps.add("holdout_sample_identity_conflict")
            cells[key][sample] = row
        arms.append(cells)
    left, right = arms
    if not left or left.keys() != right.keys():
        gaps.add("unmatched_workpoints_or_protocols")
    effects, terms = [], []
    families = defaultdict(list)
    for key in sorted(left.keys() & right.keys()):
        a, b = left[key], right[key]
        if len(a) != len(b) or len(a) < 2:
            gaps.add("unbalanced_independent_deliveries")
            continue
        overlap = a.keys() & b.keys()
        if overlap and a.keys() != b.keys():
            gaps.add("partially_paired_sample_sets")
            continue
        if overlap:
            result["paired_workpoints"] += 1
            groups = [[_saving(a[sample]) - _saving(b[sample]) for sample in sorted(a)]]
            worse = any(_regressed([a[sample]], [b[sample]]) for sample in a)
        else:
            result["independent_workpoints"] += 1
            groups = [[_saving(row) for row in arm.values()] for arm in (a, b)]
            worse = _regressed(a.values(), b.values())
        if worse:
            gaps.add("incumbent_quality_regression")
        terms.extend((variance(group) / len(group), len(group) - 1) for group in groups)
        delta = mean(groups[0]) - (mean(groups[1]) if len(groups) == 2 else 0)
        relative = mean(r["cluster_delta_pp"] for r in a.values()) - mean(
            r["cluster_delta_pp"] for r in b.values()
        )
        effects.append(delta)
        profile = next(iter(a.values()))["workpoint"]
        result["workpoints"].append(
            {
                **{
                    k: profile[k]
                    for k in (
                        "moduleId",
                        "originalFamilyHash",
                        "bitDepth",
                        "width",
                        "height",
                        "resolutionClass",
                    )
                    if k in profile
                },
                "stratum": key,
                "design": "paired" if overlap else "independent",
                "deliveries_per_strategy": len(a),
                "candidate_saving_pp": mean(_saving(row) for row in a.values()),
                "fallback_saving_pp": mean(_saving(row) for row in b.values()),
                "difference_pp": delta,
                "change_in_advantage_over_direct_pp": relative,
                "quality_regression": worse,
            }
        )
        families[profile["moduleId"], profile["originalFamilyHash"]].append(
            (delta, relative)
        )
    result["matched_workpoints"] = len(effects)
    # Never summarize a convenient subset of a mismatched or ambiguous grid.
    if effects and not gaps - {"incumbent_quality_regression"}:
        center, interval, df = _interval(effects, terms, critical)
        result.update(mean_pp=center, ci95_pp=interval, critical_df=df)
        if interval[0] <= 0:
            gaps.add("incumbent_improvement_not_established")
        for (module, family), readings in sorted(families.items()):
            retained = mean(v for v, _ in readings)
            advantage = mean(v for _, v in readings)
            result["families"].append(
                {
                    "moduleId": module,
                    "originalFamilyHash": family,
                    "workpoints": len(readings),
                    "mean_pp": retained,
                    "change_in_advantage_over_direct_pp": advantage,
                }
            )
            if retained < 0 or advantage < 0:
                gaps.add("incumbent_family_regression")
    result.update(passed=not gaps and bool(effects), gaps=sorted(gaps))
    return result
