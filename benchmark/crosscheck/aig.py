"""Structural hashing and fixed-width two's-complement circuit operations."""

WIDTH = 32


class Unsupported(ValueError):
    pass


def constant(value):
    return tuple((value >> bit) & 1 for bit in range(WIDTH))


def literal(bits):
    if any(bit > 1 for bit in bits):
        return None
    value = sum(bit << i for i, bit in enumerate(bits))
    return value - (1 << WIDTH) if bits[-1] else value


class AIG:
    """Literals use the low bit for negation. Node zero is false."""

    def __init__(self, pixels, precision):
        self.input_count = pixels * precision
        self.nodes = []
        self.unique = {}
        self.precision = precision

    def pixel(self, index):
        start = index * self.precision + 1
        return tuple(node * 2 for node in range(start, start + self.precision)) + (
            (0,) * (WIDTH - self.precision)
        )

    def and_(self, a, b):
        if a == 0 or b == 0 or a == b ^ 1:
            return 0
        if a == 1 or a == b:
            return b
        if b == 1:
            return a
        key = (min(a, b), max(a, b))
        if key not in self.unique:
            if len(self.nodes) >= 1_000_000:
                raise Unsupported("AIG construction exceeded one million nodes")
            self.nodes.append(key)
            self.unique[key] = 2 * (self.input_count + len(self.nodes))
        return self.unique[key]

    def or_(self, a, b):
        return self.and_(a ^ 1, b ^ 1) ^ 1

    def xor(self, a, b):
        if a & 1:
            return self.xor(a ^ 1, b) ^ 1
        if b & 1:
            return self.xor(a, b ^ 1) ^ 1
        return self.or_(self.and_(a, b ^ 1), self.and_(a ^ 1, b))

    def select(self, condition, yes, no):
        if yes == no:
            return yes
        if yes == no ^ 1:
            return self.xor(condition, no)
        return self.or_(self.and_(condition, yes), self.and_(condition ^ 1, no))

    def choose(self, condition, yes, no):
        return tuple(self.select(condition, a, b) for a, b in zip(yes, no))

    def truth(self, bits):
        result = 0
        for bit in bits:
            result = self.or_(result, bit)
        return result

    def inverse(self, bits):
        return tuple(bit ^ 1 for bit in bits)

    def add(self, a, b, carry=0):
        result = []
        for left, right in zip(a, b):
            parity = self.xor(left, right)
            result.append(self.xor(parity, carry))
            carry = self.or_(self.and_(left, right), self.and_(parity, carry))
        return tuple(result)

    def subtract(self, a, b):
        return self.add(a, self.inverse(b), carry=1)

    def multiply(self, a, b):
        if literal(a) is not None:
            a, b = b, a
        multiplier = literal(b)
        if multiplier == -(1 << (WIDTH - 1)):
            return (0,) * (WIDTH - 1) + (a[0],)
        if multiplier is not None and multiplier < 0:
            product = self.multiply(a, constant(-multiplier))
            return self.subtract(constant(0), product)
        result = constant(0)
        for i, bit in enumerate(b):
            if bit:
                partial = (0,) * i + tuple(self.and_(bit, x) for x in a[: WIDTH - i])
                result = self.add(result, partial)
        return result

    def less(self, a, b, *, signed=True):
        less = 0
        for i, (left, right) in enumerate(zip(a, b)):
            if signed and i == len(a) - 1:
                left ^= 1
                right ^= 1
            less = self.select(self.xor(left, right), right, less)
        return less

    def constant_division(self, numerator, divisor):
        if divisor == 0:
            raise Unsupported("division by zero")
        if divisor == -(1 << (WIDTH - 1)):
            equal = self.equal(numerator, constant(divisor))
            return (equal,) + (0,) * (WIDTH - 1), self.choose(
                equal, constant(0), numerator
            )
        negative = numerator[-1]
        magnitude = self.choose(
            negative, self.subtract(constant(0), numerator), numerator
        )
        positive_divisor = abs(divisor)
        if positive_divisor & (positive_divisor - 1) == 0:
            shift = positive_divisor.bit_length() - 1
            quotient = magnitude[shift:] + (0,) * shift
            remainder = magnitude[:shift] + (0,) * (WIDTH - shift)
        else:
            divisor_bits = constant(positive_divisor)
            remainder = constant(0)
            quotient_bits = []
            for bit in reversed(magnitude):
                remainder = (bit,) + remainder[:-1]
                fits = self.less(remainder, divisor_bits, signed=False) ^ 1
                quotient_bits.append(fits)
                remainder = self.choose(
                    fits, self.subtract(remainder, divisor_bits), remainder
                )
            quotient = tuple(reversed(quotient_bits))
        signed_quotient = self.choose(
            negative ^ (divisor < 0), self.subtract(constant(0), quotient), quotient
        )
        signed_remainder = self.choose(
            negative, self.subtract(constant(0), remainder), remainder
        )
        return signed_quotient, signed_remainder

    def equal(self, a, b):
        return self.truth(self.xor(x, y) for x, y in zip(a, b)) ^ 1

    def reachable(self, outputs):
        seen = set()
        todo = [bit // 2 for bit in outputs]
        while todo:
            node = todo.pop()
            if not node or node in seen:
                continue
            seen.add(node)
            if node > self.input_count:
                todo.extend(x // 2 for x in self.nodes[node - self.input_count - 1])
        return sorted(seen)

    def measurements(self, outputs, row_width):
        seen = self.reachable(outputs)
        depth = {0: 0}
        pixels = set()
        count = 0
        for node in seen:
            if node <= self.input_count:
                pixels.add((node - 1) // self.precision)
                depth[node] = 0
            else:
                a, b = self.nodes[node - self.input_count - 1]
                depth[node] = max(depth[a // 2], depth[b // 2]) + 1
                count += 1
        rows = sorted({pixel // row_width for pixel in pixels})
        return {
            "and_nodes": count,
            "and_depth": max(depth[bit // 2] for bit in outputs),
            "connected_pixels": sorted(pixels),
            "connected_rows": rows,
            "row_span": rows[-1] - rows[0] if rows else 0,
        }

    def simulate(self, outputs, vectors):
        lanes = len(vectors)
        ones = (1 << lanes) - 1
        values = {0: 0}

        def read(bit):
            return values[bit // 2] ^ (ones if bit & 1 else 0)

        for node in self.reachable(outputs):
            if node <= self.input_count:
                pixel, bit = divmod(node - 1, self.precision)
                values[node] = sum(
                    ((p[pixel] >> bit) & 1) << i for i, p in enumerate(vectors)
                )
            else:
                a, b = self.nodes[node - self.input_count - 1]
                values[node] = read(a) & read(b)
        columns = [read(bit) for bit in outputs]
        results = []
        for lane in range(lanes):
            value = sum(
                ((column >> lane) & 1) << bit for bit, column in enumerate(columns)
            )
            results.append(value - (1 << WIDTH) if value >> (WIDTH - 1) else value)
        return results
