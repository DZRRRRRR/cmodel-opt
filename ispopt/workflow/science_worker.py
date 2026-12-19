"""Trusted entry point staged into the operating-system science sandbox."""

import ast
import json
from math import isfinite, prod
import operator
import re
import resource
import sys


_ELEMENTS = 65536
_WORK = 2_000_000
_DEPTH = 32
_NODES = 448
_ITERATIONS = 4096
_MAGNITUDE = 1e100
_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_COMPARE = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_ELEMENTWISE = {
    "abs": 1,
    "sqrt": 1,
    "sin": 1,
    "cos": 1,
    "exp": 1,
    "log": 1,
    "floor": 1,
    "ceil": 1,
    "trunc": 1,
    "sign": 1,
    "minimum": 2,
    "maximum": 2,
    "real": 1,
    "imag": 1,
    "clip": 3,
    "where": 3,
}
_REDUCTIONS = {"sum", "mean", "min", "max"}
_FFT = {"fft", "ifft", "rfft", "irfft"}
_FUNCTIONS = (
    set(_ELEMENTWISE)
    | _REDUCTIONS
    | {"array", "zeros", "stack", "reshape", "convolve", "dot", "roll", "diff"}
)
_TYPES = (
    ast.Module,
    ast.Load,
    ast.Store,
    ast.Assign,
    ast.AugAssign,
    ast.If,
    ast.For,
    ast.Name,
    ast.Subscript,
    ast.Slice,
    ast.Constant,
    ast.Tuple,
    ast.List,
    ast.Call,
    ast.BinOp,
    ast.UnaryOp,
    ast.Compare,
    ast.BoolOp,
    ast.And,
    ast.Or,
    ast.MatMult,
    ast.Not,
    *_BINARY,
    *_COMPARE,
    *_UNARY,
)
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,31}\Z")
_RESERVED = {"np", "len", "range", "int", "float"}
_MODES = {"full", "same", "valid"}


class _Rejected(ValueError):
    pass


def _require(condition, code="syntax"):
    if not condition:
        raise _Rejected(code)


def _function(term):
    if isinstance(term, ast.Name) and term.id in {"len", "int", "float", "range"}:
        return term.id
    if isinstance(term, ast.Attribute):
        owner = term.value
        if isinstance(owner, ast.Name) and owner.id == "np" and term.attr in _FUNCTIONS:
            return "np." + term.attr
        if (
            isinstance(owner, ast.Attribute)
            and owner.attr == "fft"
            and isinstance(owner.value, ast.Name)
            and owner.value.id == "np"
            and term.attr in _FFT
        ):
            return "fft." + term.attr
    raise _Rejected("syntax")


def _target(node, inputs):
    name = node.value if isinstance(node, ast.Subscript) else node
    _require(
        isinstance(name, ast.Name)
        and name.id not in _RESERVED
        and name.id not in inputs
    )


def _count(loop):
    term = loop.iter
    _require(
        isinstance(loop.target, ast.Name)
        and not loop.orelse
        and isinstance(term, ast.Call)
        and isinstance(term.func, ast.Name)
        and term.func.id == "range"
        and not term.keywords
        and len(term.args) == 1
    )
    count = term.args[0]
    _require(
        (isinstance(count, ast.Constant) and type(count.value) is int)
        or (
            isinstance(count, ast.Call)
            and isinstance(count.func, ast.Name)
            and count.func.id == "len"
            and not count.keywords
            and len(count.args) == 1
            and isinstance(count.args[0], ast.Name)
        )
    )
    return count


def _validate(body, inputs):
    stk = [(body, 1)]
    total = 0
    while stk:
        node, depth = stk.pop()
        total += 1
        _require(total <= _NODES and depth <= _DEPTH, "budget")
        _require(isinstance(node, _TYPES))
        if isinstance(node, ast.Call):
            _require(not node.keywords and len(node.args) <= 4)
            _function(node.func)
            children = node.args
        elif isinstance(node, ast.Assign):
            _require(len(node.targets) == 1)
            _target(node.targets[0], inputs)
            children = ast.iter_child_nodes(node)
        elif isinstance(node, ast.AugAssign):
            _target(node.target, inputs)
            _require(type(node.op) in _BINARY)
            children = ast.iter_child_nodes(node)
        elif isinstance(node, ast.For):
            _target(node.target, inputs)
            _count(node)
            children = ast.iter_child_nodes(node)
        else:
            if isinstance(node, ast.Name):
                _require(bool(_NAME.fullmatch(node.id)) and node.id not in _RESERVED)
            if isinstance(node, ast.Subscript):
                _require(not isinstance(node.value, ast.Slice))
            if isinstance(node, ast.Constant):
                value = node.value
                _require(
                    (type(value) is int and abs(value) <= 2**53 - 1)
                    or (
                        type(value) is float
                        and isfinite(value)
                        and abs(value) <= _MAGNITUDE
                    )
                    or (type(value) is str and value in _MODES)
                )
            children = ast.iter_child_nodes(node)
        stk.extend((child, depth + 1) for child in children)


class _Frame:
    def __init__(self, np, raw_inputs):
        self.np = np
        self.remaining = _WORK
        self.values = {
            name: np.array(column, dtype=np.float64)
            for name, column in raw_inputs.items()
        }
        for value in self.values.values():
            value.flags.writeable = False

    def debit(self, cost=1):
        self.remaining -= cost
        _require(self.remaining >= 0, "budget")

    def shape(self, shape):
        _require(
            len(shape) <= 3 and all(0 <= dim <= _ELEMENTS for dim in shape), "budget"
        )
        size = prod(shape)
        _require(size <= _ELEMENTS, "budget")
        self.debit(max(1, size))
        return shape

    def number(self, value):
        np = self.np
        _require(
            type(value) in (int, float, bool)
            or isinstance(value, (np.ndarray, np.number, np.bool_)),
            "arithmetic",
        )
        return value

    def index(self, value):
        _require(type(value) is int or isinstance(value, self.np.integer), "arithmetic")
        return int(value)

    def scalar(self, value):
        self.number(value)
        _require(not isinstance(value, self.np.ndarray), "arithmetic")
        return value

    def shape_args(self, value):
        terms = value if isinstance(value, tuple) else (value,)
        return self.shape(tuple(self.index(term) for term in terms))

    def broadcast(self, args):
        self.shape(
            self.np.broadcast_shapes(*(self.np.shape(self.number(arg)) for arg in args))
        )

    def matrix(self, left, right):
        np = self.np
        a, b = (np.shape(self.number(value)) for value in (left, right))
        _require(1 <= len(a) <= 2 and 1 <= len(b) <= 2, "budget")
        self.shape((*a[:-1], *b[1:]))
        self.debit(prod((*a, *b[1:])))
        return np.matmul(left, right)

    def numeric_tree(self, term, depth=0):
        # Account for array construction before NumPy can allocate a broadcast.
        self.debit()
        if isinstance(term, tuple):
            _require(depth < 3, "budget")
            size = 0
            for item in term:
                size += self.numeric_tree(item, depth + 1)
                _require(size <= _ELEMENTS, "budget")
            return size
        return self.np.size(self.number(term))

    def call(self, name, args):
        np = self.np
        if name in {"len", "int", "float"}:
            _require(len(args) == 1)
            if name == "len":
                _require(isinstance(self.number(args[0]), np.ndarray), "arithmetic")
                return len(args[0])
            value = self.scalar(args[0])
            _require(bool(np.isfinite(value)) and abs(value) <= 2**53 - 1, "arithmetic")
            return (int if name == "int" else float)(value)
        if name == "range":
            # Interpreted only as the shape of a for statement.
            raise _Rejected("syntax")
        if name.startswith("fft."):
            _require(len(args) == 1)
            shape = np.shape(self.number(args[0]))
            _require(bool(shape) and shape[-1] > 0, "arithmetic")
            n = shape[-1]
            out = (n - 1) * 2 if name == "fft.irfft" else n
            self.shape((*shape[:-1], max(n, out)))
            self.debit(prod(shape[:-1]) * max(n, out) * (max(n, out).bit_length() + 1))
            return getattr(np.fft, name[4:])(args[0])
        op = name[3:]
        if op in _ELEMENTWISE:
            _require(len(args) == _ELEMENTWISE[op])
            self.broadcast(args)
        elif op in _REDUCTIONS | {"roll", "diff"}:
            _require(1 <= len(args) <= (2 if op != "diff" else 1))
            self.shape(np.shape(self.number(args[0])))
            if len(args) == 2:
                args[1] = self.index(args[1])
        elif op in {"array", "stack"}:
            _require(len(args) == 1 or (op == "stack" and len(args) == 2))
            if op == "stack":
                _require(isinstance(args[0], tuple) and bool(args[0]), "arithmetic")
                for item in args[0]:
                    self.number(item)
                if len(args) == 2:
                    args[1] = self.index(args[1])
            self.debit(self.numeric_tree(args[0]))
            if op == "array":
                return np.array(
                    args[0],
                    dtype=np.complex128 if np.iscomplexobj(args[0]) else np.float64,
                )
        elif op == "zeros":
            _require(len(args) == 1)
            args[0] = self.shape_args(args[0])
        elif op == "reshape":
            _require(len(args) == 2)
            self.number(args[0])
            args[1] = self.shape_args(args[1])
        elif op == "convolve":
            _require(len(args) == 3 and type(args[2]) is str and args[2] in _MODES)
            for i in range(2):
                if isinstance(args[i], tuple):
                    self.debit(self.numeric_tree(args[i]))
                    args[i] = np.asarray(args[i])
            a, b = (np.shape(self.number(item)) for item in args[:2])
            _require(len(a) == len(b) == 1 and bool(a[0]) and bool(b[0]), "arithmetic")
            self.shape((a[0] + b[0] - 1,))
            self.debit(a[0] * b[0])
        elif op == "dot":
            _require(len(args) == 2)
            return self.matrix(*args)
        else:
            raise _Rejected("syntax")
        return getattr(np, op)(*args)

    def math(self, binary, left, right):
        if isinstance(binary, ast.MatMult):
            return self.matrix(left, right)
        self.broadcast((left, right))
        value = _BINARY[type(binary)](left, right)
        if type(value) in (int, float):
            _require(isfinite(value) and abs(value) <= _MAGNITUDE, "arithmetic")
        return value

    def expression(self, node):
        self.debit()
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            _require(node.id in self.values, "arithmetic")
            return self.values[node.id]
        if isinstance(node, (ast.Tuple, ast.List)):
            return tuple(self.expression(term) for term in node.elts)
        if isinstance(node, ast.Subscript):
            value = self.expression(node.value)
            _require(isinstance(value, self.np.ndarray), "arithmetic")
            return value[self.selection(node.slice)]
        if isinstance(node, ast.UnaryOp):
            value = self.expression(node.operand)
            if isinstance(node.op, ast.Not):
                return not self.scalar(value)
            self.broadcast((value,))
            return _UNARY[type(node.op)](value)
        if isinstance(node, ast.BinOp):
            return self.math(
                node.op, self.expression(node.left), self.expression(node.right)
            )
        if isinstance(node, ast.Compare):
            if len(node.ops) == 1:
                left = self.expression(node.left)
                right = self.expression(node.comparators[0])
                self.broadcast((left, right))
                return _COMPARE[type(node.ops[0])](left, right)
            left = self.scalar(self.expression(node.left))
            for op, term in zip(node.ops, node.comparators, strict=True):
                right = self.scalar(self.expression(term))
                if not _COMPARE[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.BoolOp):
            combine = all if isinstance(node.op, ast.And) else any
            return combine(self.scalar(self.expression(term)) for term in node.values)
        if isinstance(node, ast.Call):
            value = self.call(
                _function(node.func), [self.expression(term) for term in node.args]
            )
            if isinstance(value, self.np.ndarray):
                self.shape(value.shape)
            return value
        raise _Rejected("syntax")

    def selection(self, node):
        self.debit()
        if isinstance(node, ast.Tuple):
            _require(len(node.elts) <= 3)
            return tuple(self.selection(term) for term in node.elts)
        if isinstance(node, ast.Slice):
            return slice(
                *(
                    None if part is None else self.index(self.expression(part))
                    for part in (node.lower, node.upper, node.step)
                )
            )
        return self.index(self.expression(node))

    def assign(self, target, value):
        if isinstance(target, ast.Name):
            self.values[target.id] = value
        else:
            array = self.expression(target.value)
            _require(isinstance(array, self.np.ndarray), "arithmetic")
            location = self.selection(target.slice)
            self.broadcast((array[location], value))
            array[location] = value

    def block(self, body):
        for statement in body:
            self.debit()
            if isinstance(statement, ast.Assign):
                self.assign(statement.targets[0], self.expression(statement.value))
            elif isinstance(statement, ast.AugAssign):
                self.assign(
                    statement.target,
                    self.math(
                        statement.op,
                        self.expression(statement.target),
                        self.expression(statement.value),
                    ),
                )
            elif isinstance(statement, ast.If):
                condition = self.scalar(self.expression(statement.test))
                self.block(statement.body if condition else statement.orelse)
            elif isinstance(statement, ast.For):
                count = self.index(self.expression(_count(statement)))
                _require(0 <= count <= _ITERATIONS, "budget")
                for i in range(count):
                    self.debit()
                    self.values[statement.target.id] = i
                    self.block(statement.body)
            else:
                raise _Rejected("syntax")


def run(np, code, inputs):
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        raise _Rejected("syntax") from None
    _validate(tree, inputs)
    frame = _Frame(np, inputs)
    with np.errstate(over="raise", invalid="raise", divide="raise"):
        frame.block(tree.body)
    result = frame.values.get("result")
    if isinstance(result, tuple):
        _require(frame.numeric_tree(result) <= _ELEMENTS, "budget")
        result = np.asarray(result)
    size = len(next(iter(inputs.values())))
    _require(
        isinstance(result, np.ndarray)
        and result.shape == (size,)
        and result.dtype.kind in "biuf"
        and bool(np.all(np.isfinite(result)))
        and bool(np.all(np.abs(result) <= _MAGNITUDE)),
        "result",
    )
    if result.dtype.kind == "b":
        result = result.astype(np.int8)
    return result.tolist()


def _limits():
    resource.setrlimit(resource.RLIMIT_CPU, (4, 4))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (1024**3, 1024**3))


def main():
    try:
        _limits()
        sys.path.append(sys.argv[1])
        import numpy as np
    except (OSError, ValueError, ImportError):
        return {"error": "library"}
    try:
        document = json.loads(sys.stdin.buffer.read(768 * 1024 + 1))
        return run(np, document["code"], document["inputs"])
    except _Rejected as error:
        return {"error": str(error)}
    except (
        ValueError,
        TypeError,
        OverflowError,
        ArithmeticError,
        IndexError,
        MemoryError,
    ):
        return {"error": "arithmetic"}
    except (KeyError, RecursionError):
        return {"error": "protocol"}


if __name__ == "__main__":
    print(json.dumps(main(), allow_nan=False, separators=(",", ":")))
