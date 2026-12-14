"""Bridge to the independent optimized-Clang resource proxy using stdin/stdout."""

import argparse
from pathlib import Path
import subprocess
import sys


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resource-tool", required=True, type=Path)
    tool = parser.parse_args().resource_tool
    if not tool.is_absolute() or not tool.is_file():
        parser.error("--resource-tool must name an existing absolute path")
    result = subprocess.run(
        [sys.executable, str(tool), "1"], input=sys.stdin.buffer.read(), timeout=20
    )
    raise SystemExit(result.returncode)
