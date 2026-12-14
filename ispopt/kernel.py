"""Compile only validated structure descriptions. The reference header is trusted."""

from dataclasses import dataclass
from math import isqrt
from pathlib import Path
import subprocess
import tempfile

import numpy as np


CHOICES = {
    "window": ["3x3", "3x5", "5x5"],
    "metric": ["centered_energy", "sad", "excess", "range", "count", "peak"],
    "edge": ["none", "one", "any", "vote", "mixed"],
    "guard": [False, True],
}


@dataclass(frozen=True)
class Structure:
    window: str
    metric: str
    edge: str = "none"
    guard: bool = False

    def __post_init__(self):
        for key, choices in CHOICES.items():
            val = getattr(self, key)
            if type(val) is not type(choices[0]) or val not in choices:
                raise ValueError(f"无效结构字段 {key}={val!r}")
        if self.metric == "centered_energy" and (
            self.window != "5x5" or self.edge != "none" or self.guard
        ):
            raise ValueError("centered_energy 仅用于完整 5x5 等价变换")

    @property
    def line_bits(self):
        if self.window == "5x5":
            return 40
        return 20 if self.edge == "none" else 31


EXACT = Structure("5x5", "centered_energy")


def generate(s, t):
    """Emit a self-contained score function. Negative score forces passthrough."""
    code = [
        """#pragma once
namespace isp_candidate {
inline int magnitude(int x) { return x < 0 ? -x : x; }
inline int mean3(const int *p) {
    int sum = 0;
    for (int y=1; y<=3; ++y)
        for (int x=1; x<=3; ++x) sum += p[5*y+x];
    return (sum+4)/9;
}"""
    ]
    if s.edge != "none":
        start, end = (2, 3) if s.edge == "one" else (0, 5)
        trigger = "hits >= 3" if s.edge in ("vote", "mixed") else "hits >= 1"
        peak = f"if (d > {5 * t}) return true;" if s.edge == "mixed" else ""
        code.append(f"""inline bool edge(const int *a, const int *b) {{
    int hits = 0;
    for (int x={start}; x<{end}; ++x) {{
        int d = magnitude(a[x]-b[x]);
        {peak}
        hits += d > {2 * t};
    }}
    return {trigger};
}}""")
    code.append("inline int score(const int *p, int m) {")
    if s.edge != "none":
        code.append("    if (edge(p,p+5) || edge(p+20,p+15)) return -1;")
    if s.guard:
        bound = (isqrt(1800 * t * t) + 4) // 9
        code.append(f"    if (magnitude(p[12]-m) > {bound}) return -1;")
    if s == EXACT:
        code.append("""    int sum = 0, squares = 0;
    for (int i=0; i<25; ++i) {
        int v = p[i] - 512;
        sum += v;
        squares += v*v;
    }
    return 25*squares - sum*sum;""")
    else:
        y0, x0 = (int(v == "3") for v in s.window.split("x"))
        update = {
            "sad": "acc += d;",
            "excess": f"if (d > {t}) acc += d - {t};",
            "count": f"acc += d > {t};",
            "peak": "if (d > acc) acc = d;",
            "range": "if (v < lo) lo = v; if (v > hi) hi = v;",
        }[s.metric]
        init = "lo = 1023, hi = 0" if s.metric == "range" else "acc = 0"
        diff = "" if s.metric == "range" else "int d = magnitude(v-m);"
        result = "hi-lo" if s.metric == "range" else "acc"
        code.append(f"""    int {init};
    for (int y={y0}; y<{5 - y0}; ++y)
        for (int x={x0}; x<{5 - x0}; ++x) {{
            int v = p[y*5+x];
            {diff}
            {update}
        }}
    return {result};""")
    code.append("""}
inline int apply(const int *p, int cutoff) {
    int m = mean3(p);
    int z = score(p,m);
    return z >= 0 && z <= cutoff ? m : p[12];
}
} // namespace isp_candidate
""")
    return (
        "\n".join(line.rstrip() for part in code for line in part.splitlines()) + "\n"
    )


def freeze(source, cutoff):
    return (
        source
        + f"""
inline int candidate(const int *p) {{
    return isp_candidate::apply(p, {cutoff});
}}
"""
    )


class Kernel:
    """Compile once per structure, evaluate a batch per call, never run model-supplied text."""

    def __init__(self, source, expr, *, pixels=25, checked=False):
        self.source, self.expr = source, expr
        self.pixels = pixels
        self.checked = checked

    def __enter__(self):
        self.temp = tempfile.TemporaryDirectory()
        self.binary = Path(self.temp.name) / "runner"
        header = Path(self.temp.name) / "kernel.h"
        header.write_text(self.source)
        main = f"""#include <cstdio>
#include <cstdlib>
#include "kernel.h"
int main(int argc, char **argv) {{
    static_assert(sizeof(int)==4, "32-bit int required");
    int p[{self.pixels}], arg = std::atoi(argv[1]);
    while (std::fread(p, sizeof(int), {self.pixels}, stdin) == {self.pixels}) {{
        int result = {self.expr};
        if (std::fwrite(&result,sizeof(int),1,stdout)!=1) return 1;
    }}
    return 0;
}}
"""
        try:
            flags = (
                [
                    "-Werror=return-type",
                    "-fsanitize=undefined",
                    "-fsanitize-undefined-trap-on-error",
                ]
                if self.checked
                else []
            )
            proc = subprocess.run(
                [
                    "c++",
                    "-std=c++17",
                    "-O2",
                    *flags,
                    "-x",
                    "c++",
                    "-",
                    "-o",
                    str(self.binary),
                ],
                input=main,
                cwd=self.temp.name,
                capture_output=True,
                text=True,
                timeout=45,
            )
            if proc.returncode:
                raise ValueError(f"C++ 编译失败 {proc.stderr[:1500]}")
        except BaseException:
            self.temp.cleanup()
            raise
        return self

    def __exit__(self, *args):
        self.temp.cleanup()

    def __call__(self, patches, arg=0):
        if patches.size != len(patches) * self.pixels:
            raise ValueError("C++ 输入窗口大小不符")
        raw = np.ascontiguousarray(patches, dtype=np.int32).tobytes()
        proc = subprocess.run(
            [str(self.binary), str(arg)], input=raw, capture_output=True, timeout=30
        )
        if proc.returncode or len(proc.stdout) != 4 * len(patches):
            raise ValueError(
                f"C++ 执行异常，退出码 {proc.returncode}。检查越界、整数溢出、除零或未返回值。{proc.stderr[:300]!r}"
            )
        return np.frombuffer(proc.stdout, dtype=np.int32).astype(np.int64)


RUN = "arg < 0 ? isp_candidate::score(p, isp_candidate::mean3(p)) : isp_candidate::apply(p, arg)"
