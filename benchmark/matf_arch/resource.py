"""Deterministic architecture resource proxy for the MATF DAG."""

from collections import Counter, defaultdict
from functools import lru_cache
from math import ceil, isqrt, lcm
import re

from benchmark import resource as llvm
from ispopt.intcode import compile_body

MAX_PHASE_POINTS = 16384
MAX_EXPANDED_POINTS = 2048
MAX_LANES = 16
READ_SUBCYCLES = 8
CYCLES_PER_FINE_PIXEL = 32
MEMORY_SCALE = 4096
WORD_BITS = 32


@lru_cache(maxsize=512)
def inspect_kernel(body, t, ports):
    if not ports:
        raise ValueError(
            "architecture resource kernels require at least one patch slot"
        )
    header, _ = compile_body(body, 1, ports)
    header = header.replace(
        "inline int candidate(", "__attribute__((always_inline)) inline int candidate("
    )
    base, code = llvm.ir(header, "candidate", t)
    pointers = {base: 0}
    reads = set()
    for row in code.splitlines():
        line = row.partition(";")[0].strip()
        dest, _, operation = line.partition(" = ")
        if operation.startswith("getelementptr "):
            src = re.search(r"\bptr (%[-\w.]+)", operation)
            index = re.search(r", i\d+ (-?\d+)$", operation)
            elem = re.search(r"\b(i8|i32), ptr", operation)
            if (
                src
                and index
                and elem
                and src[1] in pointers
                and operation.count(",") == 2
            ):
                pointers[dest] = pointers[src[1]] + int(index[1]) * (
                    1 if elem[1] == "i8" else 4
                )
        if operation.startswith("load "):
            src = re.search(r"\bload i32, ptr (%[-\w.]+)", operation)
            if not src or src[1] not in pointers:
                raise ValueError(
                    "architecture resource model requires static patch loads"
                )
            index, remainder = divmod(pointers[src[1]], 4)
            if remainder or not 0 <= index < ports:
                raise ValueError(
                    "LLVM architecture resource load lies outside the patch"
                )
            reads.add(index)
    size = 1 + isqrt(ports - 1)
    report = llvm.cost(
        {"header": header, "entry": "candidate", "threshold": t}, size, bits=0
    )
    parts = report["breakdown"]
    if parts["dynamic_pixel_read"]:
        raise ValueError("architecture resource model requires static patch loads")
    logic = report["total"] - parts["boundary_interface"]
    latency = sum(parts[key] for key in llvm.WEIGHTS if key != "row_bits_per_column")
    latency += 31 * parts["variable_div_rem"] + 7 * parts["variable_mul"]
    return frozenset(reads), logic, latency


def shape(level, width, height):
    scale = 1 << level
    return ceil(width / scale), ceil(height / scale)


def to_source(value, target_level, source_level, offset):
    delta = target_level - source_level
    base = value << delta if delta >= 0 else value >> -delta
    return base + offset


class Plan:
    def __init__(self, graph, layout):
        self.nodes = {node["id"]: node for node in graph["nodes"]}
        self.output = graph["output"]
        self.levels = {"current": 0, "reference": 0}
        self.levels.update({key: node["level"] for key, node in self.nodes.items()})
        self.reads = {}
        self.kernels = {}
        self.policies = {}
        self.active = set()
        self.visit(self.output)
        for key in self.active:
            node = self.nodes[key]
            if key == self.output or node["kind"] != "map":
                self.policies[key] = "frame"
            elif layout == "frame":
                self.policies[key] = "frame"
            elif layout == "auto":
                self.policies[key] = "line"
            else:
                self.policies[key] = node["storage"]

    def visit(self, key):
        if key not in self.nodes or key in self.active:
            return
        self.active.add(key)
        node = self.nodes[key]
        ports = node["inputs"]
        selected, logic, latency = inspect_kernel(node["body"], node["t"], len(ports))
        self.kernels[key] = logic, latency
        self.reads[key] = [ports[i] for i in sorted(selected)]
        for port in self.reads[key]:
            if "source" in port:
                self.visit(port["source"])

    @lru_cache(maxsize=512)
    def sources(self, key):
        result = set()
        for port in self.reads[key]:
            source = port.get("source")
            if not source:
                continue
            if self.policies.get(source) == "inline":
                result.update(self.sources(source))
            else:
                result.add(source)
        return result

    def physical(self):
        return [
            key
            for key in self.nodes
            if key in self.active and self.policies[key] != "inline"
        ]

    def consumer_map(self):
        users = defaultdict(set)
        for key in self.physical():
            for source in self.sources(key):
                users[source].add(key)
        return users

    def set_line_policy(self, layout):
        users = self.consumer_map()
        for key in self.physical():
            if self.policies[key] != "line":
                continue
            consumers = users[key]
            if (
                len(consumers) != 1
                or self.nodes[next(iter(consumers))]["kind"] == "scalar"
            ):
                if layout == "auto":
                    self.policies[key] = "frame"
                else:
                    raise ValueError(
                        f"line cache {key} needs exactly one raster consumer"
                    )
        return users

    def phase_period(self, key):
        # Coordinate translation by this many destination pixels preserves
        # every source floor-division phase and all phase inputs after expansion.
        @lru_cache(maxsize=None)
        def periods(node):
            periods_seen = [1 << self.levels[node]]
            for port in self.reads[node]:
                src = port.get("source")
                if src:
                    periods_seen.append(1 << self.levels[src])
                    if self.policies.get(src) == "inline":
                        periods_seen.append(periods(src))
                elif port["coord"].startswith("phase_"):
                    periods_seen.append(port["mod"] << self.levels[node])
            return lcm(*periods_seen)

        common = periods(key)
        return common >> self.levels[key]

    def edge_radius(self, key, axis):
        @lru_cache(maxsize=None)
        def visit(node):
            radii = [0]
            for port in self.reads[node]:
                src = port.get("source")
                if not src or (src in self.nodes and self.nodes[src]["kind"] != "map"):
                    continue
                current, origin = self.levels[node], self.levels[src]
                radius = (abs(port.get(axis, 0)) + 1) * (1 << origin)
                if current != origin:
                    radius += (1 << max(current, origin)) - 1
                if self.policies.get(src) == "inline":
                    radii.append(radius + visit(src))
                else:
                    radii.append(radius)

            return max(radii)

        return ceil(visit(key) / (1 << self.levels[key]))

    def expand(self, key, y, x, dimensions):
        work = set()
        accesses = set()
        coord_ops = set()

        def walk(node, y0, x0):
            point = node, y0, x0
            if point in work:
                return
            if len(work) >= MAX_EXPANDED_POINTS:
                raise ValueError(
                    f"inline expansion exceeds {MAX_EXPANDED_POINTS} points for {key}"
                )
            work.add(point)
            for port in self.reads[node]:
                src = port.get("source")
                if src is None:
                    coord = port["coord"]
                    if coord != "pixels":
                        coord_ops.add((node, y0, x0, coord, port.get("mod")))
                elif src in self.nodes and self.nodes[src]["kind"] != "map":
                    accesses.add((src, 0, 0))
                else:
                    sy = to_source(
                        y0, self.levels[node], self.levels[src], port.get("dy", 0)
                    )
                    sx = to_source(
                        x0, self.levels[node], self.levels[src], port.get("dx", 0)
                    )
                    width, height = dimensions[src]
                    sy = min(max(0, sy), height - 1)
                    sx = min(max(0, sx), width - 1)
                    if self.policies.get(src) == "inline":
                        walk(src, sy, sx)
                    else:
                        accesses.add((src, sy, sx))

        walk(key, y, x)
        return work, accesses, coord_ops


def profile(plan, key, dimensions):
    period = plan.phase_period(key)
    width, height = dimensions[key]

    def representatives(length, axis):
        radius = plan.edge_radius(key, axis)
        if 2 * radius + period >= length:
            return range(length)
        return (*range(radius + period), *range(length - radius, length))

    yy, xx = representatives(height, "dy"), representatives(width, "dx")
    if len(yy) * len(xx) > MAX_PHASE_POINTS:
        raise ValueError(
            f"phase and boundary grid for {key} exceeds {MAX_PHASE_POINTS} points"
        )
    peaks = Counter()
    rows = Counter()
    logic = latency = operations = 0
    for y in yy:
        ranges = defaultdict(list)
        for x in xx:
            work, accesses, coords = plan.expand(key, y, x, dimensions)
            peaks |= Counter(source for source, _, _ in accesses)
            for source, sy, _ in accesses:
                ranges[source].append(sy)
            logic = max(
                logic, sum(plan.kernels[node][0] for node, _, _ in work) + len(coords)
            )
            latency = max(
                latency, sum(plan.kernels[node][1] for node, _, _ in work) + len(coords)
            )
            operations = max(operations, len(work))
        for source, values in ranges.items():
            rows[source] = max(rows[source], max(values) - min(values) + 1)
    node = plan.nodes[key]
    if node["kind"] == "sum":
        logic += 18  # 64-bit accumulator and exposed 32-bit result register.
        latency += 2
    return {
        "phase_period": period,
        "weighted_logic_per_lane": logic,
        "pipeline_fill_proxy": latency + 1,
        "max_expanded_calls_per_point": operations,
        "read_ports_per_lane": dict(peaks),
        "cache_rows": dict(rows),
    }


def _score(graph, width, height, layout):
    plan = Plan(graph, layout)
    users = plan.set_line_policy(layout)
    physical = plan.physical()
    dimensions = {
        key: (
            (1, 1)
            if plan.nodes[key]["kind"] == "scalar"
            else shape(plan.levels[key], width, height)
        )
        for key in plan.active
    }
    dimensions.update(current=(width, height), reference=(width, height))
    profiles = {key: profile(plan, key, dimensions) for key in physical}

    incidence = defaultdict(Counter)
    for consumer in physical:
        for source, reads in profiles[consumer]["read_ports_per_lane"].items():
            incidence[source][consumer] = reads

    def required_copies(source, lanes):
        return max(
            1, ceil(lanes * max(incidence[source].values(), default=0) / READ_SUBCYCLES)
        )

    def cycle_cost(lanes):
        internal = sum(
            h
            * (READ_SUBCYCLES * ceil(w / lanes) + profiles[key]["pipeline_fill_proxy"])
            for key, (w, h) in dimensions.items()
            if key in profiles
        )
        # Each extra source copy is written by broadcasting one raster pass per
        # input frame to its replicas before the first consuming stage.
        refill = sum(
            height * ceil(width / lanes)
            for source in ("current", "reference")
            if required_copies(source, lanes) > 1
        )
        return internal + refill

    deadline = CYCLES_PER_FINE_PIXEL * width * height
    lanes = next(
        (i for i in range(1, MAX_LANES + 1) if cycle_cost(i) <= deadline), None
    )
    if lanes is None:
        raise ValueError("declared architecture exceeds fixed raster throughput model")

    replicas = {key: required_copies(key, lanes) for key in dimensions}
    widths = {"current": 10, "reference": 10}
    widths.update((key, plan.nodes[key]["bits"]) for key in physical)
    intervals = defaultdict(list)
    stage_ids = {}
    for key in physical:
        if plan.policies[key] == "line":
            continue
        stage_ids[key] = len(stage_ids)

    def stage_id(node):
        while plan.policies[node] == "line":
            node = next(iter(users[node]))
        return stage_ids[node]

    caches = {}
    for key in physical:
        node = plan.nodes[key]
        w, h = dimensions[key]
        producer = stage_id(key)
        if key == plan.output:
            continue
        if plan.policies[key] == "line":
            consumer = next(iter(users[key]))
            rows = min(h, profiles[consumer]["cache_rows"][key])
            end = producer
        elif node["kind"] == "map":
            rows = h
            end = max((stage_id(user) for user in users[key]), default=producer)
        else:
            rows, w = 1, 1
            end = max((stage_id(user) for user in users[key]), default=producer)
        logical = w * rows * widths[key]
        # Scalar broadcasts are register fanout. Raster buffers use one
        # unit-address read per copy port with interleaved writes by lane.
        copies = replicas[key] if node["kind"] == "map" else 1
        bits = logical * copies
        caches[key] = {
            "policy": plan.policies[key],
            "rows": rows,
            "width": w,
            "word_bits": widths[key],
            "copies": copies,
            "logical_bits": logical,
            "replicated_bits": bits,
            "lifetime": [producer, end],
        }
        for stage in range(producer, end + 1):
            intervals[stage].append((logical, bits))

    external_replicated = sum(
        (replicas[key] - 1) * width * height * widths[key]
        for key in ("current", "reference")
    )
    peak_logical = max(
        (sum(a for a, _ in live) for live in intervals.values()), default=0
    )
    peak_replicated = max(
        (sum(b for _, b in live) for live in intervals.values()), default=0
    )
    peak_replicated += external_replicated
    points = {}
    for key in physical:
        w, h = dimensions[key]
        points[key] = w * h
    logic = lanes * sum(stage["weighted_logic_per_lane"] for stage in profiles.values())
    # Charge both geometry/address conversion and port steering as fixed
    # arithmetic/mux equivalents. External frame space is common, its ports are not.
    routing = 0
    per_frame_reads = 0
    for key, stage in profiles.items():
        n = points[key]
        for source, peak in stage["read_ports_per_lane"].items():
            routing += lanes * peak * (1 + ceil(widths[source] / 8))
            words = (
                peak
                if source in plan.nodes and plan.nodes[source]["kind"] != "map"
                else n * peak
            )
            per_frame_reads += words * widths[source]
    per_frame_writes = external_replicated
    for key, n in points.items():
        kind = plan.nodes[key]["kind"]
        copies = caches.get(key, {}).get("copies", 1)
        per_frame_writes += (n if kind == "map" else 1) * widths[key] * copies

    memory = ceil(peak_replicated / MEMORY_SCALE)
    traffic = ceil((per_frame_reads + per_frame_writes) / (width * height * WORD_BITS))
    components = {
        "logic": logic,
        "routing": routing,
        "memory": memory,
        "traffic": traffic,
    }
    sensitivity = {
        str(scale): logic + routing + traffic + ceil(peak_replicated / scale)
        for scale in (MEMORY_SCALE // 4, MEMORY_SCALE, MEMORY_SCALE * 4)
    }
    return {
        "unit": "matf_arch_llvm_schedule_proxy_v1",
        "total": sum(components.values()),
        "components": components,
        "memory_sensitivity": sensitivity,
        "layout": layout,
        "width": width,
        "height": height,
        "lanes": lanes,
        "read_subcycles": READ_SUBCYCLES,
        "cycles_per_frame_proxy": cycle_cost(lanes),
        "cycle_budget": deadline,
        "peak_logical_cache_bits": peak_logical,
        "peak_replicated_cache_bits": peak_replicated,
        "external_input_replica_bits": external_replicated,
        "read_bits_per_frame_proxy": per_frame_reads,
        "write_bits_per_frame_proxy": per_frame_writes,
        "source_read_ports_per_frame_buffer": {
            key: replicas[key] for key in ("current", "reference")
        },
        "active_layout": {
            key: plan.policies[key] for key in plan.nodes if key in plan.active
        },
        "caches": caches,
        "stages": {
            key: {**stage, "points": points[key]} for key, stage in profiles.items()
        },
    }


def score(graph, width=1920, height=1080, *, layout="declared"):
    """Evaluate a validated DAG and derive its physical storage and access plan."""
    from .graph import validate

    if layout not in {"declared", "frame", "auto"}:
        raise ValueError(f"unknown architecture layout {layout}")
    if (
        type(width) is not int
        or type(height) is not int
        or not 1 <= min(width, height) <= max(width, height) <= 8192
    ):
        raise ValueError("architecture resource dimensions must be 1 through 8192")
    return _score(validate(graph), width, height, layout)
