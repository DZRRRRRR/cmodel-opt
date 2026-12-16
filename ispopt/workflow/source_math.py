"""Bounded source-level arithmetic observations for version-1 spatial graphs.

An observation describes a local integer expression and explicit proof obligations.
It does not execute a graph, use evaluation feedback, or certify a rewrite.
"""

from collections import Counter
from dataclasses import dataclass
from math import gcd, isqrt
import re


_I32 = (-(2**31), 2**31 - 1)
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,31}", re.ASCII)
_LEX = re.compile(
    r"[ \t\r\n\v\f]+|[A-Za-z_][A-Za-z_0-9]*|[0-9]+|>>|[+*()/;\[\]-]", re.ASCII
)
_INTEGER = re.compile(r"0|[1-9][0-9]{0,9}", re.ASCII)
_LIMITATIONS = (
    "single_return_affine_map_subset",
    "int32_model_requires_adapter_confirmation",
    "boundary_and_coordinate_mapping_unverified",
    "graph_equivalence_and_physical_cost_unmeasured",
)
_UNPROVEN = (
    "preserve_source_offsets_and_boundary",
    "validate_integer_and_storage_semantics",
)


class _OutsideSubset(ValueError):
    pass


def _fail(code):
    raise _OutsideSubset(code)


def _obj(value):
    return value if isinstance(value, dict) else {}


def _name(value):
    return isinstance(value, str) and len(value) <= 32 and _NAME.fullmatch(value)


def _within(value, limits):
    return value[0] >= limits[0] and value[1] <= limits[1]


def _int_range(bits, signed):
    if type(bits) is not int or not 1 <= bits <= 32 or type(signed) is not bool:
        _fail("unknown_sample_format")
    if signed:
        return -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    if bits == 32:
        _fail("unknown_sample_format")
    return 0, (1 << bits) - 1


def _valid_range(value):
    return (
        isinstance(value, (tuple, list))
        and len(value) == 2
        and all(type(end) is int for end in value)
        and _I32[0] <= value[0] <= value[1] <= _I32[1]
    )


def _scale(bounds, multiplier):
    endpoints = bounds[0] * multiplier, bounds[1] * multiplier
    return min(endpoints), max(endpoints)


def _add(left, right):
    return left[0] + right[0], left[1] + right[1]


def _divide(value, divisor):
    return value // divisor if value >= 0 else -((-value) // divisor)


def _tokens(body):
    if not isinstance(body, str) or len(body) > 4096 or not body.isascii():
        _fail("unsupported_lexical_form")
    tokens = []
    cursor = 0
    while cursor < len(body):
        match = _LEX.match(body, cursor)
        if match is None:
            _fail("unsupported_lexical_form")
        cursor = match.end()
        token = match[0]
        if not token.isspace():
            tokens.append(token)
    if len(tokens) > 384:
        _fail("expression_limit")
    return tokens


@dataclass
class _Affine:
    coefficients: dict
    bias: int
    bounds: tuple


def _literal(value):
    if not _INTEGER.fullmatch(value):
        _fail("unsupported_integer_literal")
    number = int(value)
    if number > _I32[1]:
        _fail("unsupported_integer_literal")
    return number


def _checked(coefficients, bias, bounds):
    if abs(bias) > 2**31 or any(abs(value) > 2**31 for value in coefficients.values()):
        _fail("coefficient_limit")
    return _Affine(coefficients, bias, bounds)


class _Expression:
    def __init__(self, body, port_ranges):
        self.tokens = _tokens(body)
        self.cursor = 0
        self.port_ranges = port_ranges
        self.bounds_fit = True
        self.reads = set()
        self.top_additive = False
        self.normalizer = ("identity", 1)

    def peek(self):
        return self.tokens[self.cursor] if self.cursor < len(self.tokens) else ""

    def take(self, expected=None):
        token = self.peek()
        if not token or (expected is not None and expected != token):
            _fail("unsupported_expression")
        self.cursor += 1
        return token

    def checked(self, coefficients, bias, bounds):
        self.bounds_fit &= _within(bounds, _I32)
        return _checked(coefficients, bias, bounds)

    def affine(self, minimum=0, depth=0):
        if depth > 24:
            _fail("expression_limit")
        token = self.take()
        if token == "p":
            self.take("[")
            index = _literal(self.take())
            self.take("]")
            if index >= len(self.port_ranges):
                _fail("port_out_of_bounds")
            bounds = self.port_ranges[index]
            if bounds is None:
                _fail("unsupported_read")
            self.reads.add(index)
            left = _Affine({index: 1}, 0, bounds)
        elif token in ("+", "-"):
            # C tokenizes adjacent ++/-- greedily. Reject them before parsing.
            operand = self.affine(30, depth + 1)
            factor = 1 if token == "+" else -1
            left = self.checked(
                {
                    index: factor * value
                    for index, value in operand.coefficients.items()
                },
                factor * operand.bias,
                _scale(operand.bounds, factor),
            )
        elif token == "(":
            left = self.affine(depth=depth + 1)
            self.take(")")
        else:
            number = _literal(token)
            left = _Affine({}, number, (number, number))
        precedences = {"+": 10, "-": 10, "*": 20}
        while self.peek() in precedences and precedences[self.peek()] >= minimum:
            operator = self.take()
            if depth == 0 and operator in ("+", "-"):
                self.top_additive = True
            right = self.affine(precedences[operator] + 1, depth + 1)
            if operator == "*":
                if left.coefficients and right.coefficients:
                    _fail("nonlinear_expression")
                if right.coefficients:
                    left, right = right, left
                factor = right.bias
                left = self.checked(
                    {
                        index: factor * value
                        for index, value in left.coefficients.items()
                    },
                    factor * left.bias,
                    _scale(left.bounds, factor),
                )
            else:
                factor = 1 if operator == "+" else -1
                combined = left.coefficients.copy()
                for index, value in right.coefficients.items():
                    combined[index] = combined.get(index, 0) + factor * value
                left = self.checked(
                    combined,
                    left.bias + factor * right.bias,
                    _add(left.bounds, _scale(right.bounds, factor)),
                )
        return left

    def parse(self):
        self.take("return")
        if any(
            first == second == char
            for first, second in zip(self.tokens, self.tokens[1:])
            for char in ("+", "-")
        ):
            _fail("unsupported_increment_or_decrement")
        if not self.tokens or self.tokens[-1] != ";":
            _fail("unsupported_expression")
        self.tokens.pop()
        # Remove complete surrounding parentheses so a terminal normalizer can
        # be recognized without treating division as left associative with +.
        while self.peek() == "(" and self._closing(self.cursor) == len(self.tokens) - 1:
            self.cursor += 1
            self.tokens.pop()
        numerator = self.affine()
        operator = self.peek()
        if operator in ("/", ">>"):
            self.take()
            parentheses = 0
            while self.peek() == "(":
                self.take()
                parentheses += 1
                if parentheses > 24:
                    _fail("expression_limit")
            value = _literal(self.take())
            for _ in range(parentheses):
                self.take(")")
            if operator == "/":
                # Division binds more tightly than an unparenthesized sum.
                if self.top_additive:
                    _fail("division_requires_parenthesized_numerator")
                if value == 0:
                    _fail("invalid_normalizer")
            elif value > 30:
                _fail("invalid_normalizer")
            self.normalizer = (
                ("truncating_division", value)
                if operator == "/"
                else ("right_shift", 1 << value)
            )
        if self.peek():
            _fail("unsupported_expression")
        return numerator

    def _closing(self, start):
        depth = 0
        for index in range(start, len(self.tokens)):
            token = self.tokens[index]
            depth += (token == "(") - (token == ")")
            if depth == 0:
                return index
        return -1


@dataclass
class _Kernel:
    node: str
    level: int
    source: str
    source_level: object
    taps: dict
    bias: int
    method: str
    divisor: int
    source_range: tuple
    range_basis: str
    numerator_range: tuple
    output_range: tuple
    declared_range: object
    range_status: str

    def rounding(self):
        return {"method": self.method, "divisor": self.divisor, "bias": self.bias}


def _dot_range(weights, source_range, bias=0):
    result = (bias, bias)
    for weight in weights:
        result = _add(result, _scale(source_range, weight))
    return result


def _level(value):
    return value if type(value) is int and 0 <= value <= 16 else None


def _input_contract(objective):
    contract = _obj(_obj(objective).get("graph"))
    ranges = _obj(contract.get("input_ranges"))
    frames = contract.get("input_frames")
    frames = frames[:128] if isinstance(frames, list) else []
    matf = (
        _obj(_obj(objective).get("cost_model")).get("unit")
        == "matf_arch_llvm_schedule_proxy_v1"
        and contract.get("node_body")
        == "checked int candidate(const int *p, int t) body; p ports are ordered"
    )
    values = {}
    for name in frames:
        if _name(name):
            values[name] = (_I32, None, "unknown_int32_port_range")
            if _valid_range(ranges.get(name)):
                values[name] = (tuple(ranges[name]), 0, "declared_input_range")
            elif matf:
                values[name] = ((0, 1023), 0, "matf_input_contract")
    return values


def _spatial_port(port, upstream, inputs, analyzed):
    if not isinstance(port, dict) or set(port) - {"source", "dx", "dy"}:
        return None
    source = port.get("source")
    if not _name(source):
        return None
    dy, dx = port.get("dy", 0), port.get("dx", 0)
    if any(type(offset) is not int or abs(offset) > 32 for offset in (dy, dx)):
        return None
    if source in upstream:
        node = upstream[source]
        if node.get("kind", "map") != "map":
            return None
        level = _level(node.get("level", 0))
        try:
            bounds = (
                _int_range(node["bits"], node.get("signed", False))
                if "bits" in node
                else _I32
            )
        except _OutsideSubset:
            return None
        basis = "declared_map_format" if "bits" in node else "unknown_int32_port_range"
        prior = analyzed.get(source)
        if (
            prior is not None
            and prior.range_status == "fits_under_declared_ranges_and_int32_model"
        ):
            bounds, basis = prior.output_range, "derived_within_declared_map_format"
    else:
        bounds, level, basis = inputs.get(
            source, (_I32, None, "unknown_int32_port_range")
        )
    return source, dy, dx, bounds, level, basis


def _kernel(node, upstream, inputs, analyzed):
    if node.get("kind", "map") != "map":
        _fail("nonmap_node")
    ports = node.get("inputs")
    level = _level(node.get("level", 0))
    if not isinstance(ports, list) or not 1 <= len(ports) <= 128 or level is None:
        _fail("unsupported_port_declarations")
    declared_range = (
        _int_range(node["bits"], node.get("signed", False)) if "bits" in node else None
    )
    resolved = [_spatial_port(port, upstream, inputs, analyzed) for port in ports]
    expression = _Expression(
        node.get("body"), [port[3] if port else None for port in resolved]
    )
    numerator = expression.parse()
    if len({resolved[index][0] for index in expression.reads}) != 1:
        _fail("not_single_spatial_source")
    source, _, _, bounds, source_level, basis = resolved[min(expression.reads)]
    taps = Counter()
    for index, weight in numerator.coefficients.items():
        _, dy, dx, *_ = resolved[index]
        taps[dy, dx] += weight
    taps = {offset: value for offset, value in taps.items() if value}
    if not 1 <= len(taps) <= 36:
        _fail("tap_limit_or_empty")
    numerator_range = _dot_range(taps.values(), bounds, numerator.bias)
    method, divisor = expression.normalizer
    if method == "right_shift" and numerator_range[0] < 0:
        _fail("negative_right_shift_not_covered")
    output_range = tuple(_divide(value, divisor) for value in numerator_range)
    if basis == "unknown_int32_port_range":
        range_status = "source_range_required"
    elif not expression.bounds_fit:
        range_status = "ast_int32_bound_unproven"
    elif declared_range is None:
        range_status = "output_format_required"
    elif not _within(output_range, declared_range):
        range_status = "output_format_bound_unproven"
    else:
        range_status = "fits_under_declared_ranges_and_int32_model"
    return _Kernel(
        node["id"],
        level,
        source,
        source_level,
        taps,
        numerator.bias,
        method,
        divisor,
        bounds,
        basis,
        numerator_range,
        output_range,
        declared_range,
        range_status,
    )


def _axis(taps):
    ys, xs = (set(coords) for coords in zip(*taps))
    if ys == {0} and len(xs) >= 2:
        return "x", {x: value for (_, x), value in taps.items()}
    if xs == {0} and len(ys) >= 2:
        return "y", {y: value for (y, _), value in taps.items()}
    return None


def _rank_one(taps):
    ys, xs = (sorted(set(coords)) for coords in zip(*taps))
    if min(len(ys), len(xs)) < 2 or len(ys) * len(xs) != len(taps):
        return None
    pivot = [taps[ys[0], x] for x in xs]
    common = gcd(*pivot)
    x_axis = {x: value // common for x, value in zip(xs, pivot)}
    y_axis = {}
    divisor = x_axis[xs[0]]
    for y in ys:
        coefficient, remainder = divmod(taps[y, xs[0]], divisor)
        if remainder or any(taps[y, x] != coefficient * x_axis[x] for x in xs):
            return None
        y_axis[y] = coefficient
    return {"x": x_axis, "y": y_axis}


def _outline(weights):
    return [[offset, value] for offset, value in sorted(weights.items())]


def _format_range(bounds):
    lower, upper = bounds
    signed = lower < 0
    width = max(
        1,
        (max(upper, 0).bit_length() + 1) if signed else upper.bit_length(),
        ((-lower - 1).bit_length() + 1) if signed else 0,
    )
    return {"min": lower, "max": upper, "minimum_bits": width, "signed": signed}


def _details(kernel):
    return {
        "node": kernel.node,
        "source": kernel.source,
        "levels": {"node": kernel.level, "source": kernel.source_level},
        "rounding": kernel.rounding(),
        "range": {
            "status": kernel.range_status,
            "input_basis": kernel.range_basis,
            "input": _format_range(kernel.source_range),
            "numerator": _format_range(kernel.numerator_range),
            "output": _format_range(kernel.output_range),
        },
    }


def _dot_cost(weights):
    return {
        "adds": len(weights) - 1,
        "constant_multiplies": sum(abs(w) > 1 for w in weights),
    }


def _schedule_bounds(weights, source_range, bias=0):
    # Bound an accumulator even if positive and negative terms are interleaved.
    # Include zero, every product, every partial sum, and the bias addition.
    lower, upper = min(bias, 0), max(bias, 0)
    for weight in weights:
        left, right = _scale(source_range, weight)
        lower += min(left, 0)
        upper += max(right, 0)
    return lower, upper


def _axis_info(direction, weights, source_range):
    result = {"axis": direction, "taps": _outline(weights)}
    positions = sorted(weights)
    center_twice = positions[0] + positions[-1]
    if any(
        weights.get(center_twice - position) != weights[position]
        for position in positions
    ):
        return result
    pairs = [[lo, center_twice - lo] for lo in positions if lo * 2 < center_twice]
    result["symmetry"] = {"center_twice": center_twice, "pairs": pairs}
    savings = sum(abs(weights[lo]) > 1 for lo, _ in pairs)
    if savings:
        pair_range = _scale(source_range, 2)
        fold_products = [_scale(pair_range, weights[lo]) for lo, _ in pairs]
        result["symmetric_preadd"] = {
            "constant_multiplies_saved_per_dot": savings,
            "preadd": _format_range(pair_range),
            "int32_preadd_and_products_fit": all(
                _within(bounds, _I32) for bounds in [pair_range, *fold_products]
            ),
        }
    return result


def _symmetry(taps):
    ys, xs = zip(*taps)
    twice_y, twice_x = min(ys) + max(ys), min(xs) + max(xs)
    result = {}
    if all(taps.get((twice_y - y, x)) == w for (y, x), w in taps.items()):
        result["y_center_twice"] = twice_y
    if all(taps.get((y, twice_x - x)) == w for (y, x), w in taps.items()):
        result["x_center_twice"] = twice_x
    return result


def _factor_proposal(kernel, factors):
    # Consider scale on either integer axis. Prefer the feasible first-pass
    # order with the narrowest intermediate, then deterministic axis order.
    transposed = _rank_one({(x, y): w for (y, x), w in kernel.taps.items()})
    schedules = []
    for direction, first_pass, second_pass in (
        ("x", factors["x"], factors["y"]),
        ("y", transposed["x"], transposed["y"]),
    ):
        other = "y" if direction == "x" else "x"
        intermediate = _dot_range(first_pass.values(), kernel.source_range)
        first_bounds = _schedule_bounds(first_pass.values(), kernel.source_range)
        final_bounds = _schedule_bounds(second_pass.values(), intermediate, kernel.bias)
        fits = _within(first_bounds, _I32) and _within(final_bounds, _I32)
        schedules.append(
            {
                "axes": [
                    _axis_info(direction, first_pass, kernel.source_range),
                    _axis_info(other, second_pass, intermediate),
                ],
                "intermediate": _format_range(intermediate),
                "int32_accumulators_fit": fits,
                "first_accumulator": _format_range(first_bounds),
                "final_accumulator": _format_range(final_bounds),
            }
        )
    schedule = min(
        schedules,
        key=lambda row: (
            not row["int32_accumulators_fit"],
            row["intermediate"]["minimum_bits"],
        ),
    )
    first, second = (
        _dot_cost([w for _, w in axis["taps"]]) for axis in schedule["axes"]
    )
    return {
        **_details(kernel),
        "kind": "separable_kernel",
        **schedule,
        "symmetry": _symmetry(kernel.taps),
        "cost_model": {
            "basis": "canonical_dots_excluding_bias_rounding_sign_handling_and_storage",
            "direct_per_output": _dot_cost(kernel.taps.values()),
            "separated_first_per_intermediate": first,
            "separated_second_per_output": second,
            "separated_per_output_at_one_reused_intermediate": {
                key: first[key] + second[key] for key in first
            },
        },
        "obligations": [
            *_UNPROVEN,
            "preserve_bias_and_only_normalize_after_second_pass",
            "preserve_grid_and_clamp_at_the_source_resolution",
            "establish_intermediate_reuse_and_storage_cost",
        ],
    }


def _rounded_pair_witness(inner, outer, first, second):
    """Distinguish two local dot formulas using at most one changed sample."""
    if inner.range_basis == "unknown_int32_port_range":
        return None
    if inner.range_status != "fits_under_declared_ranges_and_int32_model" or (
        outer.range_status != "fits_under_declared_ranges_and_int32_model"
    ):
        return None
    if inner.source_level != inner.level or inner.level > outer.level:
        return None
    lo, hi = inner.source_range
    term_limit = isqrt(outer.divisor)
    if inner.divisor == 1:
        # Demonstrate the tempting move of a factor of the final divisor to
        # the first pass, with half-up bias on nonnegative first-pass dots.
        if inner.bias or term_limit < 2 or inner.numerator_range[0] < 0:
            return None
        split = next(
            (
                d
                for d in range(min(term_limit, 256), 1, -1)
                if outer.divisor % d == 0 and outer.bias % d == 0
            ),
            None,
        )
        if split is None:
            return None
        method = "insert_early_half_up_rounding"
    else:
        split = inner.divisor
        method = "defer_existing_first_rounding"
    first_sum = sum(first.values())
    second_sum = sum(second.values())
    baselines = sorted({lo, hi, *range(max(lo, 0), min(hi, 8) + 1)})
    for background in baselines:
        base_inner = first_sum * background + inner.bias
        for replacement in range(
            max(lo, background - 32), min(hi, background + 32) + 1
        ):
            if replacement == background:
                continue
            for first_offset, first_weight in sorted(first.items()):
                impulse = first_weight * (replacement - background)
                for second_offset, second_weight in sorted(second.items()):
                    other_weight = second_sum - second_weight
                    literal_numerator = (
                        other_weight * _divide(base_inner, inner.divisor)
                        + second_weight * _divide(base_inner + impulse, inner.divisor)
                        + outer.bias
                    )
                    if not _within((literal_numerator, literal_numerator), _I32):
                        continue
                    observed = _divide(literal_numerator, outer.divisor)
                    if method == "insert_early_half_up_rounding":
                        moved_numerator = (
                            other_weight * _divide(base_inner + split // 2, split)
                            + second_weight
                            * _divide(base_inner + impulse + split // 2, split)
                            + outer.bias // split
                        )
                        moved_divisor = outer.divisor // split
                        # The original output operator may be a logical shift,
                        # so the chosen point must stay in its nonnegative domain.
                        if moved_numerator < 0:
                            continue
                        moved_bias = [split // 2, outer.bias // split]
                    else:
                        moved_numerator = (
                            second_sum * base_inner
                            + second_weight * impulse
                            + outer.bias * split
                        )
                        moved_divisor = outer.divisor * split
                        moved_bias = [0, second_sum * inner.bias + outer.bias * split]
                    alternative = _divide(moved_numerator, moved_divisor)
                    if observed != alternative:
                        return {
                            "basis": "synthetic_local_dot_arithmetic_interior_patch",
                            "alternative": method,
                            "background": background,
                            "replacement": replacement,
                            "replacement_axis_offsets": [first_offset, second_offset],
                            "original_result": observed,
                            "alternative_result": alternative,
                            "alternative_divisors": [
                                split if inner.divisor == 1 else 1,
                                moved_divisor,
                            ],
                            "alternative_biases": moved_bias,
                        }
    return None


def _pair(inner, outer):
    inner_axis, outer_axis = _axis(inner.taps), _axis(outer.taps)
    if inner_axis is None or outer_axis is None or inner_axis[0] == outer_axis[0]:
        return None
    geometry = [inner.source_level, inner.level, outer.level]
    if (inner.source_level is not None and inner.source_level != inner.level) or (
        outer.level < inner.level
    ):
        return None
    first, second = inner_axis[1], outer_axis[1]
    result = {
        **_details(outer),
        "kind": "already_separated" if inner.divisor == 1 else "intermediate_rounding",
        "source": inner.source,
        "upstream": inner.node,
        "source_and_stage_levels": geometry,
        "same_shape_peers": [],
        "same_shape_peer_count": 0,
        "axes": [
            _axis_info(*inner_axis, inner.source_range),
            _axis_info(*outer_axis, outer.source_range),
        ],
        "intermediate_rounding": inner.rounding(),
        "intermediate_range": {
            "status": inner.range_status,
            "output": _format_range(inner.output_range),
            "declared": (
                _format_range(inner.declared_range)
                if inner.declared_range is not None
                else None
            ),
        },
        "obligations": [
            *_UNPROVEN,
            "preserve_rounding_at_each_stage",
            "check_consumer_schedule_before_sharing_or_fusing",
        ],
    }
    if geometry[0] != geometry[1] or geometry[1] != geometry[2]:
        result["obligations"].append("preserve_per_edge_cross_scale_mapping")
    if witness := _rounded_pair_witness(inner, outer, first, second):
        result["rounding_witness"] = witness
    return result


def _shape(item):
    levels = item["source_and_stage_levels"]
    return (
        tuple(levels),
        tuple((axis["axis"], tuple(map(tuple, axis["taps"]))) for axis in item["axes"]),
        tuple(item["intermediate_rounding"].values()),
        tuple(item["rounding"].values()),
    )


def _ordered_nodes(graph):
    rows = _obj(graph).get("nodes")
    if (
        type(_obj(graph).get("version")) is not int
        or graph["version"] != 1
        or not isinstance(rows, list)
        or not 1 <= len(rows) <= 128
    ):
        return {}, set()
    ordered = {}
    for node in rows:
        name = _obj(node).get("id")
        if not _name(name) or name in ordered:
            return {}, set()
        ordered[name] = node
    root = graph.get("output")
    if not _name(root) or root not in ordered:
        return {}, set()
    indices = {name: index for index, name in enumerate(ordered)}
    active = {root}
    for name in reversed(ordered):
        if name not in active:
            continue
        ports = ordered[name].get("inputs")
        if not isinstance(ports, list) or len(ports) > 128:
            return {}, set()
        for port in ports:
            source = _obj(port).get("source")
            if _name(source) and source in ordered:
                if indices[source] >= indices[name]:
                    return {}, set()
                active.add(source)
    return ordered, active


def source_math(graph, objective):
    """Return up to four source observations, prioritized by structural novelty.

    For a portable external input range, declare objective.graph.input_frames
    and objective.graph.input_ranges as names and name-to-[min, max] pairs.
    The MATF adapter's explicit ordered-port and proxy contracts identify its
    two 10-bit input planes. Unspecified sources have a conditional int32 range.
    """
    ordered, active = _ordered_nodes(graph)
    external = _input_contract(objective)
    earlier, kernels = {}, {}
    exclusions = Counter()
    pairs, factors, linear = [], [], []
    consumed_axes = set()
    for name, node in ordered.items():
        if name not in active:
            continue
        try:
            kernel = _kernel(node, earlier, external, kernels)
        except _OutsideSubset as error:
            exclusions[str(error)] += 1
        else:
            kernels[name] = kernel
            parent = kernels.get(kernel.source)
            if parent is not None and (pair := _pair(parent, kernel)) is not None:
                pairs.append(pair)
                consumed_axes.update((kernel.node, parent.node))
            elif (rank_one := _rank_one(kernel.taps)) is not None:
                factors.append(_factor_proposal(kernel, rank_one))
            elif len(kernel.taps) >= 2:
                linear.append(
                    {
                        **_details(kernel),
                        "kind": "linear_kernel",
                        "kernel": [
                            [y, x, w] for (y, x), w in sorted(kernel.taps.items())
                        ],
                        "symmetry": _symmetry(kernel.taps),
                        "obligations": list(_UNPROVEN),
                    }
                )
        earlier[name] = node

    groups = {}
    for item in pairs:
        groups.setdefault(_shape(item), []).append(item)
    representatives = []
    for twins in groups.values():
        # Group only same-shape paths on different source planes. Independent
        # same-source nodes may have other consumers and need individual review.
        primaries = {}
        for item in twins:
            if item["source"] in primaries:
                representatives.append(item)
            else:
                primaries[item["source"]] = item
        first, *peers = primaries.values()
        first["same_shape_peers"] = [
            {
                "node": item["node"],
                "upstream": item["upstream"],
                "source": item["source"],
            }
            for item in peers[:3]
        ]
        first["same_shape_peer_count"] = len(peers)
        representatives.append(first)

    rounded = [
        item for item in representatives if item["kind"] == "intermediate_rounding"
    ]
    separated = [
        item for item in representatives if item["kind"] == "already_separated"
    ]
    findings = (
        factors
        + rounded
        + separated
        + [item for item in linear if item["node"] not in consumed_axes]
    )
    return {
        "version": 1,
        "status": "observed" if findings else "unavailable",
        "items": findings[:4],
        "coverage": {
            "active_nodes": len(active),
            "analyzed_linear_nodes": len(kernels),
            "omitted_findings": max(0, len(findings) - 4),
            "excluded": dict(sorted(exclusions.items())),
        },
        "limitations": [
            *_LIMITATIONS,
            *([] if active else ["unsupported_or_invalid_graph"]),
        ],
    }
