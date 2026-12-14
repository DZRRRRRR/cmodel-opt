"""Plan independent experiments from active dependencies and measured resource pressure."""

from collections import Counter, defaultdict
from math import ceil
import re

from ispopt.explore import planner as shared


INSTRUCTIONS = """Trace the chosen cut's ordered operands, node C bodies, effective consumers and required behavior before proposing a rewrite. A cut is an opportunity, not a prescribed operator. You may invent any valid DAG. The slots are independent: never reuse the same unmeasured packing, arithmetic, layout or sampling transformation in both proposals.
Check each changed producer appears before all users and p indices match ordered ports. For changed representations derive field, packed value and signed int32 intermediate ranges. Verify signedness, shifts, division, rounding, saturation, phase and border handling. Account for true consumers, cache copies, recomputation and throughput. For a repair isolate the observed defect while keeping its particular cost advantage.
State the mechanism, changed path, expected net resource change, invariant or gate at risk, and falsifying outcome in the hypothesis. Estimates are not measurements. Never branch on fixture identity or use holdout data. Return one JSON candidate per slot, in order, using the response schema.
"""

ROLE = {
    "anchor": "Improve the validated parent locally while preserving its integer outputs.",
    "explore": "Invent an independent mechanism and identify the behavior it puts at risk.",
    "repair": "Isolate this blocker, retaining the prospective savings.",
    "pivot": "Test a mechanism independent of the repeatedly blocked route.",
}


def _nodes(graph):
    active = shared._source_summary(graph).get("active_nodes", [])
    raw = {node["id"]: node for node in graph.get("nodes", [])}
    return {node["id"]: {**raw[node["id"]], **node} for node in active}


def _users(nodes, source):
    pending = list(nodes[source]["consumers"])
    users, seen = set(), set()
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        if nodes[node]["storage"] == "inline":
            pending.extend(nodes[node]["consumers"])
        else:
            users.add(node)
    return sorted(users)


def _peak_relief(caches):
    """Marginal reduction of the maximum live bits after removing one cache."""
    events = defaultdict(int)
    intervals = {}
    for name, cache in caches.items():
        life = cache.get("lifetime", ())
        bits = cache.get("replicated_bits")
        if len(life) != 2 or not shared._number(bits):
            continue
        start, end = life
        intervals[name] = start, end, bits
        events[start] += bits
        events[end + 1] -= bits
    live = 0
    timeline = []
    # Keep stage boundaries even if adjoining intervals cancel their event.
    for stage, change in sorted(events.items()):
        live += change
        timeline.append((stage, live))
    peak = max((bits for _, bits in timeline), default=0)
    return {
        name: peak
        - max(
            bits - (removed if start <= step <= end else 0) for step, bits in timeline
        )
        for name, (start, end, removed) in intervals.items()
    }


def _cut(row, nodes, node, users):
    producer = nodes[node]
    bits = producer.get("bits", 32)
    signed = producer.get("signed", False)
    body = producer.get("body", "")
    body = re.sub(r"/\*.*?\*/|//[^\n]*", "", body, flags=re.S)
    names_after_division = sorted(set(re.findall(r"/\s*([a-zA-Z_]\w*)", body)))
    cross_level = [user for user in users if nodes[user]["level"] != producer["level"]]
    reductions = [user for user in users if nodes[user]["kind"] == "sum"]
    return {
        "parent": row["id"],
        "node": node,
        "level": producer["level"],
        "storage": producer["storage"],
        "bits": bits,
        "signed": signed,
        "declared_bounds": [
            -(1 << (bits - 1)) if signed else 0,
            (1 << min(31, bits - signed)) - 1,
        ],
        "source_observations": {
            "divisor_identifiers": names_after_division[:4],
            "contains_shift": "<<" in body or ">>" in body,
            "contains_phase_port": any(
                port.get("coord", "").startswith("phase")
                for port in producer.get("inputs", [])
            ),
        },
        "consumers": users,
        "cross_level_users": cross_level,
        "reduction_users": reductions,
        "local": len(users) == 1 and not cross_level and not reductions,
    }


def _stage_cycles(resource, nodes, lanes, skip=None):
    """Replay the measured stage footprints at a hypothetical lane count."""
    width, height = resource["width"], resource["height"]
    reads = resource["read_subcycles"]
    ports = Counter()
    cycles = 0
    for node, stage in resource["stages"].items():
        if node == skip:
            continue
        spec = nodes[node]
        scale = 1 << spec["level"]
        w, h = (
            (1, 1)
            if spec["kind"] == "scalar"
            else (ceil(width / scale), ceil(height / scale))
        )
        cycles += h * (reads * ceil(w / lanes) + stage["pipeline_fill_proxy"])
        ports |= Counter(stage.get("read_ports_per_lane", {}))
    external = resource.get("source_read_ports_per_frame_buffer", {})
    refills = sum(lanes * ports[name] > reads for name in external)
    return cycles + refills * height * ceil(width / lanes)


def _cache_options(row, nodes, resource):
    caches = resource.get("caches", {})
    relief = _peak_relief(caches)
    peak_bits = resource.get("peak_replicated_cache_bits") or 1
    memory = shared._components(row).get("memory", 0)
    for node, cache in caches.items():
        spec = nodes.get(node, {})
        if spec.get("kind") != "map" or spec.get("storage") != "frame":
            continue
        measured = sorted(
            name
            for name, stage in resource.get("stages", {}).items()
            if name in nodes and stage.get("read_ports_per_lane", {}).get(node, 0)
        )
        users = measured or _users(nodes, node)
        if not users:
            continue
        cut = _cut(row, nodes, node, users)
        bits = relief.get(node, 0)
        yield dict(
            cut,
            component="memory",
            occupation_bits=cache.get("replicated_bits"),
            peak_relief_if_absent_bits=bits,
            copies=cache.get("copies"),
            consumer_basis="measured" if measured else "declared",
            opportunity_score=memory * bits / peak_bits,
            question="Can this data path keep its function with a shorter footprint or fewer replicas? Account for new stages or recomputation.",
        )


def _stage_options(row, nodes, resource):
    stages = resource.get("stages", {})
    lanes = resource.get("lanes")
    project = (
        type(lanes) is int
        and lanes > 1
        and {"width", "height", "read_subcycles", "cycle_budget"} <= resource.keys()
        and all(
            node in nodes and "pipeline_fill_proxy" in stage
            for node, stage in stages.items()
        )
    )
    prior = _stage_cycles(resource, nodes, lanes - 1) if project else None
    budget = resource.get("cycle_budget")
    parts = shared._components(row)
    for node, stage in stages.items():
        if node not in nodes:
            continue
        work = stage.get("weighted_logic_per_lane", 0)
        removed = (
            _stage_cycles(resource, nodes, lanes - 1, skip=node) if project else None
        )
        threshold = (
            removed is not None
            and prior > budget >= removed
            and nodes[node]["kind"] == "map"
        )
        score = work * (lanes or 1)
        cut = dict(
            _cut(row, nodes, node, _users(nodes, node)),
            component="logic",
            stage_points=stage.get("points"),
            weighted_logic_per_lane=work,
            calls_per_point=stage.get("max_expanded_calls_per_point"),
            active_lanes=lanes,
            cycles=resource.get("cycles_per_frame_proxy"),
            cycle_budget=budget,
            opportunity_score=score,
            question="Which algebraic or structural rewrite would lower this stage's compiled work while preserving its contribution?",
        )
        if threshold:
            cut["lane_threshold"] = {
                "lanes": lanes - 1,
                "cycles_in_present_graph": prior,
                "cycles_if_stage_work_absent": removed,
            }
            cut["opportunity_score"] += (
                max(0, parts.get("logic", 0) + parts.get("routing", 0) - score) / lanes
            )
            cut["question"] = (
                "Can moving or sharing this work eliminate a raster pass and cross the lower-lane threshold? Budget its replacement."
            )
        yield cut


def _cuts(row, graph):
    nodes = _nodes(graph)
    resource = shared._diagnostics(row).get("resource", {})
    options = [
        *_cache_options(row, nodes, resource),
        *_stage_options(row, nodes, resource),
    ]
    return options or [
        dict(
            _cut(row, nodes, node, users),
            component=None,
            opportunity_score=0,
            consumer_basis="declared",
            question="Can a cheaper dependency or representation preserve this path's function?",
        )
        for node in nodes
        if (users := _users(nodes, node))
    ]


def _change_nodes(row):
    delta = row.get("graph_delta", {})
    return (
        set(delta.get("added", []))
        | set(delta.get("removed", []))
        | set(delta.get("changed_nodes", {}))
    )


def _blocker(row):
    guidance = row.get("failure_guidance", {})
    if guidance.get("code"):
        return guidance["code"], [
            loc["node"] for loc in guidance.get("locations", []) if loc.get("node")
        ]
    reason = row.get("reason", "")
    width = re.search(
        r"(\w+): returned value outside declared (?:sample|contribution) range", reason
    )
    if width:
        return "declared_range", [width[1]]
    if "graph sources must be declared earlier" in reason:
        return "topological_order", []
    return None, []


def _repair(row, leader, history, available):
    ident = row["id"]
    if ident not in available or any(child.get("parent") == ident for child in history):
        return None
    measured, best_cost = shared._cost(row), shared._cost(leader)
    gates = shared._gates(row, "quality_failures")
    blocker, nodes = _blocker(row)
    if (
        row.get("category") == "quality_failed"
        and measured is not None
        and measured < best_cost
        and gates
    ):
        saving = (best_cost - measured) / max(best_cost, 1)
        burden = sum(max(0, -gate["normalized_slack"]) for gate in gates)
        if saving > burden:
            return {
                "parent": ident,
                "component": "quality",
                "node": None,
                "nodes": sorted(_change_nodes(row)),
                "opportunity_score": best_cost * (saving - burden),
                "gates": gates[:3],
                "relative_saving": round(saving, 6),
                "question": "Which changed dependency explains the violated gate, and which saving survives repairing its behavior?",
            }
    if row.get("category") == "error" and blocker and nodes:
        return {
            "parent": ident,
            "component": "validity",
            "node": nodes[0],
            "nodes": nodes,
            "opportunity_score": 0,
            "blocker": blocker,
            "question": "Restore validity at the named operation and its consumers while accounting for the proposed cost saving.",
        }
    return None


def _footprint(cut):
    node = cut.get("node")
    return (
        set(cut.get("nodes", ()))
        | ({node} if node else set())
        | set(cut.get("consumers", []))
    )


def _rank_cut(cut, leader, recent_changes, used):
    footprint = _footprint(cut)
    conflict = sum(len(footprint & _footprint(other)) for other in used)
    repeats = sum(bool(footprint & touched) for touched in recent_changes)
    return (
        bool(conflict),
        -cut.get("net_opportunity", cut["opportunity_score"])
        / (1 + repeats + conflict),
        conflict,
        cut["parent"] != leader,
        cut.get("component") or "",
        cut.get("node") or "",
        cut["parent"],
    )


def _checks(cut):
    checks = ["Topologically order node edits and verify changed p[i] bindings."]
    if cut["component"] == "memory":
        checks.append(
            "Check physical consumers, lifetime overlap, peak replicated bits and window recomputation."
        )
    if cut.get("lane_threshold"):
        checks.append(
            "Re-budget changed stages and source refill before relying on the lower lane count."
        )
    if cut.get("blocker") == "declared_range" or cut["component"] in (
        "memory",
        "logic",
    ):
        checks.append(
            "Derive field and intermediate bounds for any changed representation and its consumers."
        )
    if cut.get("gates") or cut.get("cross_level_users"):
        checks.append(
            "Verify switched phases and clipped borders against the parent C before submission."
        )
    return checks


def _rank_result(row):
    return shared._cost(row), shared._error(row).get("mae", 0), row["id"]


def plan(context):
    """Return the existing engine's JSON plan, using only development context."""
    baseline = dict(context["baseline"], id="original")
    history = context.get("history", [])
    sources = {
        "original": baseline["graph"],
        **{row["id"]: row["graph"] for row in context.get("parents", [])},
    }
    by_id = {row["id"]: row for row in [baseline, *history]}
    eligible = [
        row
        for row in [baseline, *shared._unique_history(history, baseline)]
        if shared._passes(row)
    ]
    exact = min((row for row in eligible if shared._exact(row)), key=_rank_result)
    exact_preferred = context.get("objective", {}).get("selection") == "exact-preferred"
    leader = exact if exact_preferred else min(eligible, key=_rank_result)
    usable = [row for row in eligible if row["id"] in sources]
    anchor = min(
        (row for row in usable if not exact_preferred or shared._exact(row)),
        key=_rank_result,
    )
    slots = context.get("slots", 1)
    slots = min(slots, context.get("remaining", {}).get("slots", slots))
    recent = history[-max(2, slots * 2) :]
    bad = [
        row
        for row in recent
        if row.get("category") in ("duplicate", "invalid", "error", "quality_failed")
    ]
    blockers = Counter(code for row in bad if (code := _blocker(row)[0]))
    gates = Counter(
        gate["measure"]
        for row in bad
        for gate in shared._gates(row, "quality_failures")
    )
    repeated = any(count > 1 for count in [*blockers.values(), *gates.values()])
    pivot = repeated or (bool(recent) and len(bad) == len(recent))
    recent_changes = [_change_nodes(row) for row in bad]
    all_cuts = [cut for row in usable for cut in _cuts(row, sources[row["id"]])]
    for cut in all_cuts:
        headwind = max(0, shared._cost(by_id[cut["parent"]]) - shared._cost(leader))
        cut["net_opportunity"] = cut["opportunity_score"] - headwind
    repairs = [
        repair
        for row in recent
        if (repair := _repair(row, leader, history, sources)) is not None
    ]
    for trial in repairs:
        if trial["component"] == "validity":
            failed = by_id[trial["parent"]]
            timely = [
                cut["net_opportunity"]
                for cut in all_cuts
                if cut["parent"] == failed.get("parent")
                and _footprint(cut) & _change_nodes(failed)
            ]
            trial["net_opportunity"] = max(timely, default=0)
            trial["opportunity_basis"] = (
                "Affected validated parent cuts; the failed design has no measured cost."
            )
    anchor_cuts = [cut for cut in all_cuts if cut["parent"] == anchor["id"]]
    empty = {
        "component": None,
        "node": None,
        "parent": anchor["id"],
        "opportunity_score": 0,
        "question": "Find a testable way to reduce an active dependency or computation.",
    }
    positive_local = [
        cut for cut in anchor_cuts if cut["local"] and cut["opportunity_score"] > 0
    ]
    anchor_cut = min(
        positive_local or anchor_cuts or [empty],
        key=lambda cut: (_rank_cut(cut, anchor["id"], recent_changes, []),),
    )
    portfolio, selected = [], []
    for index in range(slots):
        if index == 0:
            cut, role = anchor_cut, "anchor"
        else:
            candidates = [cut for cut in [*all_cuts, *repairs] if cut not in selected]
            if pivot:
                recent_clean = [
                    cut
                    for cut in candidates
                    if cut in repairs
                    or not any(_footprint(cut) & failed for failed in recent_changes)
                ]
                candidates = recent_clean or candidates
            cut = min(
                candidates or [empty],
                key=lambda item: _rank_cut(
                    item, leader["id"], recent_changes, selected
                ),
            )
            role = "repair" if cut in repairs else "pivot" if pivot else "explore"
        portfolio.append(
            {
                "id": index + 1,
                "parent": cut["parent"],
                "lane": role,
                "objective": ROLE[role],
                "cut": cut,
                "preflight": _checks(cut),
                "prior_slot_footprint": sorted(
                    set().union(*(_footprint(other) for other in selected))
                ),
            }
        )
        selected.append(cut)
    parents = list(dict.fromkeys(slot["parent"] for slot in portfolio))
    evidence_ids = list(dict.fromkeys([*parents, *(row["id"] for row in recent[-4:])]))
    return {
        "instructions": INSTRUCTIONS,
        "recommended_parents": parents,
        "slots": portfolio,
        "diagnosis": {
            "cost_leader": leader["id"],
            "exact_leader": exact["id"],
            "frontier": [row["id"] for row in shared._frontier(eligible)],
            "recent_blockers": dict(blockers),
            "repeated_gates": sorted(k for k, count in gates.items() if count > 1),
        },
        "evidence": {
            "selected_history": [
                shared._row_evidence(
                    by_id[ident],
                    by_id.get(by_id[ident].get("parent"), {}),
                    ident in parents,
                )
                for ident in evidence_ids
                if ident != "original"
            ],
        },
    }
