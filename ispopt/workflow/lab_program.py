"""Interpret bounded integer experiments without executing host-language code."""

import ast
from dataclasses import dataclass
import operator
import re

from .theory_check import _apply, _BINARY_NAMES, _CALL_ARITY, _checked, _UNARY_NAMES


MAX_SOURCE = 4096
_MAX_ROWS = 4096
_MAX_NODES = 384
_MAX_DEPTH = 32
_MAX_ITERATIONS = 32
_MAX_ARRAY = 16
_MAX_ROW_STEPS = 2048
_MAX_BATCH_STEPS = 1_048_576
_INPUTS = frozenset(("x", "y", "z", "w", "u", "v", "s", "t"))
_LOCAL = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,31}\Z")
_RESERVED = frozenset(("range", *_CALL_ARITY))
_COMPARE = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


def describe():
    return (
        "ASCII integer experiment. Assign scalar result for each row. Inputs: "
        "x,y,z,w,u,v,s,t; supplied inputs are read-only. Use single assignment, "
        "augmented assignment, if/else, for i in range(n) with literal 0<=n<=32, "
        "and fresh list literals of at most 16 integers with zero-based indexing "
        "and indexed assignment. Conditions support comparisons, and/or/not, "
        "returning 0 or 1. Use + - * // % << >> & | ^, abs, min/max and "
        "trunc_div(a,b) to round toward zero. // floors and % follows the divisor. "
        "Integers and intermediates fit signed 64 bits; no wraparound. No other "
        "syntax or calls. Limits: 4096 ASCII characters, 384 AST nodes, 32 levels, "
        "4096 rows, 2048 steps per row and 1048576 steps in the batch. The static "
        "budget counts the worst branch and all bounded loop iterations."
    )


def _name(name):
    if not _LOCAL.fullmatch(name) or name in _RESERVED:
        raise ValueError("use a short local name distinct from reserved operations")
    return name


def _target(target, inputs):
    if isinstance(target, ast.Name):
        name, cost = _name(target.id), 1
    elif isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
        name, cost = _name(target.value.id), 1 + _expression_cost(target.slice)
    else:
        raise ValueError("assign to a local name or index of a local list")
    if name in inputs:
        raise ValueError("input variables are read-only")
    return cost


def _expression_cost(node):
    if isinstance(node, ast.Constant) and type(node.value) is int:
        _checked(node.value)
        return 1
    if isinstance(node, ast.Name):
        _name(node.id)
        return 1
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        _name(node.value.id)
        return 1 + _expression_cost(node.slice)
    if isinstance(node, ast.UnaryOp):
        if (
            isinstance(node.op, ast.USub)
            and isinstance(node.operand, ast.Constant)
            and type(node.operand.value) is int
            and node.operand.value == 1 << 63
        ):
            return 1
        if type(node.op) in _UNARY_NAMES or isinstance(node.op, ast.Not):
            return 1 + _expression_cost(node.operand)
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_NAMES:
        return 1 + _expression_cost(node.left) + _expression_cost(node.right)
    if isinstance(node, ast.BoolOp) and type(node.op) in (ast.And, ast.Or):
        return 1 + sum(map(_expression_cost, node.values))
    if isinstance(node, ast.Compare) and all(type(op) in _COMPARE for op in node.ops):
        return (
            1
            + _expression_cost(node.left)
            + sum(map(_expression_cost, node.comparators))
        )
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and not node.keywords
    ):
        if node.func.id in _CALL_ARITY:
            minimum, maximum = _CALL_ARITY[node.func.id]
            if minimum <= len(node.args) <= maximum:
                return 1 + sum(map(_expression_cost, node.args))
    raise ValueError("unsupported integer expression")


def _loop_count(statement):
    call = statement.iter
    if (
        not isinstance(statement.target, ast.Name)
        or statement.orelse
        or not isinstance(call, ast.Call)
        or not isinstance(call.func, ast.Name)
        or call.func.id != "range"
        or call.keywords
        or len(call.args) != 1
        or not isinstance(call.args[0], ast.Constant)
        or type(call.args[0].value) is not int
        or not 0 <= call.args[0].value <= _MAX_ITERATIONS
    ):
        raise ValueError(
            "use for name in range(n) with literal n from 0 to 32 and no loop else"
        )
    return call.args[0].value


def _block_cost(body, inputs):
    total = 0
    for statement in body:
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target = statement.targets[0]
            cost = _target(target, inputs)
            if isinstance(statement.value, ast.List):
                if (
                    not isinstance(target, ast.Name)
                    or len(statement.value.elts) > _MAX_ARRAY
                ):
                    raise ValueError(
                        "assign a list of at most 16 integers to a local name"
                    )
                cost += 1 + sum(map(_expression_cost, statement.value.elts))
            else:
                cost += _expression_cost(statement.value)
        elif (
            isinstance(statement, ast.AugAssign) and type(statement.op) in _BINARY_NAMES
        ):
            cost = 2 * _target(statement.target, inputs) + _expression_cost(
                statement.value
            )
        elif isinstance(statement, ast.If):
            cost = max(
                _block_cost(statement.body, inputs),
                _block_cost(statement.orelse, inputs),
            )
            cost += _expression_cost(statement.test)
        elif isinstance(statement, ast.For):
            count = _loop_count(statement)
            _target(statement.target, inputs)
            cost = count * (1 + _block_cost(statement.body, inputs))
        else:
            raise ValueError("use assignment, if/else, or a bounded for loop")
        total += 1 + cost
        if total > _MAX_ROW_STEPS:
            raise ValueError("program exceeds the per-row step budget")
    return total


def _tree(source):
    if (
        type(source) is not str
        or len(source) > MAX_SOURCE
        or not source.isascii()
        or not source.strip()
    ):
        raise ValueError("program must contain 1 to 4096 ASCII characters")
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        raise ValueError("invalid program syntax or nesting") from None
    pending = [(tree, 1)]
    count = 0
    while pending:
        node, depth = pending.pop()
        count += 1
        if count > _MAX_NODES or depth > _MAX_DEPTH:
            raise ValueError("program exceeds the AST node or nesting limit")
        pending.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    return tree


def _samples(samples):
    if type(samples) is not list or not 1 <= len(samples) <= _MAX_ROWS:
        raise ValueError("supply 1 to 4096 rows of integer inputs")
    first = samples[0]
    if (
        type(first) is not dict
        or len(first) > len(_INPUTS)
        or any(type(key) is not str for key in first)
        or not first.keys() <= _INPUTS
    ):
        raise ValueError("input names must come from x,y,z,w,u,v,s,t")
    inputs = first.keys()
    for row in samples:
        if (
            type(row) is not dict
            or len(row) != len(inputs)
            or any(type(key) is not str for key in row)
            or row.keys() != inputs
        ):
            raise ValueError("all rows must have the same input names")
        for value in row.values():
            if type(value) is not int:
                raise ValueError("input values must be signed 64-bit integers")
            _checked(value)
    return inputs


@dataclass
class _Frame:
    values: dict

    def integer(self, name):
        value = self.values.get(name)
        if type(value) is not int:
            raise ValueError("read an initialized scalar integer")
        return value

    def item(self, node):
        values = self.values.get(node.value.id)
        index = self.expression(node.slice)
        if type(values) is not list or not 0 <= index < len(values):
            raise ValueError("index must reference an initialized list within bounds")
        return values, index

    def expression(self, node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return self.integer(node.id)
        if isinstance(node, ast.Subscript):
            values, index = self.item(node)
            return values[index]
        if isinstance(node, ast.UnaryOp):
            if isinstance(node.op, ast.Not):
                return int(not self.expression(node.operand))
            if (
                isinstance(node.op, ast.USub)
                and isinstance(node.operand, ast.Constant)
                and node.operand.value == 1 << 63
            ):
                return -(1 << 63)
            return _apply(_UNARY_NAMES[type(node.op)], (self.expression(node.operand),))
        if isinstance(node, ast.BinOp):
            return _apply(
                _BINARY_NAMES[type(node.op)],
                (self.expression(node.left), self.expression(node.right)),
            )
        if isinstance(node, ast.BoolOp):
            combine = all if isinstance(node.op, ast.And) else any
            return int(combine(self.expression(value) for value in node.values))
        if isinstance(node, ast.Compare):
            left = self.expression(node.left)
            for op, term in zip(node.ops, node.comparators, strict=True):
                right = self.expression(term)
                if not _COMPARE[type(op)](left, right):
                    return 0
                left = right
            return 1
        return _apply(node.func.id, tuple(self.expression(arg) for arg in node.args))

    def assign(self, target, value):
        if isinstance(target, ast.Name):
            self.values[target.id] = value
        else:
            values, index = self.item(target)
            values[index] = value

    def block(self, body):
        for statement in body:
            if isinstance(statement, ast.Assign):
                term = statement.value
                value = (
                    [self.expression(item) for item in term.elts]
                    if isinstance(term, ast.List)
                    else self.expression(term)
                )
                self.assign(statement.targets[0], value)
            elif isinstance(statement, ast.AugAssign):
                operation = _BINARY_NAMES[type(statement.op)]
                self.assign(
                    statement.target,
                    _apply(
                        operation,
                        (
                            self.expression(statement.target),
                            self.expression(statement.value),
                        ),
                    ),
                )
            elif isinstance(statement, ast.If):
                self.block(
                    statement.body
                    if self.expression(statement.test)
                    else statement.orelse
                )
            else:
                for index in range(statement.iter.args[0].value):
                    self.values[statement.target.id] = index
                    self.block(statement.body)


def evaluate(source: str, samples: list[dict[str, int]]) -> list[int]:
    """Evaluate a safe program independently on every supplied observation."""
    tree = _tree(source)
    inputs = _samples(samples)
    cost = _block_cost(tree.body, inputs)
    if cost * len(samples) > _MAX_BATCH_STEPS:
        raise ValueError("program exceeds the total batch step budget")
    results = []
    for row in samples:
        frame = _Frame(row.copy())
        frame.block(tree.body)
        if type(value := frame.values.get("result")) is not int:
            raise ValueError("assign an integer result for every row")
        results.append(value)
    return results
