"""Validated integer multiscale graph and independent CPU interpreter."""

from collections import OrderedDict
from contextlib import ExitStack

import numpy as np

from ispopt.intcode import compile_body
from ispopt.kernel import Kernel


INPUT_NAMES = ("current", "reference")
LIMITS = {"nodes": 36, "ports": 96, "level": 3, "offset": 4, "work": 12_000_000}
STORAGE = ("frame", "line", "inline")
KINDS = ("map", "sum", "scalar")
LINE_ROWS = 8


def fail(message):
    raise ValueError(message)


def integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        fail(f"{label} must be an integer in {low}..{high}")
    return value


def keys(value, allowed, label):
    if not isinstance(value, dict) or set(value).difference(allowed):
        fail(f"invalid fields in {label}")


def validate(graph):
    keys(graph, ("version", "nodes", "output"), "graph")
    if graph.get("version") != 1 or type(graph.get("version")) is not int:
        fail("expected graph version 1")
    nodes = graph.get("nodes")
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= LIMITS["nodes"]:
        fail("graph needs 1..36 nodes")
    known = {name: {"kind": "map", "level": 0} for name in INPUT_NAMES}
    nodes_valid = []
    for raw in nodes:
        keys(
            raw,
            ("id", "level", "kind", "storage", "bits", "signed", "t", "body", "inputs"),
            "node",
        )
        name = raw.get("id")
        if (
            not isinstance(name, str)
            or not name.isascii()
            or not name.isidentifier()
            or len(name) > 32
            or name in known
        ):
            fail(f"invalid or duplicate node id {name!r}")
        kind = raw.get("kind", "map")
        storage = raw.get("storage", "frame")
        bits = integer(raw.get("bits", 32), 1, 32, f"{name}.bits")
        signed = raw.get("signed", False)
        level = integer(raw.get("level", 0), 0, LIMITS["level"], f"{name}.level")
        if kind not in KINDS or storage not in STORAGE or type(signed) is not bool:
            fail(f"invalid kind, storage or signed flag for {name}")
        if kind != "map" and storage != "frame":
            fail(f"{name}: global nodes use frame storage")
        if kind == "scalar" and level:
            fail(f"{name}: scalar node level must be zero")
        body = raw.get("body")
        if not isinstance(body, str) or not body.strip() or len(body) > 10000:
            fail(f"{name}: need an integer C function body up to 10000 characters")
        ports = raw.get("inputs")
        if not isinstance(ports, list) or not 1 <= len(ports) <= LIMITS["ports"]:
            fail(f"{name}: need 1..96 ports")
        valid_ports = []
        for port in ports:
            if isinstance(port, dict) and "source" in port:
                keys(port, ("source", "dy", "dx"), f"{name} source port")
                source = port["source"]
                if not isinstance(source, str) or source not in known:
                    fail(f"{name}: graph sources must be declared earlier")
                dy = integer(
                    port.get("dy", 0), -LIMITS["offset"], LIMITS["offset"], f"{name} dy"
                )
                dx = integer(
                    port.get("dx", 0), -LIMITS["offset"], LIMITS["offset"], f"{name} dx"
                )
                spatial = known[source]["kind"] == "map"
                if (spatial and kind == "scalar") or (not spatial and (dy or dx)):
                    fail(f"{name}: invalid spatial addressing of {source}")
                valid_ports.append({"source": source, "dy": dy, "dx": dx})
            else:
                keys(port, ("coord", "level", "mod"), f"{name} metadata port")
                coord = port.get("coord")
                if coord == "pixels" and "mod" not in port:
                    size_level = integer(
                        port.get("level", level),
                        0,
                        LIMITS["level"],
                        f"{name} pixel count level",
                    )
                    valid_ports.append({"coord": coord, "level": size_level})
                elif (
                    coord in ("phase_x", "phase_y")
                    and kind != "scalar"
                    and "level" not in port
                ):
                    mod = integer(port.get("mod", 2), 2, 8, f"{name} phase modulus")
                    if mod not in (2, 4, 8):
                        fail(f"{name}: phase modulus must be 2, 4 or 8")
                    valid_ports.append({"coord": coord, "mod": mod})
                else:
                    fail(f"{name}: invalid metadata port")
        node = {
            "id": name,
            "kind": kind,
            "level": level,
            "inputs": valid_ports,
            "storage": storage,
            "bits": bits,
            "signed": signed,
            "body": body,
            "t": integer(raw.get("t", 0), -1023, 1023, f"{name}.t"),
        }
        known[name] = node
        nodes_valid.append(node)
    output = graph.get("output")
    if not isinstance(output, str) or output not in {
        node["id"] for node in nodes_valid
    }:
        fail("output must name a computed node")
    final = known[output]
    if (
        final["kind"],
        final["level"],
        final["bits"],
        final["signed"],
        final["storage"],
    ) != ("map", 0, 10, False, "frame"):
        fail("output must be a level-0 unsigned 10-bit frame map")
    return {"version": 1, "nodes": nodes_valid, "output": output}


def ancestors(graph, root=None):
    by_name = {node["id"]: node for node in graph["nodes"]}
    remaining = [root or graph["output"]]
    used = set()
    while remaining:
        name = remaining.pop()
        if name in used:
            continue
        used.add(name)
        if name in by_name:
            remaining.extend(
                p["source"] for p in by_name[name]["inputs"] if "source" in p
            )
    return used


def lower(node):
    return compile_body(node["body"], 1, len(node["inputs"]))


def shape_at(shape, level):
    stride = 1 << level
    return tuple((n + stride - 1) // stride for n in shape)


def value_range(node):
    bits = node["bits"]
    if node["signed"]:
        return -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    return 0, min((1 << bits) - 1, (1 << 31) - 1)


class Executable:
    def __init__(self, graph):
        self.graph = validate(graph)
        self.nodes = {node["id"]: node for node in self.graph["nodes"]}
        self.active = ancestors(self.graph)
        if not set(INPUT_NAMES).issubset(self.active):
            fail("both input frames must have a declared output path")
        if not any(
            node["level"] > 0 and node["kind"] == "map"
            for node in self.nodes.values()
            if node["id"] in self.active
        ):
            fail("a coarse map must have a declared output path")

    def __enter__(self):
        self.stack = ExitStack()
        self.kernels = {}
        try:
            for node in self.nodes.values():
                if node["id"] not in self.active:
                    continue
                header, _ = lower(node)
                kernel = Kernel(
                    header, "candidate(p,arg)", pixels=len(node["inputs"]), checked=True
                )
                self.kernels[node["id"]] = self.stack.enter_context(kernel)
        except BaseException:
            self.stack.close()
            raise
        return self

    def __exit__(self, *args):
        self.stack.close()

    def __call__(self, current, reference, *, observe=(), replace=None):
        evaluator = Evaluation(self, current, reference, replace or {})
        output = evaluator.frame(self.graph["output"])
        observed = {name: evaluator.frame(name) for name in observe}
        return output, observed


class Evaluation:
    def __init__(self, executable, current, reference, replace):
        self.exe = executable
        self.frames = dict(
            zip(INPUT_NAMES, (np.asarray(current), np.asarray(reference)))
        )
        self.shape = self.frames["current"].shape
        self.work = 0
        self.lines = {}
        if len(self.shape) != 2 or not np.prod(self.shape):
            fail("expected nonempty two-dimensional input images")
        for image in self.frames.values():
            if (
                image.shape != self.shape
                or image.dtype.kind not in "iu"
                or image.min() < 0
                or image.max() > 1023
            ):
                fail(
                    "inputs must be same-shaped integer images with values in [0, 1023]"
                )
        self.frames.update(replace)

    def frame(self, name):
        if name not in self.frames:
            node = self.exe.nodes[name]
            if node["kind"] == "scalar":
                result = self.calculate(
                    node, np.zeros(1, dtype=int), np.zeros(1, dtype=int)
                )[0]
            else:
                shape = shape_at(self.shape, node["level"])
                y, x = np.indices(shape)
                result = self.calculate(node, y.ravel(), x.ravel()).reshape(shape)
                if node["kind"] == "sum":
                    result = np.sum(result, dtype=np.int64)
            self.checked(node, result)
            self.frames[name] = result
        return self.frames[name]

    def checked(self, node, result, *, contribution=False):
        low, high = value_range(node)
        if contribution:
            low, high = -(1 << 31), (1 << 31) - 1
        if np.any((result < low) | (result > high)):
            fail(
                f"{node['id']}: returned value outside declared {'contribution' if contribution else 'sample'} range"
            )

    def calculate(self, node, y, x):
        self.work += y.size * len(node["inputs"])
        if self.work > LIMITS["work"]:
            fail(
                "graph exceeded the interpreter sample budget; materialize high-reuse paths"
            )
        patches = np.empty((y.size, len(node["inputs"])), dtype=np.int32)
        seen = {}
        for column, port in enumerate(node["inputs"]):
            key = tuple(port.items())
            if key not in seen:
                seen[key] = self.port(node, port, y, x)
            patches[:, column] = seen[key]
        result = self.exe.kernels[node["id"]](patches, node["t"])
        self.checked(node, result, contribution=node["kind"] == "sum")
        return result

    def port(self, node, port, y, x):
        if "source" not in port:
            if port["coord"] == "pixels":
                h, w = shape_at(self.shape, port["level"])
                return h * w
            coord = x if port["coord"] == "phase_x" else y
            return coord % port["mod"]
        source = port["source"]
        upstream = self.exe.nodes.get(source)
        if upstream and upstream["kind"] != "map":
            return self.frame(source)
        source_level = upstream["level"] if upstream else 0
        diff = node["level"] - source_level
        by, bx = (y << diff, x << diff) if diff >= 0 else (y >> -diff, x >> -diff)
        h, w = shape_at(self.shape, source_level)
        by = (by + port["dy"]).clip(0, h - 1)
        bx = (bx + port["dx"]).clip(0, w - 1)
        if source in self.frames or upstream is None or upstream["storage"] == "frame":
            return self.frame(source)[by, bx]
        if upstream["storage"] == "inline":
            offsets, inverse = np.unique(by * w + bx, return_inverse=True)
            return self.calculate(upstream, offsets // w, offsets % w)[inverse]
        return self.line(upstream, by, bx, w)

    def line(self, node, y, x, width):
        cache = self.lines.setdefault(node["id"], OrderedDict())
        rows = np.unique(y)
        previous = dict(cache)
        missing = [row for row in rows if row not in previous]
        if missing:
            values = self.calculate(
                node, np.repeat(missing, width), np.tile(np.arange(width), len(missing))
            )
            previous.update(zip(missing, values.reshape(-1, width)))
        result = np.empty_like(y, dtype=np.int64)
        for row in rows:
            values = previous[row]
            use = y == row
            result[use] = values[x[use]]
            cache.pop(row, None)
            cache[row] = values
            if len(cache) > LINE_ROWS:
                cache.popitem(last=False)
        return result
