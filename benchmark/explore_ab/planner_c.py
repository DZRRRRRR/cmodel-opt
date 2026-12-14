"""Plan whole-path refactors and signal-level alternatives from development evidence."""

from collections import Counter
import re

from ispopt.explore import planner as shared


INSTRUCTIONS = """Use the parent DAG and node C as the algorithm. Trace the producer, representation carried across stages or levels, and reconstruction at the output. Distinguish measured behavior from inferred purpose. Treat path and resource hints as evidence, and choose the path with the strongest whole-graph savings argument.
Both proposals should be substantial. In refactor, redesign a connected chain on the best passing backbone and preserve integer behavior where justified. Combine compatible improvements and account for their interaction. In reinvent, derive a different signal representation, estimator or reconstruction from the required behavior, then implement it across the producer, transfer and consuming path. Retain observable data paths and gate behavior. Both may change the same nodes, but avoid betting both slots on the same untested mechanism.
Before returning JSON, compare each effective graph with its parent and other proposal. Confirm an actual change in an active computation or schedule. Walk nodes in order to verify every dependency is available, ordered p[i] operands and constants t match the new equations, and stored values and int32 intermediates fit signedness and bit widths. Check rounding, phases, replicated edges, gate propagation, and actual reduction and raster consumers before claiming a cache or lane saving.
Give a mechanism, the complete affected path, expected net resource effect, and a falsifying observation in each hypothesis. Explain materially different evidence before retrying a measured cost regression. Supply one candidate per slot, in order, in response_schema. Use only current development evidence. Never specialize output to fixtures or use holdout data.
"""

ROLES = (
    (
        "refactor",
        "Redesign a connected producer-to-consumer chain on the validated backbone. Preserve its important behavior and aim for a material aggregate cost reduction.",
    ),
    (
        "reinvent",
        "Derive a genuinely different computation or representation from observable intent. Redesign generation, transfer and reconstruction together and identify the quality trade-off.",
    ),
)


def _resource(row):
    return shared._diagnostics(row).get("resource", {})


def _chain(seed, links, score):
    """Follow the strongest connected route; scores are tie-broken by node ID."""
    route = [seed]
    seen = {seed}
    while options := set(links.get(route[-1], ())) - seen:
        chosen = min(options, key=lambda node: (-score.get(node, 0), node))
        route.append(chosen)
        seen.add(chosen)
    return route


def _pressure(row, nodes):
    resource = _resource(row)
    stages = resource.get("stages", {})
    caches = resource.get("caches", {})
    limits = shared._components(row)
    points = {
        node: caches[node].get("replicated_bits", 0) for node in nodes if node in caches
    }
    events = {
        stage
        for cache in caches.values()
        if len(life := cache.get("lifetime", [])) == 2
        for stage in (life[0], life[1] + 1)
    }
    if events:
        live = [
            {
                node
                for node in points
                if len(caches[node].get("lifetime", [])) == 2
                and caches[node]["lifetime"][0] <= stage <= caches[node]["lifetime"][1]
            }
            for stage in sorted(events)
        ]
        peak = max(live, key=lambda names: sum(points[n] for n in names))
        points = {node: bits for node, bits in points.items() if node in peak}
    peak_bits = resource.get("peak_replicated_cache_bits") or sum(points.values()) or 1
    lanes = resource.get("lanes") or 1
    return {
        node: {
            "logic": stages.get(node, {}).get("weighted_logic_per_lane", 0) * lanes,
            "peak_live_cache_share": round(
                limits.get("memory", 0) * points.get(node, 0) / peak_bits, 2
            ),
            "copies": caches.get(node, {}).get("copies", 1),
        }
        for node in nodes
    }


def _routes(row, graph):
    raw = {node["id"]: node for node in graph.get("nodes", [])}
    nodes = {
        node["id"]: node
        for node in shared._source_summary(graph).get("active_nodes", [])
    }
    pressure = _pressure(row, nodes)
    score = {
        node: data["logic"] + data["peak_live_cache_share"]
        for node, data in pressure.items()
    }
    resource = _resource(row)
    reads = {
        node: metric.get("read_ports_per_lane", {})
        for node, metric in resource.get("stages", {}).items()
    }
    incoming = {node: data["sources"] for node, data in nodes.items()}
    outgoing = {node: data["consumers"] for node, data in nodes.items()}
    output = graph.get("output")
    candidates = []
    for node in nodes:
        if node == output or not outgoing[node]:
            continue
        path = _chain(node, incoming, score)[::-1] + _chain(node, outgoing, score)[1:]
        if path[-1] != output:
            continue
        start = path.index(node)
        immediate = path[max(0, start - 1) : start + 3]
        hot = [name for name in immediate if name in nodes]
        interfaces = []
        for producer in immediate:
            if producer not in nodes:
                continue
            current = nodes[producer]
            users = outgoing[producer]
            actual_users = sorted(
                stage for stage, ports in reads.items() if ports.get(producer, 0)
            )
            cross_level = [u for u in users if nodes[u]["level"] != current["level"]]
            reductions = [u for u in users if nodes[u]["kind"] in ("sum", "scalar")]
            if actual_users or cross_level or reductions:
                interfaces.append(
                    {
                        "node": producer,
                        "level": current["level"],
                        "storage": current["storage"],
                        "bits": raw[producer].get("bits", 32),
                        "signed": raw[producer].get("signed", False),
                        "cross_level": cross_level,
                        "global": reductions,
                        "physical_consumers": actual_users[:5],
                    }
                )
        candidates.append(
            {
                "parent": row["id"],
                "path": path,
                "linked_stages": hot,
                "interfaces": interfaces,
                "pressure": {name: pressure[name] for name in hot},
                "resource_context": {
                    key: resource[key]
                    for key in ("lanes", "cycles_per_frame_proxy", "cycle_budget")
                    if key in resource
                },
                "score": sum(score[name] for name in hot),
            }
        )
    return candidates


def _changed(row):
    delta = row.get("graph_delta", {})
    return sorted(
        set(delta.get("added", ()))
        | set(delta.get("removed", ()))
        | set(delta.get("changed_nodes", {}))
    )


def _movement(row, parent):
    delta = shared._resource_delta(row, parent)
    after, before = _resource(row), _resource(parent)
    for key in ("lanes", "cycles_per_frame_proxy", "peak_replicated_cache_bits"):
        if shared._number(after.get(key)) and shared._number(before.get(key)):
            delta[key] = after[key] - before[key]
    return delta


def _history_evidence(history, rows):
    observations, stale = [], Counter()
    for row in history:
        parent = rows.get(row.get("parent"), {})
        change = _movement(row, parent)
        touched = _changed(row)
        reason = row.get("reason", "")
        if change.get("total", -1) >= 0:
            stale.update(touched)
        issue = None
        if row.get("category") == "duplicate":
            issue = "No distinct normalized graph."
        elif re.search(r"earlier|topolog", reason, flags=re.I):
            issue = "Producer order or undeclared dependency."
        elif re.search(r"declared .*range", reason, flags=re.I):
            issue = "Returned integer does not fit its declared range."
        elif reason:
            issue = reason[:160]
        observations.append(
            {
                "id": row["id"],
                "parent": row.get("parent"),
                "outcome": row.get("category"),
                "changed_nodes": touched[:8],
                "measured_change": change,
                "tightest_gates": shared._gates(row, "quality_failures")[:2],
                "issue": issue,
            }
        )
    return observations[-4:], stale


def _rank(row):
    return shared._cost(row), shared._error(row).get("mae", 0), row["id"]


def plan(context):
    """Build an experiment plan without generating, evaluating, or rewriting graphs."""
    baseline = dict(context["baseline"], id="original")
    history = context.get("history", [])
    sources = {
        "original": baseline["graph"],
        **{row["id"]: row["graph"] for row in context.get("parents", [])},
    }
    rows = {row["id"]: row for row in [baseline, *history]}
    eligible = [
        row
        for row in [baseline, *shared._unique_history(history, baseline)]
        if shared._passes(row)
    ]
    exact = min((row for row in eligible if shared._exact(row)), key=_rank)
    exact_preferred = context.get("objective", {}).get("selection") == "exact-preferred"
    usable = [row for row in eligible if row["id"] in sources]
    leader = min(
        (row for row in usable if not exact_preferred or shared._exact(row)), key=_rank
    )
    evidence, stale = _history_evidence(history, rows)
    options = {row["id"]: _routes(row, sources[row["id"]]) for row in usable}
    slots = context.get("slots", 1)
    slots = min(slots, context.get("remaining", {}).get("slots", slots))
    chosen = []
    for index in range(slots):
        lane, objective = ROLES[index % len(ROLES)]
        if lane == "refactor":
            candidates = options[leader["id"]]
        else:
            candidates = [route for row in usable for route in options[row["id"]]]

        def route_rank(route):
            headwind = max(
                0, shared._cost(rows[route["parent"]]) - shared._cost(leader)
            )
            penalties = sum(stale[node] for node in route["linked_stages"])
            boundaries = {
                interface["node"]
                for interface in route["interfaces"]
                if interface["cross_level"] or interface["global"]
            }
            transfer_pressure = sum(
                route["pressure"][node]["peak_live_cache_share"] for node in boundaries
            )
            potential = route["score"] + (
                transfer_pressure if lane == "reinvent" else 0
            )
            priority = potential / (1 + penalties) - headwind
            # Cross-stage reach matters for invention without making shared nodes off-limits.
            return (
                -priority,
                -len(boundaries) if lane == "reinvent" else 0,
                route["path"],
                route["parent"],
            )

        route = min(
            candidates,
            key=route_rank,
            default={"parent": leader["id"], "path": [], "linked_stages": []},
        )
        chosen.append(
            {
                "id": index + 1,
                "lane": lane,
                "objective": objective,
                "parent": route["parent"],
                "route": route,
            }
        )
    return {
        "instructions": INSTRUCTIONS,
        "recommended_parents": list(dict.fromkeys(slot["parent"] for slot in chosen)),
        "slots": chosen,
        "diagnosis": {
            "cost_leader": leader["id"],
            "exact_leader": exact["id"],
            "frontier": [row["id"] for row in shared._frontier(eligible)],
            "nodes_in_non_improving_edits": dict(stale.most_common(8)),
        },
        "evidence": {
            "original_paths": [
                route["path"]
                for route in sorted(
                    options["original"], key=lambda item: (-item["score"], item["path"])
                )[:2]
            ],
            "measured_transitions": evidence,
        },
    }
