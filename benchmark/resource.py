"""Deterministic Clang IR resource proxy for the three window tasks."""

from dataclasses import dataclass
import json
from collections import Counter
import re
import subprocess
import sys

UNIT = "weighted_llvm_ir_proxy"
WEIGHTS = {
    "row_bits_per_column": 4,
    "add_sub": 4,
    "constant_mul": 8,
    "variable_mul": 32,
    "constant_div_rem": 12,
    "variable_div_rem": 64,
    "constant_shift": 0,
    "variable_shift": 12,
    "logic": 2,
    "compare": 3,
    "select": 3,
    "control": 2,
    "dynamic_pixel_read": 48,
}
INTRINSICS = {
    "abs": {"add_sub": 1, "compare": 1, "select": 1},
    "smin": {"compare": 1, "select": 1},
    "smax": {"compare": 1, "select": 1},
    "umin": {"compare": 1, "select": 1},
    "umax": {"compare": 1, "select": 1},
    "fshl": {"variable_shift": 1},
    "fshr": {"variable_shift": 1},
    "ctpop": {"add_sub": 5, "logic": 4},
    "ctlz": {"compare": 5, "select": 5},
    "cttz": {"compare": 5, "select": 5},
    "bitreverse": {},
    "bswap": {},
    "trap": {},
    "assume": {},
    "lifetime": {},
    "experimental": {},
}


def compiler():
    return subprocess.check_output(["clang++", "--version"], text=True).strip()


def ir(header, entry, t):
    body, count = re.subn(r"\bfor\s*\(", "\n#pragma clang loop unroll(full)\nfor (", header)
    code = body + f'\nextern "C" int resource_entry(const int *p) {{ return {entry}(p, {t}); }}\n'
    proc = subprocess.run(
        ["clang++", "-x", "c++", "-", "-std=c++17", "-O2", "-fno-vectorize",
         "-fno-slp-vectorize", "-fno-discard-value-names", "-Wno-pragma-once-outside-header",
         "-S", "-emit-llvm", "-o", "-"],
        input=code, capture_output=True, text=True, timeout=15,
    )
    if proc.returncode:
        raise ValueError(f"资源代理编译失败 {proc.stderr[:500]}")
    if count and "loop not unrolled" in proc.stderr:
        raise ValueError("资源代理编译器未能完全展开常量循环")
    match = re.search(r"^define [^\n]* @resource_entry\(ptr[^\n]* (%[-\w.]+)\)[^\n]*\{\n(.*?)^\}", proc.stdout, re.M | re.S)
    if not match:
        raise ValueError("资源代理未找到固定接口 LLVM 函数")
    return match[1], match[2]


def assert_acyclic(graph):
    visited, active = set(), set()

    def visit(label):
        if label in active:
            raise ValueError("资源代理中存在未展开循环")
        if label not in visited:
            active.add(label)
            for successor in graph.get(label, []):
                visit(successor)
            active.remove(label)
            visited.add(label)

    for node in graph:
        visit(node)


def cost(request, size, bits=10):
    base_ptr, code = ir(request["header"], request["entry"], request["threshold"])
    counts = Counter(dict.fromkeys(WEIGHTS, 0))
    counts.update({"boundary_interface": 1, "static_pixel_load": 0, "unique_static_pixels": 0})
    ptrs, pixels = {base_ptr: 0}, set()
    block = "entry"
    graph = {}
    for row in code.splitlines():
        line = row.split(";", 1)[0].strip()
        if not line:
            continue
        if line.endswith(":"):
            block = line[:-1]
            continue
        dest, sep, op_line = line.partition(" = ")
        if not sep:
            dest, op_line = None, dest
        if op_line.startswith(("tail call ", "musttail call ")):
            op_line = op_line.split(" ", 1)[1]
        op = op_line.split(" ", 1)[0]
        if op == "getelementptr":
            fields = op_line.split(",")
            index = re.fullmatch(r"\s*i\d+ (-?\d+)\s*", fields[-1])
            src = re.search(r"\bptr (%[-\w.]+)", op_line)
            elem = re.match(r"getelementptr(?: \w+)* (i8|i32),", op_line)
            offset = ptrs.get(src[1]) if src and len(fields) == 3 and elem else None
            if offset is None or not index:
                ptrs[dest] = None
            else:
                ptrs[dest] = offset + int(index[1]) * (1 if elem[1] == "i8" else 4)
        elif op == "load":
            src = re.search(r"\bload i32, ptr (%[-\w.]+)", op_line)
            if not src:
                raise ValueError("资源代理中出现非标量像素读")
            offset = ptrs.get(src[1])
            if offset is None:
                counts["dynamic_pixel_read"] += 1
            else:
                if offset % 4 or not 0 <= offset // 4 < size**2:
                    raise ValueError("资源代理中出现无效静态像素读")
                pixels.add(offset // 4)
                counts["static_pixel_load"] += 1
        elif op in ("add", "sub"):
            counts["add_sub"] += 1
        elif op in ("mul", "udiv", "sdiv", "urem", "srem", "shl", "lshr", "ashr"):
            args = [part.strip().rsplit(" ", 1)[-1] for part in op_line.split(",", 2)[:2]]
            const = [bool(re.fullmatch(r"-?\d+", arg)) for arg in args]
            if op == "mul":
                counts["constant_mul" if any(const) else "variable_mul"] += 1
            elif op in ("udiv", "sdiv", "urem", "srem"):
                counts["constant_div_rem" if const[1] else "variable_div_rem"] += 1
            else:
                counts["constant_shift" if const[1] else "variable_shift"] += 1
        elif op in ("and", "or", "xor"):
            counts["logic"] += 1
        elif op == "icmp":
            counts["compare"] += 1
        elif op == "select":
            counts["select"] += 1
        elif op in ("br", "switch"):
            targets = re.findall(r"label %([-\w.]+)", op_line)
            graph.setdefault(block, []).extend(targets)
            if op == "br":
                counts["control"] += len(targets) == 2
            else:
                raise ValueError("资源代理中出现未支持的 switch")
        elif op == "phi":
            counts["select"] += max(0, op_line.count("[") - 1)
        elif op == "call":
            name = re.search(r"@llvm\.([^. (]+)", op_line)
            if not name or name[1] not in INTRINSICS:
                raise ValueError("资源代理中出现未支持的调用 " + op_line[:130])
            counts.update(INTRINSICS[name[1]])
        elif op not in ("trunc", "zext", "sext", "ret", "unreachable", "freeze", "bitcast"):
            raise ValueError("资源代理中出现未支持的指令 " + op_line[:130])
    assert_acyclic(graph)
    counts["unique_static_pixels"] = len(pixels)
    # Any unresolved pixel address conservatively retains every window row.
    if counts["dynamic_pixel_read"]:
        span = size - 1
    elif pixels:
        span = max(pixels) // size - min(pixels) // size
    else:
        span = 0
    counts["row_bits_per_column"] = span * bits
    return {"total": score(counts), "unit": UNIT, "breakdown": dict(counts)}


def score(parts, row_weight=4):
    return parts["boundary_interface"] + sum(
        parts[name] * (row_weight if name == "row_bits_per_column" else weight)
        for name, weight in WEIGHTS.items()
    )


if __name__ == "__main__":
    json.dump(cost(json.load(sys.stdin), int(sys.argv[1])), sys.stdout)
