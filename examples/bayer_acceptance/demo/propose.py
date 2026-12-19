"""Propose one prewritten, allowlisted CModel fixture."""

import json
import sys


def propose(request, scenario):
    portfolio = (
        {"variant": "portfolio-strict", "profile": "strict"},
        {"variant": "portfolio-near", "profile": "near"},
        {"variant": "portfolio-cheap", "profile": "stretch"},
        {"variant": "portfolio-dominated", "profile": "stretch"},
        {"variant": "portfolio-cfa", "profile": "stretch"},
    )
    graphs = {
        "pass": ({"variant": "pass"},),
        "cfa-fail": ({"variant": "cfa-fail"},),
        "area-shortfall": ({"variant": "area-shortfall"},),
        "portfolio": portfolio,
        "portfolio-authorized": portfolio,
    }.get(scenario, ())
    if not graphs or (
        request["context"]["task"] != "bayer-cmodel-smoke"
        or request["slots"] != len(graphs)
    ):
        raise ValueError("request does not match the preregistered Bayer fixture")
    return {
        "candidates": [
            {
                "parent": "original",
                "hypothesis": "Exercise one preregistered Bayer acceptance outcome.",
                "graph": graph,
            }
            for graph in graphs
        ]
    }


if __name__ == "__main__":
    json.dump(propose(json.load(sys.stdin), sys.argv[1]), sys.stdout)
