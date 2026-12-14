"""Translate the benchmark scalar C subset without LLVM."""

from pycparser import c_ast as ast

from ispopt.intcode import Lower, literal as parse_literal, parse

from .aig import AIG, Unsupported, WIDTH, constant, literal


class Translator:
    def __init__(self, size, precision):
        self.circuit = AIG(size, precision)
        self.size = size
        self.steps = 0

    def word(self, bit):
        return (bit,) + (0,) * (WIDTH - 1)

    def binary(self, op, left, right):
        a = self.circuit
        if op == "+":
            return a.add(left, right)
        if op == "-":
            return a.subtract(left, right)
        if op == "*":
            return a.multiply(left, right)
        if op in ("/", "%"):
            divisor = literal(right)
            if divisor is None:
                raise Unsupported("data-dependent divisor")
            return a.constant_division(left, divisor)[op == "%"]
        if op in ("<<", ">>"):
            shift = literal(right)
            if shift is None or not 0 <= shift < WIDTH:
                raise Unsupported("shift requires a constant from 0 through 31")
            if op == "<<":
                return (0,) * shift + left[: WIDTH - shift]
            return left[shift:] + (left[-1],) * shift
        if op in ("&", "|", "^"):
            gate = {"&": a.and_, "|": a.or_, "^": a.xor}[op]
            return tuple(gate(x, y) for x, y in zip(left, right))
        if op in ("==", "!="):
            return self.word(a.equal(left, right) ^ (op == "!="))
        if op in ("<", "<=", ">", ">="):
            if op in (">", "<="):
                left, right = right, left
            return self.word(a.less(left, right) ^ (op in ("<=", ">=")))
        if op in ("&&", "||"):
            gate = a.and_ if op == "&&" else a.or_
            return self.word(gate(a.truth(left), a.truth(right)))
        raise Unsupported(f"binary operator {op}")

    def expr(self, node, values):
        a = self.circuit
        if isinstance(node, ast.Constant):
            return constant(parse_literal(node))
        if isinstance(node, ast.ID):
            return values[node.name]
        if isinstance(node, ast.ArrayRef):
            index = literal(self.expr(node.subscript, values))
            if index is None or not 0 <= index < self.size:
                raise Unsupported(
                    "pixel index does not resolve to an in-range constant"
                )
            return a.pixel(index)
        if isinstance(node, ast.BinaryOp):
            left = self.expr(node.left, values)
            if node.op == "&&" and a.truth(left) == 0:
                return constant(0)
            if node.op == "||" and a.truth(left) == 1:
                return constant(1)
            return self.binary(node.op, left, self.expr(node.right, values))
        if isinstance(node, ast.UnaryOp):
            value = self.expr(node.expr, values)
            if node.op == "+":
                return value
            if node.op == "-":
                return a.subtract(constant(0), value)
            if node.op == "~":
                return a.inverse(value)
            if node.op == "!":
                return self.word(a.truth(value) ^ 1)
        if isinstance(node, ast.TernaryOp):
            condition = a.truth(self.expr(node.cond, values))
            if condition in (0, 1):
                return self.expr(node.iftrue if condition else node.iffalse, values)
            yes = self.expr(node.iftrue, values)
            no = self.expr(node.iffalse, values)
            return a.choose(condition, yes, no)
        raise Unsupported(f"expression {type(node).__name__}")

    def block(self, node, values):
        a = self.circuit
        outer = values
        values = values.copy()
        items = node.block_items if isinstance(node, ast.Compound) else [node]
        live = 1
        output = constant(0)
        for stmt in items or ():
            if live == 0:
                break
            still_live, result = self.statement(stmt, values)
            output = a.choose(a.and_(live, still_live ^ 1), result, output)
            live = a.and_(live, still_live)
        outer.update((name, values[name]) for name in outer)
        return live, output

    def statement(self, node, values):
        a = self.circuit
        self.steps += 1
        if self.steps > 50_000:
            raise Unsupported("unrolling exceeded 50,000 statements")
        if isinstance(node, ast.Compound):
            return self.block(node, values)
        if isinstance(node, ast.Decl):
            values[node.name] = self.expr(node.init, values)
        elif isinstance(node, ast.Assignment):
            name = node.lvalue.name
            rhs = self.expr(node.rvalue, values)
            values[name] = (
                rhs if node.op == "=" else self.binary(node.op[:-1], values[name], rhs)
            )
        elif isinstance(node, ast.Return):
            return 0, self.expr(node.expr, values)
        elif isinstance(node, ast.If):
            condition = a.truth(self.expr(node.cond, values))
            if condition in (0, 1):
                arm = node.iftrue if condition else node.iffalse
                if arm is not None:
                    return self.block(arm, values)
                return 1, constant(0)
            yes = values.copy()
            no = values.copy()
            yes_live, yes_result = self.block(node.iftrue, yes)
            no_live, no_result = (
                self.block(node.iffalse, no) if node.iffalse else (1, constant(0))
            )
            values.update(
                (name, a.choose(condition, yes[name], no[name])) for name in values
            )
            return a.select(condition, yes_live, no_live), a.choose(
                condition, yes_result, no_result
            )
        elif isinstance(node, ast.For):
            decl = node.init.decls[0]
            start = parse_literal(decl.init)
            stop = parse_literal(node.cond.right) + (node.cond.op == "<=")
            live = 1
            output = constant(0)
            for i in range(start, stop):
                values[decl.name] = constant(i)
                still_live, result = self.block(node.stmt, values)
                output = a.choose(a.and_(live, still_live ^ 1), result, output)
                live = a.and_(live, still_live)
                if live == 0:
                    break
            del values[decl.name]
            return live, output
        else:
            raise Unsupported(f"statement {type(node).__name__}")
        return 1, constant(0)


def make_circuit(source, height, width, precision):
    fn = parse(source)
    if fn.decl.name not in ("reference", "candidate"):
        raise Unsupported("entry point must be reference or candidate")
    Lower(height, width).lower(fn)
    translator = Translator(height * width, precision)
    live, output = translator.block(fn.body, {"t": constant(0)})
    if live != 0:
        raise Unsupported("cannot establish that every path returns")
    return fn.decl.name, translator.circuit, output
