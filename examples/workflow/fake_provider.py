"""Two prewritten point-kernel edits for workflow smoke tests."""

import json
import sys


REMOVE_INPUT_CLAMP = """
int signal = p[0] - t;
if (signal < 0) signal = 0;
int result = (3 * signal + 1) / 2;
return result > 1023 ? 1023 : result;
""".strip()

REASSOCIATE_GAIN = """
int signal = p[0] - t;
if (signal < 0) signal = 0;
int result = signal + ((signal + 1) >> 1);
return result > 1023 ? 1023 : result;
""".strip()


def propose(request):
    context = request["context"]
    if context["task"] != "point-black-gain" or request["slots"] != 1:
        raise ValueError("this fixture is only for the single-slot point adapter")
    if context["round"] == 1:
        parent, body = "original", REMOVE_INPUT_CLAMP
        hypothesis = "All valid inputs are already 10-bit. Test removal of the input clamp while retaining the black clamp and saturation."
    else:
        parents = {row["id"]: row for row in context["parents"]}
        passing = [
            row
            for row in context["history"]
            if row["id"] in parents and row.get("evaluation", {}).get("passes")
        ]
        best = min(
            passing,
            key=lambda row: (row["evaluation"]["cost"], row["id"]),
            default=None,
        )
        parent, body = (best["id"] if best else "original"), REASSOCIATE_GAIN
        hypothesis = "For nonnegative signal, splitting off the integer part of gain preserves rounding. The compiler may already produce equivalent cost."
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
