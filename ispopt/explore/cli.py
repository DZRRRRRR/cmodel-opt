"""Command line for model-guided exploration."""

import argparse
import json
from pathlib import Path
import sys

from .decode import MAX_RESPONSE
from .engine import Engine, read_json
from .report import markdown


def task_adapter(name):
    if name == "matf-arch":
        from .matf import Matf

        return Matf()
    raise ValueError(f"unknown exploration task {name!r}")


def publish(text, output, engine):
    if output is None:
        sys.stdout.write(text)
        return
    reserved = {"state.json", "audit.json", ".holdout.seed", ".writer.lock"}
    if (
        output.resolve().parent == engine.directory
        and output.resolve().name in reserved
    ):
        raise ValueError("output file would overwrite run data")
    with output.open("x") as handle:
        handle.write(text)


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    for name in (
        "init",
        "ask",
        "tell",
        "run",
        "status",
        "resume",
        "lock",
        "audit",
        "report",
        "graph",
    ):
        p = subs.add_parser(name)
        p.add_argument("run", type=Path)
        if name == "init":
            p.add_argument("--task", default="matf-arch", choices=("matf-arch",))
            p.add_argument("--rounds", type=int, default=3)
            p.add_argument("--batch", type=int, default=2)
            p.add_argument(
                "--select",
                default="exact-preferred",
                choices=("exact-preferred", "cheapest"),
            )
        if name in ("ask", "report", "graph"):
            p.add_argument("--output", type=Path)
        if name == "tell":
            p.add_argument("file", help="proposal JSON file, or - to read stdin")
        if name == "run":
            p.add_argument("--provider", required=True)
            p.add_argument("--max-rounds", type=int)
        if name == "lock":
            p.add_argument("--early", action="store_true")
        if name == "report":
            p.add_argument("--format", choices=("json", "markdown"), default="json")
        if name == "graph":
            p.add_argument("id")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        name = (
            args.task
            if args.command == "init"
            else read_json(args.run / "state.json")["task"]
        )
        engine = Engine(args.run, task_adapter(name))
        command = args.command
        if command == "init":
            result = engine.init(args.rounds, args.batch, args.select)
        elif command == "tell":
            if args.file == "-":
                data = sys.stdin.buffer.read(MAX_RESPONSE + 1)
            else:
                with Path(args.file).open("rb") as handle:
                    data = handle.read(MAX_RESPONSE + 1)
            result = engine.tell(data)
        elif command == "run":
            from .provider import get_provider

            result = engine.run(get_provider(args.provider), args.max_rounds)
        elif command == "lock":
            result = engine.lock(args.early)
        elif command == "graph":
            result = engine.graph(args.id)
        else:
            result = getattr(engine, command)()
        pretty = (
            markdown(result)
            if command == "report" and args.format == "markdown"
            else json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False)
            + "\n"
        )
        publish(pretty, getattr(args, "output", None), engine)
        return 2 if command == "run" and "provider_error" in result else 0
    except (OSError, TypeError, ValueError, KeyError) as error:
        print(str(error), file=sys.stderr)
        return 2
