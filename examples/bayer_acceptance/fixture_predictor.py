"""Read a synthetic score annotation and write a fixture-only JSON report."""

import argparse
import json
import re
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cmodel", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    scores = re.findall(
        r"/\*\s*FIXTURE_AREA_SCORE:\s*(-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?)\s*\*/",
        args.cmodel.read_text(),
    )
    if len(scores) != 1:
        parser.error("expected exactly one synthetic score annotation")
    identity = {
        "tool": "synthetic-score-fixture",
        "tool_version": "1",
        "scope": "synthetic Bayer demo",
        "unit": "score",
        "constraints_id": "synthetic-score-v1",
        "dependencies": {},
        "fixture": True,
    }
    # Inject the validated JSON number directly to preserve report precision.
    args.report.write_text(
        '{"_cmodel_opt_synthetic_area_fixture":true,"metrics":{"predicted_area":'
        + scores[0]
        + '},"identity":'
        + json.dumps(identity)
        + "}"
    )


if __name__ == "__main__":
    main()
