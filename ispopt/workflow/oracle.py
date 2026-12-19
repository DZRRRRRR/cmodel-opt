"""Cross-check a declared reference against one original, local C expression."""

import ast
import re

from .challenges import _ReturnSlice, source_analysis_available
from .source_math import _I32, _int_range, _ordered_nodes
from .theory_check import (
    _BINARY_NAMES,
    _DEPTH_LIMIT,
    _NODE_LIMIT,
    _UNARY_NAMES,
    _Term,
    _claim_fields,
    _interval,
    check_claim,
)


_RETURN = re.compile(r"\s*return\b([p0-9+*/%<>&|^()\[\]\s-]+);\s*", re.ASCII)
_PORT = re.compile(r"p\[(0|[1-9][0-9]{0,2})\]", re.ASCII)
_LEADING_ZERO = re.compile(r"(?<![0-9])0[0-9]", re.ASCII)
_SOURCE_LIMIT = 1024
_PORT_LIMIT = 128
_SOURCE_BINARY = {**_BINARY_NAMES, ast.Div: "trunc_div"}
del _SOURCE_BINARY[ast.FloorDiv]
_BITWISE = frozenset(("bit_and", "bit_or", "bit_xor"))
_SHIFTS = frozenset(("left_shift", "right_shift"))
_SYMBOLS = {
    "add": "+",
    "sub": "-",
    "mul": "*",
    "mod": "%",
    "left_shift": "<<",
    "right_shift": ">>",
    "bit_and": "&",
    "bit_or": "|",
    "bit_xor": "^",
    "positive": "+",
    "negative": "-",
}


def _source_tree(body):
    if type(body) is not str or len(body) > _SOURCE_LIMIT:
        raise ValueError("source expression outside the supported subset")
    match = _RETURN.fullmatch(body)
    if (
        match is None
        or _LEADING_ZERO.search(match[1])
        or any(token in body for token in ("++", "--", "//", "/*", "**"))
    ):
        raise ValueError("source expression outside the supported subset")
    # The supported binary operators have the same precedence in C and Python.
    # The Python AST is purely syntactic and does not assign division semantics.
    try:
        return ast.parse("(" + match[1] + ")", mode="eval").body
    except (SyntaxError, ValueError, RecursionError):
        pass
    raise ValueError("source expression outside the supported subset")


def _port_index(node):
    if (
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Name)
        and node.value.id == "p"
        and isinstance(node.slice, ast.Constant)
        and type(node.slice.value) is int
        and 0 <= node.slice.value < _PORT_LIMIT
    ):
        return node.slice.value
    raise ValueError("source port outside the supported subset")


def _reads(body, port_count):
    try:
        tree = _source_tree(body)
        return {
            _port_index(node)
            for node in ast.walk(tree)
            if isinstance(node, ast.Subscript)
        }
    except ValueError:
        if source_analysis_available():
            return _ReturnSlice(port_count).reads(body)
    return set()


def _active_node(graph, node_id):
    message = "source node is outside the active original output path"
    if type(graph) is not dict or type(node_id) is not str:
        raise ValueError(message)
    rows = graph.get("nodes")
    if type(rows) is not list or not 1 <= len(rows) <= 128:
        raise ValueError(message)
    normalized = []
    for row in rows:
        if type(row) is not dict:
            raise ValueError(message)
        ports = row.get("inputs", [])
        if type(ports) is not list or len(ports) > _PORT_LIMIT:
            raise ValueError(message)
        normalized.append(
            {
                **row,
                "inputs": [
                    {"source": port} if type(port) is str else port for port in ports
                ],
            }
        )
    nodes, structural = _ordered_nodes({"version": 1, **graph, "nodes": normalized})
    if node_id not in structural:
        raise ValueError(message)

    # A declared edge alone is not evidence that a downstream return reads it.
    pending, visited = [graph["output"]], set()
    while pending:
        name = pending.pop()
        if name == node_id:
            return next(row for row in rows if row["id"] == name)
        if name in visited:
            continue
        visited.add(name)
        node = nodes[name]
        ports = node["inputs"]
        for index in _reads(node.get("body"), len(ports)):
            if index < len(ports) and type(ports[index]) is dict:
                source = ports[index].get("source")
                if type(source) is str and source in structural:
                    pending.append(source)
    raise ValueError(message)


def _port_bindings(node, bindings, variables):
    if type(bindings) is not dict or bindings.keys() != variables.keys():
        raise ValueError("source ports have no complete binding")
    port_count = len(node["inputs"]) if "inputs" in node else _PORT_LIMIT
    ports = {}
    for variable, binding in bindings.items():
        match = (
            _PORT.fullmatch(binding)
            if type(binding) is str and len(binding) <= 6
            else None
        )
        if match is None:
            raise ValueError("source ports have no complete binding")
        index = int(match[1])
        if index >= port_count or index in ports:
            raise ValueError("source ports have no complete binding")
        ports[index] = variable
    return ports


def _int32(term, variables):
    # Signed remainder expands into ordinary arithmetic. Count repeated
    # operands before traversing the expanded expression for interval checks.
    pending = [term]
    for _ in range(_NODE_LIMIT):
        if not pending:
            break
        pending.extend(pending.pop().operands)
    if pending:
        raise ValueError("source expression exceeds the arithmetic budget")
    interval = _interval(term, variables)
    if interval[0] < _I32[0] or interval[1] > _I32[1]:
        raise ValueError("source expression signed 32-bit safety is unestablished")
    return interval


def _source_term(tree, variables, ports):
    visited = 0

    def convert(node, depth=1):
        nonlocal visited
        visited += 1
        if visited > _NODE_LIMIT or depth > _DEPTH_LIMIT:
            raise ValueError("source expression exceeds the arithmetic budget")
        if isinstance(node, ast.Constant) and type(node.value) is int:
            term = _Term("constant", value=node.value)
        elif isinstance(node, ast.Subscript):
            index = _port_index(node)
            if index not in ports:
                raise ValueError("source ports have no complete binding")
            term = _Term("variable", value=ports[index])
        elif isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_NAMES:
            term = _Term(
                _UNARY_NAMES[type(node.op)], (convert(node.operand, depth + 1),)
            )
        elif isinstance(node, ast.BinOp) and type(node.op) in _SOURCE_BINARY:
            operation = _SOURCE_BINARY[type(node.op)]
            left, right = convert(node.left, depth + 1), convert(node.right, depth + 1)
            if operation in _SHIFTS or operation in _BITWISE:
                lhs, rhs = _interval(left, variables), _interval(right, variables)
                if not _portable_operands(operation, lhs, rhs):
                    raise ValueError("source arithmetic semantics are unestablished")
            term = (
                _source_remainder(left, right, variables)
                if operation == "mod"
                else _Term(operation, (left, right))
            )
        else:
            raise ValueError("source expression outside the supported subset")
        _int32(term, variables)
        return term

    return convert(tree)


def _portable_operands(operation, left, right):
    if operation in _SHIFTS:
        return left[0] >= 0 and 0 <= right[0] <= right[1] <= 31
    return left[0] >= 0 and right[0] >= 0


def _source_remainder(left, right, variables):
    quotient = _Term("trunc_div", (left, right))
    _int32(quotient, variables)
    lhs, rhs = _interval(left, variables), _interval(right, variables)
    if (lhs[0] >= 0 and rhs[0] > 0) or (lhs[1] <= 0 and rhs[1] < 0):
        return _Term("mod", (left, right))
    # C signed remainder uses a quotient truncated toward zero.
    return _Term("sub", (left, _Term("mul", (quotient, right))))


def _formula(term):
    operation = term.operation
    if operation in ("constant", "variable"):
        return str(term.value)
    if operation == "trunc_div":
        left, right = map(_formula, term.operands)
        return f"trunc_div({left},{right})"
    if len(term.operands) == 1:
        return f"({_SYMBOLS[operation]}{_formula(term.operands[0])})"
    left, right = map(_formula, term.operands)
    return f"({left}{_SYMBOLS[operation]}{right})"


def _node_range(node):
    kind = node.get("kind", "map")
    if kind not in ("map", "scalar", "sum"):
        raise ValueError("unknown source node kind")
    if "bits" not in node and "signed" not in node:
        return _I32
    bits = node.get("bits", 32)
    signed = node.get("signed", False)
    if type(bits) is int and bits == 32 and signed is False:
        # The evaluator shares a signed int32 kernel ABI for unsigned samples.
        return 0, _I32[1]
    return _int_range(bits, signed)


def _checked_source_term(graph, node, tree, ports, variables):
    nodes = {item["id"]: item for item in graph["nodes"]}
    inputs = node.get("inputs", ())
    for index, variable in ports.items():
        if index >= len(inputs):
            continue
        port = inputs[index]
        source = port.get("source") if type(port) is dict else port
        low, high = (
            _node_range(nodes[source])
            if type(source) is str and source in nodes
            else _I32
        )
        first, last = variables[variable]
        if first < low or last > high:
            raise ValueError("declared domain does not fit the source port format")

    term = _source_term(tree, variables, ports)
    low, high = _node_range(node)
    # A sum body returns an int32 contribution. The node format applies to the
    # full reduction, which this local term cannot evaluate.
    if node.get("kind") != "sum":
        first, last = _interval(term, variables)
        if first < low or last > high:
            raise ValueError("original return does not fit the declared node format")
    return term


def assess_source(graph, node_id, bindings, claim):
    """Compare a local source return with the model reference on its declared domain."""
    node = _active_node(graph, node_id)
    try:
        variables, _ = _claim_fields(claim)
        ports = _port_bindings(node, bindings, variables)
        term = _checked_source_term(
            graph, node, _source_tree(node.get("body")), ports, variables
        )
        result = check_claim(
            {
                "variables": claim["variables"],
                "reference": _formula(term),
                "alternative": claim["reference"],
                "tolerance": 0,
            }
        )
    except ValueError:
        return {"status": "declared_subproblem", "check": None}
    return {
        "status": {
            "counterexample": "reference_mismatch",
            "exhaustive_domain": "source_exhaustive",
            "sampled_domain": "source_sampled",
        }[result["status"]],
        "check": result,
    }


def local_reference(graph, node_id, bindings, variables):
    """Derive the reference directly from a live original node, with no model formula."""
    node = _active_node(graph, node_id)
    ports = _port_bindings(node, bindings, variables)
    tree = _source_tree(node.get("body"))
    used = {
        _port_index(item) for item in ast.walk(tree) if isinstance(item, ast.Subscript)
    }
    if used != ports.keys():
        raise ValueError("bind exactly the ports read by the original return")
    return _checked_source_term(graph, node, tree, ports, variables)
