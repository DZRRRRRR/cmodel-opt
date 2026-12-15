"""Scripted point-kernel fixture for autonomous workflow plumbing and local QA.

The alternatives are hand-written. This fixture exercises recommendation delivery
and does not measure a model's ability to invent or optimize algorithms.
"""

import json
import sys

from fake_provider import (
    REASSOCIATE_GAIN,
    REMOVE_INPUT_CLAMP,
    propose as neutral_propose,
)


def propose(request):
    guidance = request.get("plan", {}).get("autonomy")
    if guidance is None:
        return neutral_propose(request)
    if request["context"]["task"] != "point-black-gain" or request["slots"] != 1:
        raise ValueError("the scripted fixture expects one slot on the point adapter")
    if guidance["version"] != 1 or len(guidance["slots"]) != 1:
        raise ValueError("unexpected autonomous slot schema")
    slot = guidance["slots"][0]
    mode, parent = slot["mode"], slot["parent_id"]
    if mode == "anchor" and parent == "original":
        body = REMOVE_INPUT_CLAMP
        hypothesis = (
            "Scripted fixture: legal inputs are already 10-bit, so remove the "
            "input clamp while keeping black subtraction and output saturation."
        )
    else:
        body = REASSOCIATE_GAIN
        hypothesis = (
            "Scripted fixture: split the integer part from the half-gain term. "
            "The result must remain exact at saturation, black level and odd "
            "samples; equal or higher compiler cost falsifies the cost saving."
        )
    return {
        "candidates": [
            {
                "parent": parent,
                "hypothesis": hypothesis,
                "edits": [
                    {"op": "patch_node", "id": "point", "changes": {"body": body}}
                ],
            }
        ]
    }


if __name__ == "__main__":
    json.dump(propose(json.load(sys.stdin)), sys.stdout)
