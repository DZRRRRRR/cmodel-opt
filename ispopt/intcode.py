"""Lower a bounded integer C function into C++. Only the reconstructed AST is built."""

from collections import Counter
import re

from pycparser import c_ast as ast, c_parser

BINARY = frozenset("+ - * / % << >> & | ^ < > <= >= == != && ||".split())
ASSIGN = frozenset("= += -= *= /= %= <<= >>= &= |= ^=".split())


def parse(text):
    # No strings, preprocessor, escapes, character literals or user-supplied headers.
    if not isinstance(text, str) or not text.strip() or len(text) > 10000:
        raise ValueError("需要 1 至 10000 字符的函数体")
    text = re.sub(r"/\*.*?\*/|//[^\n]*", " ", text, flags=re.S)
    if re.search(r'[^\x09\x0a\x0d -~]|[#\\\'"\x60]', text):
        raise ValueError("只接受整数 C 语句，不允许预处理、字符串或转义")
    try:
        unit = c_parser.CParser().parse(text)
    except (c_parser.ParseError, RecursionError) as exc:
        raise ValueError(f"解析失败 {str(exc)[:240]}") from exc
    if len(unit.ext) != 1 or not isinstance(unit.ext[0], ast.FuncDef):
        raise ValueError("只允许一个函数的函数体")
    return unit.ext[0]


def bounds(n, ranges):
    """Conservative input interval; unknown data-dependent indexes use all rows."""
    if isinstance(n, ast.Constant):
        x = int(n.value)
        return x, x
    if isinstance(n, ast.ID):
        return ranges.get(n.name)
    if isinstance(n, ast.UnaryOp) and n.op in ("+", "-"):
        interval = bounds(n.expr, ranges)
        if interval is not None:
            return interval if n.op == "+" else (-interval[1], -interval[0])
    if isinstance(n, ast.BinaryOp) and n.op in ("+", "-", "*"):
        left, right = bounds(n.left, ranges), bounds(n.right, ranges)
        if left and right:
            vals = [
                {"+": x + y, "-": x - y, "*": x * y}[n.op] for x in left for y in right
            ]
            if min(vals) >= -2147483648 and max(vals) <= 2147483647:
                return min(vals), max(vals)
    return None


def literal(n):
    if (
        not isinstance(n, ast.Constant)
        or n.type != "int"
        or not re.fullmatch(r"0|[1-9][0-9]{0,9}", n.value)
        or int(n.value) > 2147483647
    ):
        raise ValueError("仅接受有符号 32 位范围内的十进制整数常量")
    return int(n.value)


class Lower:
    """Pure scalar C. Rename locals and reject all nodes outside this grammar."""

    def __init__(self, height, width):
        self.size = height * width
        self.width = width
        self.scope = {"t": "t"}
        self.ranges = {}
        self.ops = Counter()
        self.reads = []
        self.work = 1
        self.nodes = 0
        self.returns = 0

    def tick(self):
        self.nodes += 1
        self.ops["steps"] += self.work
        if self.nodes > 1600 or self.ops["steps"] > 50000:
            raise ValueError("函数或嵌套循环超过预算")

    def expr(self, n):
        self.tick()
        if isinstance(n, ast.Constant):
            return str(literal(n))
        if isinstance(n, ast.ID):
            if n.name not in self.scope:
                raise ValueError(f"未定义的整数变量 {n.name}")
            return self.scope[n.name]
        if (
            isinstance(n, ast.ArrayRef)
            and isinstance(n.name, ast.ID)
            and n.name.name == "p"
        ):
            idx = self.expr(n.subscript)
            region = bounds(n.subscript, self.ranges)
            if region is None:
                region = (0, self.size - 1)
                self.ops["dynamic_reads"] += self.work
                access = f"isp_pixel(p, {idx})"
            elif region[0] < 0 or region[1] >= self.size:
                raise ValueError(f"像素下标范围 {region} 超出 0..{self.size - 1}")
            else:
                access = f"p[{idx}]"
            self.reads.append(region)
            self.ops["pixel_reads"] += self.work
            return access
        if isinstance(n, ast.BinaryOp) and n.op in BINARY:
            self.ops[n.op] += self.work
            return f"({self.expr(n.left)} {n.op} {self.expr(n.right)})"
        if isinstance(n, ast.UnaryOp) and n.op in ("!", "~", "-", "+"):
            return f"({n.op}{self.expr(n.expr)})"
        if isinstance(n, ast.TernaryOp):
            self.ops["select"] += self.work
            return f"({self.expr(n.cond)} ? {self.expr(n.iftrue)} : {self.expr(n.iffalse)})"
        raise ValueError(f"不允许的表达式 {type(n).__name__}，仅可读取 p[i] 和局部整数")

    def declaration(self, n):
        if (
            not isinstance(n.type, ast.TypeDecl)
            or not isinstance(n.type.type, ast.IdentifierType)
            or n.type.type.names != ["int"]
            or n.storage
            or n.quals not in ([], ["const"])
            or n.init is None
        ):
            raise ValueError("只支持带初值的 int 或 const int 局部变量")
        if (
            not re.fullmatch("[A-Za-z_][A-Za-z_0-9]*", n.name)
            or n.name in self.scope
            or n.name == "p"
        ):
            raise ValueError(f"变量重名或保留名 {n.name}")
        value = self.expr(n.init)
        name = "v_" + n.name
        self.scope[n.name] = name
        return ("const " if n.quals else "") + f"int {name} = {value};"

    def block(self, n, level):
        before = self.scope.copy()
        items = n.block_items or [] if isinstance(n, ast.Compound) else [n]
        lines = ["{"]
        for stmt in items:
            lines.append("    " * (level + 1) + self.statement(stmt, level + 1))
        self.scope = before
        lines.append("    " * level + "}")
        return "\n".join(lines)

    def statement(self, n, level):
        self.tick()
        if isinstance(n, ast.Compound):
            return self.block(n, level)
        if isinstance(n, ast.Decl):
            return self.declaration(n)
        if (
            isinstance(n, ast.Assignment)
            and isinstance(n.lvalue, ast.ID)
            and n.op in ASSIGN
        ):
            name = n.lvalue.name
            if name not in self.scope or name == "t" or name in self.ranges:
                raise ValueError(
                    "只能修改已声明的局部标量，循环计数器只可在 for 头更新"
                )
            self.ops[n.op] += self.work
            return f"{self.scope[name]} {n.op} {self.expr(n.rvalue)};"
        if isinstance(n, ast.Return):
            self.returns += 1
            return "return " + self.expr(n.expr) + ";"
        if isinstance(n, ast.If):
            self.ops["if"] += self.work
            out = f"if ({self.expr(n.cond)}) " + self.block(n.iftrue, level)
            if n.iffalse:
                out += " else " + self.block(n.iffalse, level)
            return out
        if isinstance(n, ast.For):
            if not isinstance(n.init, ast.DeclList) or len(n.init.decls) != 1:
                raise ValueError("使用 for (int i=0; i<N; ++i) 且 N 为常量")
            decl = n.init.decls[0]
            start = literal(decl.init)
            init = self.declaration(decl)
            name = decl.name
            if not (
                isinstance(n.cond, ast.BinaryOp)
                and n.cond.op in ("<", "<=")
                and isinstance(n.cond.left, ast.ID)
                and n.cond.left.name == name
                and isinstance(n.next, ast.UnaryOp)
                and n.next.op in ("++", "p++")
                and isinstance(n.next.expr, ast.ID)
                and n.next.expr.name == name
            ):
                raise ValueError("仅支持常数上界、步长为 +1 的 for 循环")
            stop = literal(n.cond.right) + (n.cond.op == "<=")
            if not 0 < stop - start <= 1024 or stop > 2147483647:
                raise ValueError("循环次数超出 1..1024")
            self.ranges[name] = (start, stop - 1)
            self.work *= stop - start
            body = self.block(n.stmt, level)
            self.work //= stop - start
            del self.ranges[name]
            var = self.scope.pop(name)
            return f"for ({init} {var} < {stop}; ++{var}) " + body
        raise ValueError(f"不允许的语句 {type(n).__name__}")

    def lower(self, func):
        body = self.block(func.body, 0)
        if not self.returns:
            raise ValueError("候选必须返回整数")
        rows = None
        if self.reads:
            rows = [
                min(x[0] for x in self.reads) // self.width,
                max(x[1] for x in self.reads) // self.width,
            ]
        analysis = {
            "rows": rows,
            "ops": dict(self.ops),
            "row_span": rows[1] - rows[0] if rows else 0,
        }
        header = "#pragma once\n"
        if self.ops["dynamic_reads"]:
            header += f"""inline int isp_pixel(const int *p, int i) {{
    if (i < 0 || i >= {self.size}) __builtin_trap();
    return p[i];
}}
"""
        header += f"inline int candidate(const int *p, int t) {body}\n"
        return header, analysis


def compile_body(body, height, width):
    fn = parse("int candidate(const int *p, int t) {\n" + body + "\n}")
    return Lower(height, width).lower(fn)


def inspect_reference(source, height, width):
    # Complex trusted C++ still runs through its actual entry point. Do not invent a cost.
    try:
        fn = parse(source)
        if fn.decl.name != "reference":
            return None
        return Lower(height, width).lower(fn)[1]
    except (ValueError, RecursionError):
        return None
