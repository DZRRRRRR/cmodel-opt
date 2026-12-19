"""Development inputs that influenced a strategy, independent of catalog trimming."""

from .study_evidence import _digest

_IDENTITIES = ("families", "originals", "baselines")


def validate(lineage):
    """Accept legacy objects for readers, while validating all supplied identities."""
    if (
        type(lineage) is not dict
        or not {"complete", "families", "originals"}
        <= lineage.keys()
        <= {"complete", *_IDENTITIES}
        or type(lineage["complete"]) is not bool
    ):
        raise ValueError("invalid research lineage")
    for name in _IDENTITIES:
        if name not in lineage:
            continue
        values = lineage[name]
        if (
            type(values) is not list
            or not all(map(_digest, values))
            or values != sorted(set(values))
            or (lineage["complete"] and not values)
        ):
            raise ValueError("invalid research lineage identities")


def complete(lineage):
    """A historical completeness bit without baseline identities is insufficient."""
    if lineage is None:
        return False
    validate(lineage)
    return lineage["complete"] and all(lineage.get(name) for name in _IDENTITIES)


def merge(sources):
    """Unknown ancestors remain unknown, even when no program survived selection."""
    known = {name: set() for name in _IDENTITIES}
    all_complete = True
    for source in sources:
        if source is None:
            all_complete = False
            continue
        all_complete &= complete(source)
        for name in known:
            known[name].update(source.get(name, ()))
    return {
        "complete": bool(all_complete and all(known.values())),
        **{name: sorted(values) for name, values in known.items()},
    }


def development(card):
    """Use only the verified task card. Never look at holdout results or seeds."""
    profile = card.get("qualification") or {}
    if profile.get("dataSplit") == "unseen-module":
        raise ValueError("unseen qualification modules are reserved for evaluation")
    family, original, baseline = identities(card)
    current = {
        "complete": profile.get("dataSplit") == "development-module"
        and _digest(family)
        and _digest(original)
        and _digest(baseline),
        "families": [family] if _digest(family) else [],
        "originals": [original] if _digest(original) else [],
        "baselines": [baseline] if _digest(baseline) else [],
    }
    lead = card["leadResearch"]
    if "libraryHash" in lead:
        return merge([current, lead.get("libraryLineage")])
    return current


def identities(card):
    identity = card.get("identity", {})
    profile = card.get("qualification") or {}
    return (
        profile.get("originalFamilyHash"),
        identity.get("sources", {}).get("original"),
        identity.get("baselineHash"),
    )


def qualification_gap(card):
    """A claimed unseen family must be disjoint from all contributing projects."""
    lead = card.get("leadResearch") or {}
    if "libraryHash" not in lead:
        return None
    lineage = lead.get("libraryLineage")
    current = identities(card)
    if not complete(lineage) or not all(map(_digest, current)):
        return "requires_complete_research_lineage"
    if any(
        item in lineage[name] for name, item in zip(_IDENTITIES, current, strict=True)
    ):
        return "research_evaluation_overlap"
    return None
