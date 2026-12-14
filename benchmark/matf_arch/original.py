"""Express the frozen old MATF algorithm in the public graph language."""

import itertools
import json
from pathlib import Path

from benchmark.matf.pipeline import BODY, LEVEL_NOISE

PATH = Path(__file__).with_name("original.json")


def source(name, dy=0, dx=0):
    return {"source": name, **({"dy": dy} if dy else {}), **({"dx": dx} if dx else {})}


def phase(axis):
    return {"coord": f"phase_{axis}", "mod": 2}


def baseline():
    nodes = []

    def add(
        name,
        ports,
        body,
        *,
        level=0,
        bits=10,
        signed=False,
        kind="map",
        t=0,
        storage="frame",
    ):
        node = {
            "id": name,
            "level": level,
            "bits": bits,
            "inputs": ports,
            "body": body.strip() + "\n",
        }
        if storage != "frame":
            node["storage"] = storage
        if signed:
            node["signed"] = True
        if kind != "map":
            node["kind"] = kind
        if t:
            node["t"] = t
        nodes.append(node)
        return name

    def window(name, radius):
        return [
            source(name, y, x)
            for y, x in itertools.product(range(-radius, radius + 1), repeat=2)
        ]

    weights = (1, 4, 6, 4, 1)
    filter_terms = " + ".join(f"{weight}*p[{i}]" for i, weight in enumerate(weights))
    c, r = ["current"], ["reference"]
    for level in (1, 2):
        for prefix, frames in (("c", c), ("r", r)):
            horizontal = add(
                f"{prefix}{level}_horizontal",
                [source(frames[-1], 0, x) for x in range(-2, 3)],
                f"return {filter_terms};",
                level=level - 1,
                bits=14,
                storage="line",
            )
            frames.append(
                add(
                    f"{prefix}{level}",
                    [source(horizontal, y, 0) for y in range(-2, 3)],
                    f"return ({filter_terms}+128)/256;",
                    level=level,
                )
            )
    ports = [source(c[2]), source(r[2])]
    absolute = add(
        "absolute",
        ports,
        "int d=p[0]-p[1]; return d<0 ? -d : d;",
        level=2,
        kind="sum",
        bits=32,
        signed=True,
    )
    net = add(
        "net", ports, "return p[0]-p[1];", level=2, kind="sum", bits=32, signed=True
    )
    coverage = add(
        "coverage",
        ports,
        "int d=p[0]-p[1]; return d>=64 || d<=-64;",
        level=2,
        kind="sum",
        bits=32,
        signed=True,
    )
    cut = add(
        "cut",
        [source(name) for name in (absolute, net, coverage)]
        + [{"coord": "pixels", "level": 2}],
        """
int bias=p[1]<0 ? -p[1] : p[1];
return p[0]>=80*p[3] && (20*p[2]>=13*p[3] || bias>=65*p[3]);
""",
        bits=1,
        kind="scalar",
    )
    f = []
    for level, t in enumerate(LEVEL_NOISE):
        f.append(
            add(
                f"spatial_motion_{level}",
                window(c[level], 1) + window(r[level], 1) + [source(cut)],
                BODY.read_text(),
                level=level,
                bits=28,
                t=t,
            )
        )
    parent = add(
        "history_2",
        [source(f[2])],
        """
int a=p[0]&1023;
int b=(p[0]>>10)&1023;
int w=p[0]>>20;
int d=w*(b-a);
return d<0 ? -((-d+128)/256) : (d+128)/256;
""",
        bits=12,
        signed=True,
        level=2,
    )
    neighbors = ((0, 0), (1, 0), (0, 1), (1, 1))
    for level in (1, 0):
        ports = [source(f[level])]
        ports += [source(f[level + 1], y, x) for y, x in neighbors]
        ports += [source(parent, y, x) for y, x in neighbors]
        ports += [phase("y"), phase("x")]
        parent = add(
            f"history_{level}",
            ports,
            """
int w=p[0]>>20;
int a=p[0]&1023;
int b=(p[0]>>10)&1023;
int py=p[9];
int px=p[10];
int k0=(2-py)*(2-px);
int k1=py*(2-px);
int k2=(2-py)*px;
int k3=py*px;
int pa=(k0*(p[1]&1023)+k1*(p[2]&1023)+k2*(p[3]&1023)+k3*(p[4]&1023)+2)/4;
int pb=(k0*((p[1]>>10)&1023)+k1*((p[2]>>10)&1023)+k2*((p[3]>>10)&1023)+k3*((p[4]>>10)&1023)+2)/4;
int ph=k0*p[5]+k1*p[6]+k2*p[7]+k3*p[8];
ph=ph<0 ? -((-ph+2)/4) : (ph+2)/4;
int gate=4*w<256 ? 4*w : 256;
int coarse=gate*ph;
int detail=w*(b-a-(pb-pa));
coarse=coarse<0 ? -((-coarse+128)/256) : (coarse+128)/256;
detail=detail<0 ? -((-detail+128)/256) : (detail+128)/256;
return coarse+detail;
""",
            level=level,
            bits=12,
            signed=True,
        )
    out = add(
        "out",
        [source(f[0]), source(parent)],
        """
int sample=(p[0]&1023)+p[1];
return sample<0 ? 0 : (sample>1023 ? 1023 : sample);
""",
    )
    return {"version": 1, "output": out, "nodes": nodes}


def load():
    return json.loads(PATH.read_text())


if __name__ == "__main__":
    PATH.write_text(json.dumps(baseline(), indent=2) + "\n")
