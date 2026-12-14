"""Build the ISP Studio offline viewer."""

import argparse
import json
import os
import tempfile
from pathlib import Path

from .data import available_archives, dataset

_TEMPLATES = Path(__file__).with_name("web")
_TOKENS = {
    "/*__STUDIO_CSS__*/": "styles.css",
    "/*__STUDIO_JS__*/": "app.js",
}
_JSON_ESCAPES = str.maketrans(
    {
        "<": r"\u003c",
        ">": r"\u003e",
        "&": r"\u0026",
        "\u2028": r"\u2028",
        "\u2029": r"\u2029",
    }
)


def json_payload(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def html_document(data, templates=_TEMPLATES):
    shell = (templates / "index.html").read_text(encoding="utf-8")
    replacements = {"__STUDIO_DATA__": json_payload(data).translate(_JSON_ESCAPES)}
    manifest = templates / "assets.json"
    assets = (
        json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else None
    )
    if assets is not None and (
        not isinstance(assets, dict) or set(assets) != {"scripts", "styles"}
    ):
        raise ValueError("invalid Studio asset manifest")
    for marker, default in _TOKENS.items():
        suffix = Path(default).suffix
        entries = (
            assets["scripts" if suffix == ".js" else "styles"] if assets else [default]
        )
        if not isinstance(entries, list) or not entries:
            raise ValueError("invalid Studio asset manifest")
        included = set()
        parts = []
        for filename in entries:
            if (
                not isinstance(filename, str)
                or Path(filename).name != filename
                or Path(filename).suffix != suffix
                or filename in included
            ):
                raise ValueError("invalid Studio asset filename")
            included.add(filename)
            text = (templates / filename).read_text(encoding="utf-8")
            closing = "</script" if suffix == ".js" else "</style"
            if closing in text.lower():
                raise ValueError(f"{filename} contains a raw HTML closing tag")
            parts.append(text)
        replacements[marker] = ("\n;\n" if suffix == ".js" else "\n").join(parts)
    for marker in replacements:
        if shell.count(marker) != 1:
            raise ValueError(f"expected one template marker {marker}")
    # The input dataset never participates in a subsequent marker expansion.
    parts = []
    position = 0
    for marker in sorted(replacements, key=shell.index):
        start = shell.index(marker)
        parts.extend((shell[position:start], replacements[marker]))
        position = start + len(marker)
    parts.append(shell[position:])
    return "".join(parts)


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as stream:
            pending = Path(stream.name)
            stream.write(content)
        os.replace(pending, path)
    finally:
        if pending is not None and pending.exists():
            pending.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive",
        action="append",
        choices=("A", "B", "C"),
        help="include an independently audited MATF stage",
    )
    parser.add_argument(
        "--run",
        action="append",
        type=Path,
        default=[],
        help="include a local ispopt.workflow experiment directory",
    )
    parser.add_argument(
        "--include-audit-previews",
        action="store_true",
        help="embed selected synthetic archive previews for local review",
    )
    parser.add_argument(
        "--preview-frame",
        metavar="STAGE/GROUP/SCENE",
        help="embed one complete synthetic held-out frame for local review",
    )
    parser.add_argument("--html", type=Path, help="standalone HTML output")
    parser.add_argument("--json", type=Path, help="importable JSON output")
    params = parser.parse_args(argv)
    if params.html is None and params.json is None:
        parser.error("specify --html and/or --json")
    if params.html and params.json and params.html.resolve() == params.json.resolve():
        parser.error("--html and --json must be different files")
    try:
        full_frame = None
        if params.preview_frame:
            full_frame = tuple(params.preview_frame.split("/"))
            if len(full_frame) != 3 or full_frame[0] not in ("A", "B", "C"):
                parser.error("--preview-frame requires STAGE/GROUP/SCENE")
        stages = params.archive or (
            [full_frame[0]]
            if full_frame
            else []
            if params.run
            else available_archives()
        )
        data = dataset(
            stages,
            params.run,
            previews=params.include_audit_previews,
            full_frame=full_frame,
        )
        html = html_document(data) if params.html else None
        payload = json_payload(data) if params.json else None
        if params.html:
            _write(params.html, html)
        if params.json:
            _write(params.json, payload + "\n")
    except (OSError, ValueError) as exc:
        parser.exit(2, f"studio: {exc}\n")


if __name__ == "__main__":
    main()
