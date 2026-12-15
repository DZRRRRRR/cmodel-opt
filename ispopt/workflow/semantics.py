"""Bounded structural evidence from declared graphs and development measurements."""

from collections import Counter
from math import isfinite
import re

from ispopt.explore.engine import fingerprint


_MAX_NODES = 256
_MAX_PORTS = 128
_MAX_BODY = 10_000
_CONTEXT_NODES = 12
_CONTEXT_PORTS = 16
_CONTEXT_HOTSPOTS = 6
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,31}\Z")
_MATF_PROXY = "matf_arch_llvm_schedule_proxy_v1"
_POINT_PROXY = "weighted_llvm_ir_proxy"
_KINDS = ("map", "sum", "scalar")
_STORAGE = ("frame", "line", "inline")
_COORDS = ("pixels", "phase_x", "phase_y")
_COMPONENTS = ("logic", "memory", "routing", "traffic", "boundary_interface")

_OPERATOR = {
    "+": "add",
    "-": "subtract",
    "*": "multiply",
    "/": "divide",
    "%": "remainder",
    "++": "increment",
    "--": "decrement",
    "<<": "shift_left",
    ">>": "shift_right",
    "<": "compare",
    ">": "compare",
    "<=": "compare",
    ">=": "compare",
    "==": "compare",
    "!=": "compare",
    "&": "bitwise",
    "|": "bitwise",
    "^": "bitwise",
    "~": "bitwise",
    "&&": "logical",
    "||": "logical",
    "!": "logical",
    "?": "select",
    "if": "branch",
    "else": "alternate",
    "for": "loop",
    "while": "loop",
    "return": "return",
}
_TOKENS = re.compile(
    r"""
    (?P<skip> //[^\n]* | /\*[\s\S]*?\*/ |
      "(?:[^"\\]|\\.)*" | '(?:[^'\\]|\\.)*' )
  | \bp\s*\[\s*(?P<index>0|[1-9][0-9]{0,5})\s*\]
  | (?P<dynamic>\bp\s*\[)
  | (?P<word>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>\+\+|--|<<|>>|<=|>=|==|!=|&&|\|\||[+*/%<>&|^~!?.-])
""",
    re.VERBOSE,
)


def _obj(value):
    return value if isinstance(value, dict) else {}


def _ident(value):
    return value if isinstance(value, str) and _IDENTIFIER.fullmatch(value) else None


def _integer(value, minimum=0, maximum=2**53 - 1):
    return value if type(value) is int and minimum <= value <= maximum else None


def _number(value):
    if type(value) is int:
        return _integer(value)
    return (
        value
        if type(value) is float and isfinite(value) and 0 <= value <= 2**53 - 1
        else None
    )


def _enum(value, allowed):
    return value if isinstance(value, str) and value in allowed else None


def _syntax(body):
    if not isinstance(body, str) or not body or len(body) > _MAX_BODY:
        return None
    operators = Counter()
    reads = Counter()
    dynamic = 0
    for token in _TOKENS.finditer(body):
        if token["index"] is not None:
            reads[int(token["index"])] += 1
        elif token["dynamic"]:
            dynamic += 1
        elif operation := _OPERATOR.get(token["word"] or token["op"]):
            operators[operation] += 1
    return {
        "operators": dict(sorted(operators.items())),
        "reads": reads,
        "dynamic": dynamic,
    }


def _point(raw, output, objective):
    graph_contract = _obj(objective.get("graph"))
    cost_model = _obj(objective.get("cost_model"))
    return (
        len(raw) == 1
        and output == "point"
        and _obj(raw[0]).get("id") == "point"
        and "inputs" not in raw[0]
        and (
            cost_model.get("unit") == _POINT_PROXY
            or graph_contract.get("entry") == "candidate(p, t)"
        )
    )


def _port(raw):
    if isinstance(raw, str):
        source, fields = _ident(raw), {}
    else:
        fields = _obj(raw)
        source = _ident(fields.get("source"))
    if source is not None:
        return {
            "kind": "source",
            "source": source,
            "dx": _integer(fields.get("dx", 0), -1024, 1024),
            "dy": _integer(fields.get("dy", 0), -1024, 1024),
        }
    if coordinate := _enum(fields.get("coord"), _COORDS):
        return {
            "kind": coordinate,
            "level": _integer(fields.get("level"), 0, 31),
            "modulus": _integer(fields.get("mod"), 1, 1024),
        }
    return {"kind": "unknown"}


def _nodes(graph, objective):
    raw = graph.get("nodes")
    output = _ident(graph.get("output"))
    if not isinstance(raw, list) or not 1 <= len(raw) <= _MAX_NODES or output is None:
        return "native_opaque", [], None
    point = _point(raw, output, objective)
    ids = set()
    nodes = []
    for value in raw:
        node = _obj(value)
        name = _ident(node.get("id"))
        ports = node.get("inputs", []) if point else node.get("inputs")
        if (
            name is None
            or name in ids
            or not isinstance(ports, list)
            or len(ports) > _MAX_PORTS
        ):
            return "native_opaque", [], None
        ids.add(name)
        nodes.append(
            {
                "id": name,
                "kind": "point" if point else _enum(node.get("kind"), _KINDS),
                "storage": _enum(node.get("storage"), _STORAGE),
                "bits": _integer(node.get("bits"), 1, 128),
                "signed": node.get("signed")
                if type(node.get("signed")) is bool
                else None,
                "level": _integer(node.get("level"), 0, 31),
                "ports": [_port(port) for port in ports],
                "syntax": _syntax(node.get("body")),
            }
        )
    if output not in ids:
        return "native_opaque", [], None
    return "point_kernel" if point else "declared_dag", nodes, output


def _input_frames(objective):
    frames = _obj(objective.get("graph")).get("input_frames")
    if not isinstance(frames, list) or len(frames) > _MAX_PORTS:
        return {}
    return {
        name: index for index, value in enumerate(frames) if (name := _ident(value))
    }


def _active(index, output):
    active = set()
    visit = [output] if output is not None else []
    while visit:
        current = visit.pop()
        if current not in index or current in active:
            continue
        active.add(current)
        visit.extend(port.get("source") for port in index[current]["ports"])
    return active


def _structure_hash(representation, nodes, output, external):
    if not nodes:
        return None
    ordinal = {node["id"]: index for index, node in enumerate(nodes)}
    normalized = []
    for node in nodes:
        values = {
            key: node[key] for key in ("kind", "storage", "bits", "signed", "level")
        }
        ports = []
        for port in node["ports"]:
            entry = dict(port)
            if source := entry.pop("source", None):
                entry["ref"] = (
                    ["node", ordinal[source]]
                    if source in ordinal
                    else ["input", external[source]]
                    if source in external
                    else ["unresolved", None]
                )
            ports.append(entry)
        values["ports"] = ports
        if syntax := node["syntax"]:
            values["syntax"] = {
                "operators": syntax["operators"],
                "literalPortRefs": sorted(syntax["reads"].items()),
                "dynamicSites": syntax["dynamic"],
            }
        normalized.append(values)
    return fingerprint([representation, ordinal[output], normalized])


def _contracts(graph, objective, unit):
    objective_graph = _obj(objective.get("graph"))
    rules = _obj(objective_graph.get("rules"))
    declarations = (
        _obj(graph.get("contracts")),
        _obj(objective.get("contracts")),
        _obj(objective_graph.get("contracts")),
        graph,
        objective_graph,
        rules,
    )

    def supported(value):
        return type(value) in (bool, int) or (
            isinstance(value, (str, list, dict)) and len(value) > 0
        )

    def declared(names):
        return any(
            supported(source.get(key)) for source in declarations for key in names
        )

    explicit = {
        "boundary": declared(("boundary", "border", "boundary_mode")),
        "state": declared(("state", "stateful", "state_contract")),
        "rounding": declared(("rounding", "rounding_mode")),
        "saturation": declared(("saturation", "clamp", "clip")),
    }
    topology_rule = rules.get("topology")
    if (
        unit == _MATF_PROXY
        and isinstance(topology_rule, str)
        and len(topology_rule) <= 4096
    ):
        # The existing MATF rule declares the border through its topology clause.
        explicit["boundary"] |= "clip to replicate edges" in topology_rule.lower()
    return {
        key: "declared" if present else "unspecified"
        for key, present in explicit.items()
    }


def _geometry(objective, resource):
    def pair(source):
        width = _integer(source.get("width"), 1, 1_000_000)
        height = _integer(source.get("height"), 1, 1_000_000)
        return (width, height) if width is not None and height is not None else None

    inputs = (
        ("proxy_configuration", _obj(objective.get("cost_model"))),
        ("proxy_measurement", resource),
        ("qualification_declaration", _obj(objective.get("qualification"))),
    )
    dimensions = [(kind, size) for kind, source in inputs if (size := pair(source))]
    if not dimensions:
        return {
            "width": None,
            "height": None,
            "basis": "unavailable",
            "conflict": False,
        }
    basis, (width, height) = dimensions[0]
    return {
        "width": width,
        "height": height,
        "basis": basis,
        "conflict": len({size for _, size in dimensions}) > 1,
    }


def _physical(resource, active, external):
    if resource.get("unit") != _MATF_PROXY:
        return {}, False
    stages = resource.get("stages")
    if not isinstance(stages, dict) or not 1 <= len(stages) <= _MAX_NODES:
        return {}, False
    physical = {}
    caches = _obj(resource.get("caches"))
    for name, stage in stages.items():
        if name not in active or not isinstance(stage, dict):
            return {}, False
        ports = stage.get("read_ports_per_lane")
        if not isinstance(ports, dict) or len(ports) > _MAX_PORTS:
            return {}, False
        if any(
            (key not in active and key not in external)
            or _integer(value, 1, 2**31 - 1) is None
            for key, value in ports.items()
        ):
            return {}, False
        cache = _obj(caches.get(name))
        physical[name] = {
            "readPorts": ports,
            "logicPerLane": _integer(stage.get("weighted_logic_per_lane")),
            "points": _integer(stage.get("points")),
            "replicatedCacheBits": _integer(cache.get("replicated_bits")),
            "cacheRows": _integer(cache.get("rows"), 1),
            "cacheCopies": _integer(cache.get("copies"), 1),
        }
    return physical, True


def _hotspots(diagnostics, resource, physical):
    raw = _obj(diagnostics.get("resource_components")) or _obj(
        resource.get("components")
    )
    components = {
        key: candidate
        for key in _COMPONENTS
        if (candidate := _number(raw.get(key))) is not None
    }
    logic = [
        row["logicPerLane"]
        for row in physical.values()
        if row["logicPerLane"] is not None
    ]
    return {
        "componentProxy": components,
        "largestComponent": max(components, key=components.get, default=None),
        "maxStageLogicPerLane": max(logic, default=None),
        "maxStageReadPortsPerLane": max(
            (sum(row["readPorts"].values()) for row in physical.values()), default=None
        ),
        "peakReplicatedCacheBits": _integer(resource.get("peak_replicated_cache_bits"))
        if physical
        else None,
    }


def _analyze(graph, objective, evaluation):
    graph, objective = _obj(graph), _obj(objective)
    eval_diagnostics = _obj(_obj(evaluation).get("diagnostics"))
    cost_model = _obj(objective.get("cost_model"))
    resource = _obj(eval_diagnostics.get("resource"))
    if resource.get("unit") not in (_MATF_PROXY, _POINT_PROXY) or resource.get(
        "unit"
    ) != cost_model.get("unit"):
        resource = {}
    representation, nodes, output = _nodes(graph, objective)
    external = _input_frames(objective)
    index = {node["id"]: node for node in nodes}
    active = _active(index, output)
    physical, physical_available = _physical(resource, active, external)
    bits = Counter(node["bits"] for node in nodes if node["bits"] is not None)
    kinds = Counter(node["kind"] or "unspecified" for node in nodes)
    storage = Counter(node["storage"] or "unspecified" for node in nodes)
    connected = [node for node in nodes if node["id"] in active]
    ports = [port for node in connected for port in node["ports"]]
    syntax = [node["syntax"] for node in connected if node["syntax"] is not None]
    contracts = _contracts(graph, objective, cost_model.get("unit"))
    limitations = ["equivalence_unproven", "rtl_and_physical_area_unmeasured"]
    if not nodes:
        limitations.append("unsupported_native_graph")
    if syntax:
        limitations.append("source_reads_are_lexical")
    if nodes:
        limitations.append("reachability_uses_declared_edges")
    if not physical_available:
        limitations.append("physical_consumers_unavailable")
    else:
        limitations.append("physical_consumers_from_schedule_proxy")
    limitations.extend(
        f"{key}_contract_unspecified"
        for key, state in contracts.items()
        if state == "unspecified"
    )
    return (
        {
            "version": 1,
            "representation": representation,
            "structureHash": _structure_hash(representation, nodes, output, external),
            "topology": {
                "nodeCount": len(nodes) if nodes else None,
                "activeNodeCount": len(active) if nodes else None,
                "bypassedNodeCount": len(nodes) - len(active) if nodes else None,
                "inputFrameCount": len(external) if external else None,
            },
            "formats": {
                "nodeKinds": dict(kinds),
                "storageKinds": dict(storage),
                "bitWidths": [
                    {"bits": width, "nodes": count}
                    for width, count in sorted(bits.items())
                ],
                "explicitSignedNodes": sum(node["signed"] is True for node in nodes),
                "explicitUnsignedNodes": sum(node["signed"] is False for node in nodes),
            },
            "contracts": contracts,
            "reads": {
                "declaredSourcePorts": sum(port["kind"] == "source" for port in ports)
                if nodes
                else None,
                "declaredCoordinatePorts": sum(
                    port["kind"] in _COORDS for port in ports
                )
                if nodes
                else None,
                "unresolvedSourcePorts": sum(
                    port["kind"] == "unknown"
                    or port["kind"] == "source"
                    and port["source"] not in index
                    and port["source"] not in external
                    for port in ports
                )
                if nodes
                else None,
                "lexicallyAnalyzedNodes": len(syntax),
                "literalIndexReferences": sum(
                    sum(row["reads"].values()) for row in syntax
                )
                if syntax
                else None,
                "dynamicIndexSites": sum(row["dynamic"] for row in syntax)
                if syntax
                else None,
                "physicalEvidence": "llvm_schedule_proxy"
                if physical_available
                else "unavailable",
                "physicalStageCount": len(physical) if physical_available else None,
                "physicalConsumerEdges": sum(
                    len(row["readPorts"]) for row in physical.values()
                )
                if physical_available
                else None,
            },
            "hotspots": _hotspots(eval_diagnostics, resource, physical),
            "resolution": _geometry(objective, resource),
            "limitations": limitations,
        },
        nodes,
        output,
        active,
        physical,
    )


def semantic_profile(graph, objective, evaluation):
    """Return exclusively public aggregate evidence, without node or source names."""
    profile, _, _, _, _ = _analyze(graph, objective, evaluation)
    return profile


def _rank_stages(physical):
    ordered = []
    for metric in ("logicPerLane", "replicatedCacheBits", "readPorts"):
        scores = {
            name: sum(row[metric].values())
            if metric == "readPorts"
            else row[metric] or 0
            for name, row in physical.items()
        }
        ranked = sorted(scores, key=lambda name: (-scores[name], name))
        ordered.extend(name for name in ranked[:2] if scores[name])
    return list(dict.fromkeys(ordered))


def semantic_context(graph, objective, evaluation):
    """Return capped node details for system guidance from development data only."""
    profile, nodes, output, active, physical = _analyze(graph, objective, evaluation)
    by_id = {node["id"]: node for node in nodes}
    stage_rank = _rank_stages(physical)
    declared_consumers = {}
    for node in nodes:
        if node["id"] in active:
            for source in {port.get("source") for port in node["ports"]} - {None}:
                declared_consumers.setdefault(source, []).append(node["id"])
    compiled_consumers = {}
    for consumer, stage in physical.items():
        for source, ports in stage["readPorts"].items():
            compiled_consumers.setdefault(source, []).append((consumer, ports))
    ranked = [output] if output is not None else []
    ranked.extend(stage_rank[:_CONTEXT_HOTSPOTS])
    ranked.extend(node["id"] for node in nodes if node["id"] in active)
    ranked.extend(node["id"] for node in nodes if node["id"] not in active)
    details = []
    for name in list(dict.fromkeys(ranked))[:_CONTEXT_NODES]:
        node = by_id[name]
        syntax = node["syntax"]
        ports = node["ports"]
        indices = sorted(syntax["reads"].items()) if syntax else []
        declared = declared_consumers.get(name, [])
        compiled = sorted(
            compiled_consumers.get(name, []), key=lambda item: (-item[1], item[0])
        )
        details.append(
            {
                "id": name,
                "active": name in active,
                "kind": node["kind"],
                "level": node["level"],
                "bits": node["bits"],
                "signed": node["signed"],
                "storage": node["storage"],
                "ports": [
                    {"index": index, **port}
                    for index, port in enumerate(ports[:_CONTEXT_PORTS])
                ],
                "omittedPorts": max(0, len(ports) - _CONTEXT_PORTS),
                "declaredConsumerCount": len(declared),
                "declaredConsumers": declared[:_CONTEXT_PORTS],
                "physicalConsumerCount": len(compiled) if physical else None,
                "physicalConsumers": [
                    {"id": consumer, "readPortsPerLane": count}
                    for consumer, count in compiled[:_CONTEXT_PORTS]
                ]
                if physical
                else None,
                "operators": syntax["operators"] if syntax else None,
                "literalPortSites": [
                    {"index": index, "sites": count}
                    for index, count in indices[:_CONTEXT_PORTS]
                ],
                "omittedLiteralIndices": max(0, len(indices) - _CONTEXT_PORTS),
                "dynamicIndexSites": syntax["dynamic"] if syntax else None,
            }
        )
    return {
        "version": 1,
        "summary": profile,
        "output": output,
        "nodes": details,
        "omittedNodes": len(nodes) - len(details),
        "physicalHotspots": [
            {
                "nodeId": name,
                "logicPerLane": physical[name]["logicPerLane"],
                "points": physical[name]["points"],
                "replicatedCacheBits": physical[name]["replicatedCacheBits"],
                "cacheRows": physical[name]["cacheRows"],
                "cacheCopies": physical[name]["cacheCopies"],
                "readPortsPerLane": sum(physical[name]["readPorts"].values()),
                "sources": [
                    {"id": source, "readPortsPerLane": count}
                    for source, count in sorted(
                        physical[name]["readPorts"].items(),
                        key=lambda item: (-item[1], item[0]),
                    )[:_CONTEXT_PORTS]
                ],
            }
            for name in stage_rank[:_CONTEXT_HOTSPOTS]
        ],
    }


class _PublicProfile:
    """Fail-closed schema for the copy written to independent public evidence."""

    @staticmethod
    def check(condition):
        if not condition:
            raise ValueError("invalid public semantic profile")

    def fields(self, value, keys):
        self.check(isinstance(value, dict) and set(value) == set(keys))
        return value

    def nullable_integer(self, value, *, max_value=2**53 - 1):
        self.check(value is None or _integer(value, maximum=max_value) is not None)

    def counts(self, value, keys, *, maximum=_MAX_NODES):
        self.check(isinstance(value, dict) and set(value) <= set(keys))
        for count in value.values():
            self.check(_integer(count, minimum=1, maximum=maximum) is not None)


def validate_profile(profile):
    """Raise ValueError for any unrecognized public field, enum or value."""
    spec = _PublicProfile()
    check = spec.check
    spec.fields(
        profile,
        (
            "version",
            "representation",
            "structureHash",
            "topology",
            "formats",
            "contracts",
            "reads",
            "hotspots",
            "resolution",
            "limitations",
        ),
    )
    check(type(profile["version"]) is int and profile["version"] == 1)
    representation = profile["representation"]
    check(representation in ("declared_dag", "point_kernel", "native_opaque"))
    identity = profile["structureHash"]
    if representation == "native_opaque":
        check(identity is None)
    else:
        check(isinstance(identity, str) and _SHA256.fullmatch(identity) is not None)

    topology = spec.fields(
        profile["topology"],
        (
            "nodeCount",
            "activeNodeCount",
            "bypassedNodeCount",
            "inputFrameCount",
        ),
    )
    count, active, bypassed = (
        topology[key] for key in ("nodeCount", "activeNodeCount", "bypassedNodeCount")
    )
    for value in (count, active, bypassed):
        spec.nullable_integer(value, max_value=_MAX_NODES)
    spec.nullable_integer(topology["inputFrameCount"], max_value=_MAX_PORTS)
    if representation == "native_opaque":
        check(count is active is bypassed is None)
    else:
        check(count is not None and active is not None and bypassed is not None)
        check(1 <= active <= count and active + bypassed == count)
        if representation == "point_kernel":
            check(count == 1)

    formats = spec.fields(
        profile["formats"],
        (
            "nodeKinds",
            "storageKinds",
            "bitWidths",
            "explicitSignedNodes",
            "explicitUnsignedNodes",
        ),
    )
    kinds, storage = formats["nodeKinds"], formats["storageKinds"]
    spec.counts(kinds, (*_KINDS, "point", "unspecified"))
    spec.counts(storage, (*_STORAGE, "unspecified"))
    check(sum(kinds.values()) == sum(storage.values()) == (count or 0))
    widths = formats["bitWidths"]
    check(isinstance(widths, list) and len(widths) <= 128)
    previous, total = 0, 0
    for entry in widths:
        spec.fields(entry, ("bits", "nodes"))
        bits, nodes = entry["bits"], entry["nodes"]
        check(_integer(bits, 1, 128) is not None and bits > previous)
        check(_integer(nodes, 1, _MAX_NODES) is not None)
        previous, total = bits, total + nodes
    signed, unsigned = formats["explicitSignedNodes"], formats["explicitUnsignedNodes"]
    check(_integer(signed, maximum=_MAX_NODES) is not None)
    check(_integer(unsigned, maximum=_MAX_NODES) is not None)
    check(total <= (count or 0) and signed + unsigned <= (count or 0))

    contract_names = ("boundary", "state", "rounding", "saturation")
    contracts = spec.fields(profile["contracts"], contract_names)
    check(all(value in ("declared", "unspecified") for value in contracts.values()))
    read_keys = (
        "declaredSourcePorts",
        "declaredCoordinatePorts",
        "unresolvedSourcePorts",
        "lexicallyAnalyzedNodes",
        "literalIndexReferences",
        "dynamicIndexSites",
        "physicalEvidence",
        "physicalStageCount",
        "physicalConsumerEdges",
    )
    reads = spec.fields(profile["reads"], read_keys)
    for key in read_keys:
        if key != "physicalEvidence":
            spec.nullable_integer(reads[key])
    physical = reads["physicalEvidence"]
    check(physical in ("llvm_schedule_proxy", "unavailable"))
    stage_count, edge_count = (
        reads["physicalStageCount"],
        reads["physicalConsumerEdges"],
    )
    if physical == "llvm_schedule_proxy":
        check(stage_count is not None and 1 <= stage_count <= (active or 0))
        check(edge_count is not None and edge_count <= _MAX_PORTS * stage_count)
    else:
        check(stage_count is edge_count is None)

    hotspots = spec.fields(
        profile["hotspots"],
        (
            "componentProxy",
            "largestComponent",
            "maxStageLogicPerLane",
            "maxStageReadPortsPerLane",
            "peakReplicatedCacheBits",
        ),
    )
    components = hotspots["componentProxy"]
    check(isinstance(components, dict) and set(components) <= set(_COMPONENTS))
    check(all(_number(value) is not None for value in components.values()))
    largest = max(
        (key for key in _COMPONENTS if key in components),
        key=components.get,
        default=None,
    )
    check(hotspots["largestComponent"] == largest)
    for key in (
        "maxStageLogicPerLane",
        "maxStageReadPortsPerLane",
        "peakReplicatedCacheBits",
    ):
        spec.nullable_integer(hotspots[key])
        if physical == "unavailable":
            check(hotspots[key] is None)

    resolution = spec.fields(
        profile["resolution"], ("width", "height", "basis", "conflict")
    )
    basis = resolution["basis"]
    check(
        basis
        in (
            "unavailable",
            "proxy_configuration",
            "proxy_measurement",
            "qualification_declaration",
        )
    )
    check(type(resolution["conflict"]) is bool)
    for key in ("width", "height"):
        if basis == "unavailable":
            check(resolution[key] is None and resolution["conflict"] is False)
        else:
            check(_integer(resolution[key], 1, 1_000_000) is not None)

    allowed = {
        "equivalence_unproven",
        "rtl_and_physical_area_unmeasured",
        "unsupported_native_graph",
        "source_reads_are_lexical",
        "reachability_uses_declared_edges",
        "physical_consumers_unavailable",
        "physical_consumers_from_schedule_proxy",
        *(f"{name}_contract_unspecified" for name in contract_names),
    }
    limitations = profile["limitations"]
    check(isinstance(limitations, list) and len(limitations) <= len(allowed))
    check(all(isinstance(value, str) and value in allowed for value in limitations))
    check(len(set(limitations)) == len(limitations))
