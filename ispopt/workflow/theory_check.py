"""Bounded checks of local integer claims in the pre-experiment research stage."""

import ast
from dataclasses import dataclass
from hashlib import sha256
from itertools import product
from math import prod
import operator
import re


_VARIABLES = ("x", "y", "z", "w")
_CLAIM_FIELDS = frozenset(("variables", "reference", "alternative", "tolerance"))
_INPUT_MIN, _INPUT_MAX = -(1 << 15), (1 << 15) - 1
_VALUE_MIN, _VALUE_MAX = -(1 << 63), (1 << 63) - 1
_MAX_ERROR = _VALUE_MAX - _VALUE_MIN
_POINT_LIMIT = 4096
_TEXT_LIMIT, _NODE_LIMIT, _DEPTH_LIMIT = 512, 96, 20
_EXPRESSION_TEXT = re.compile(r"[a-zA-Z0-9_+*/%<>&|^(), \t-]+", re.ASCII)

_BINARY_NAMES = {
    ast.Add: "add",
    ast.Sub: "sub",
    ast.Mult: "mul",
    ast.FloorDiv: "floor_div",
    ast.Mod: "mod",
    ast.LShift: "left_shift",
    ast.RShift: "right_shift",
    ast.BitAnd: "bit_and",
    ast.BitOr: "bit_or",
    ast.BitXor: "bit_xor",
}
_UNARY_NAMES = {ast.UAdd: "positive", ast.USub: "negative"}
_CALL_ARITY = {"abs": (1, 1), "min": (2, 4), "max": (2, 4), "trunc_div": (2, 2)}
_DIVISION = frozenset(("floor_div", "trunc_div", "mod"))
_SHIFTS = frozenset(("left_shift", "right_shift"))
_BITWISE = frozenset(("bit_and", "bit_or", "bit_xor"))


def _trunc_div(left, right):
    quotient = abs(left) // abs(right)
    return -quotient if (left < 0) != (right < 0) else quotient


_OPERATIONS = {
    "add": operator.add,
    "sub": operator.sub,
    "mul": operator.mul,
    "floor_div": operator.floordiv,
    "mod": operator.mod,
    "left_shift": operator.lshift,
    "right_shift": operator.rshift,
    "bit_and": operator.and_,
    "bit_or": operator.or_,
    "bit_xor": operator.xor,
    "positive": operator.pos,
    "negative": operator.neg,
    "abs": abs,
    "min": min,
    "max": max,
    "trunc_div": _trunc_div,
}


@dataclass(frozen=True)
class _Term:
    operation: str
    operands: tuple = ()
    value: int | str | None = None


def expression_contract():
    """Describe the supported claim schema and the limits of a check."""
    return (
        'Use exactly {"variables":{"x":[lo,hi]},"reference":"...",'
        '"alternative":"...","tolerance":0}. Declare one to four of x,y,z,w as '
        "independent inclusive signed 16-bit integer ranges. Tolerance is a nonnegative "
        "integer up to 2^64-1 and bounds the absolute output difference. Expressions use "
        "Python integer precedence, parentheses, + - * // % << >> & | ^, unary + -, "
        "abs(a), min/max with 2 to 4 arguments, and trunc_div(a,b). // rounds down, "
        "% has the divisor sign when nonzero, >> is arithmetic, and trunc_div rounds "
        "toward zero. There is no wraparound. Literals and every evaluated expression "
        "must fit signed 64 bits, divisions need nonzero divisors, and shifts need "
        "counts from 0 to 63. Each expression allows up to 512 ASCII characters, "
        "96 expression nodes and 20 levels. Checks cover the whole Cartesian domain "
        "through 4096 points (exhaustive_domain) and otherwise use deterministic "
        "boundary and stratified samples (sampled_domain). For sampling, interval "
        "checks must establish safe arithmetic across the domain. A counterexample "
        "disproves the formula claim, a sampled pass covers only tested inputs, and "
        "an exhaustive pass covers only the declared formulas and domain."
    )


def _checked(value):
    if not _VALUE_MIN <= value <= _VALUE_MAX:
        raise ValueError("signed 64-bit expression range cannot be established")
    return value


def _parse(source, variables):
    if (
        type(source) is not str
        or len(source) > _TEXT_LIMIT
        or not _EXPRESSION_TEXT.fullmatch(source)
    ):
        raise ValueError("unsupported expression text or length")
    # Raise outside the handler so the syntax exception cannot expose input text.
    try:
        root = ast.parse(source.strip(), mode="eval").body
    except (SyntaxError, ValueError, RecursionError):
        root = None
    if root is None:
        raise ValueError("invalid expression syntax")

    visited = 0

    def convert(node, depth):
        nonlocal visited
        visited += 1
        if visited > _NODE_LIMIT or depth > _DEPTH_LIMIT:
            raise ValueError("expression complexity limit exceeded")
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return _Term("constant", value=_checked(node.value))
        if isinstance(node, ast.Name) and node.id in variables:
            return _Term("variable", value=node.id)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_NAMES:
            if (
                type(node.op) is ast.USub
                and isinstance(node.operand, ast.Constant)
                and type(node.operand.value) is int
                and node.operand.value == -_VALUE_MIN
            ):
                # Python represents the signed 64-bit minimum as a negated literal.
                return _Term("constant", value=_VALUE_MIN)
            return _Term(
                _UNARY_NAMES[type(node.op)], (convert(node.operand, depth + 1),)
            )
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_NAMES:
            return _Term(
                _BINARY_NAMES[type(node.op)],
                (convert(node.left, depth + 1), convert(node.right, depth + 1)),
            )
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _CALL_ARITY
            and not node.keywords
        ):
            minimum, maximum = _CALL_ARITY[node.func.id]
            if minimum <= len(node.args) <= maximum:
                return _Term(
                    node.func.id,
                    tuple(convert(argument, depth + 1) for argument in node.args),
                )
        raise ValueError("unsupported integer expression")

    return convert(root, 1)


def _apply(operation, values):
    if operation in _DIVISION and values[1] == 0:
        raise ValueError("zero divisor is possible in the declared domain")
    if operation in _SHIFTS and not 0 <= values[1] <= 63:
        raise ValueError("shift count must stay between 0 and 63")
    return _checked(_OPERATIONS[operation](*values))


def _evaluate(term, inputs):
    if term.operation == "constant":
        return term.value
    if term.operation == "variable":
        return inputs[term.value]
    return _apply(
        term.operation, tuple(_evaluate(operand, inputs) for operand in term.operands)
    )


def _bitwise_bounds(operation, left, right):
    # The maximum signed width of the operands also bounds their bitwise result.
    low = min(left[0], right[0])
    high = max(left[1], right[1])
    sign_bit = 1 << max((~min(low, -1)).bit_length(), max(high, 0).bit_length())
    if operation == "bit_and":
        nonnegative = [bound[1] for bound in (left, right) if bound[0] >= 0]
        if nonnegative:
            return 0, min(nonnegative)
        if high < 0:
            return -sign_bit, -1
    if operation == "bit_or" and (left[1] < 0 or right[1] < 0):
        return -sign_bit, -1
    if operation == "bit_xor":
        if (left[1] < 0 and right[0] >= 0) or (right[1] < 0 and left[0] >= 0):
            return -sign_bit, -1
        if high < 0:
            return 0, sign_bit - 1
    if low >= 0:
        return 0, sign_bit - 1
    return -sign_bit, sign_bit - 1


def _interval(term, variables):
    operation = term.operation
    if operation == "constant":
        return term.value, term.value
    if operation == "variable":
        return variables[term.value]
    operands = [_interval(operand, variables) for operand in term.operands]
    if all(low == high for low, high in operands):
        result = _apply(operation, [low for low, _ in operands])
        return result, result
    if operation in ("min", "max"):
        select = _OPERATIONS[operation]
        return select(low for low, _ in operands), select(high for _, high in operands)
    if operation == "abs" and operands[0][0] <= 0 <= operands[0][1]:
        return 0, _checked(max(map(abs, operands[0])))
    if len(operands) == 2 and term.operands[0] == term.operands[1]:
        if operation in ("sub", "bit_xor"):
            return 0, 0
        if operation in ("bit_and", "bit_or"):
            return operands[0]
    if operation in _DIVISION and operands[1][0] <= 0 <= operands[1][1]:
        raise ValueError("zero divisor is possible in the declared domain")
    if operation == "mod":
        low, high = operands[1]
        return (0, high - 1) if low > 0 else (low + 1, 0)
    if operation in _BITWISE:
        return _bitwise_bounds(operation, *operands)
    # The remaining operators attain their interval extrema at corners.
    corners = [_apply(operation, values) for values in product(*operands)]
    return min(corners), max(corners)


def _anchor_values(bounds, *, around_zero):
    low, high = bounds
    middle = (-1, 0, 1) if around_zero else (low + 1, (low + high) // 2, high - 1)
    points = (low, *middle, high)
    return sorted({point for point in points if low <= point <= high})


def _point_at(index, axes):
    point = []
    for low, high in reversed(axes):
        index, offset = divmod(index, high - low + 1)
        point.append(low + offset)
    return tuple(reversed(point))


def _points(axes, domain_size):
    if domain_size <= _POINT_LIMIT:
        yield from product(*(range(low, high + 1) for low, high in axes))
        return

    seen = set()
    for around_zero in (False, True):
        for point in product(
            *(_anchor_values(axis, around_zero=around_zero) for axis in axes)
        ):
            if point not in seen:
                seen.add(point)
                yield point
    # Draw one stable point from each disjoint stratum of the flattened grid.
    for ordinal in range(_POINT_LIMIT):
        stratum = ordinal * 2531 % _POINT_LIMIT
        start = stratum * domain_size // _POINT_LIMIT
        stop = (stratum + 1) * domain_size // _POINT_LIMIT
        offset = int.from_bytes(sha256(stratum.to_bytes(2, "big")).digest()[:8], "big")
        point = _point_at(start + offset % (stop - start), axes)
        if point not in seen:
            seen.add(point)
            yield point
            if len(seen) == _POINT_LIMIT:
                return


def _claim_fields(claim):
    if (
        type(claim) is not dict
        or len(claim) != len(_CLAIM_FIELDS)
        or any(type(key) is not str or key not in _CLAIM_FIELDS for key in claim)
    ):
        raise ValueError("invalid integer claim fields")
    variables = claim["variables"]
    if (
        type(variables) is not dict
        or not 1 <= len(variables) <= len(_VARIABLES)
        or any(type(name) is not str or name not in _VARIABLES for name in variables)
    ):
        raise ValueError("invalid integer claim variables")
    bounds = {}
    for name in _VARIABLES:
        if name not in variables:
            continue
        interval = variables[name]
        if (
            type(interval) is not list
            or len(interval) != 2
            or any(type(endpoint) is not int for endpoint in interval)
            or not _INPUT_MIN <= interval[0] <= interval[1] <= _INPUT_MAX
        ):
            raise ValueError("invalid signed 16-bit input range")
        bounds[name] = tuple(interval)
    tolerance = claim["tolerance"]
    if type(tolerance) is not int or not 0 <= tolerance <= _MAX_ERROR:
        raise ValueError("invalid integer claim tolerance")
    return bounds, tolerance


def check_claim(claim):
    """Check a local claim and return the observed error and optional witness."""
    variables, tolerance = _claim_fields(claim)
    reference = _parse(claim["reference"], variables)
    alternative = _parse(claim["alternative"], variables)
    axes = tuple(variables.values())
    domain_size = prod(high - low + 1 for low, high in axes)
    status = "exhaustive_domain"
    if domain_size > _POINT_LIMIT:
        # A sampled pass requires safety on untested inputs as well.
        _interval(reference, variables)
        _interval(alternative, variables)
        status = "sampled_domain"

    checked = 0
    max_error = 0
    witness = None
    for point in _points(axes, domain_size):
        inputs = dict(zip(variables, point))
        expected = _evaluate(reference, inputs)
        actual = _evaluate(alternative, inputs)
        error = abs(expected - actual)
        checked += 1
        if error > max_error:
            max_error = error
            if error > tolerance:
                witness = {
                    "inputs": inputs,
                    "reference": expected,
                    "alternative": actual,
                    "error": error,
                }
    return {
        "status": "counterexample" if witness is not None else status,
        "checked": checked,
        "domain_size": domain_size,
        "max_error": max_error,
        "witness": witness,
    }
