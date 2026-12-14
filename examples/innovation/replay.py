"""Offline replay of this repository's three AI edits. No inference or network."""

import json
from pathlib import Path
import sys

root = Path(__file__).resolve().parent
brief = json.load(sys.stdin)
if (
    brief["reference.h"] != (root.parents[1] / "ispopt/reference.h").read_text()
    or brief["shape"] != [5, 5]
    or brief["t"] != 12
):
    sys.exit("回放仅用于内置 5×5 原版、T=12")
index = brief["round"] - 1
if index >= 3:
    print(json.dumps({"understanding": "历史提案已经回放完毕。", "edits": []}))
else:
    if index:
        parent = ("c002", "c003")[index - 1]
        if not any(row["id"] == parent and "dev" in row for row in brief["history"]):
            sys.exit("前一轮没有完成开发集验证，停止回放")
    print((root / ("first.json", "second.json", "third.json")[index]).read_text())
