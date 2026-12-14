"""Optimize a frozen ISP project and export the experiment process."""

import argparse
import json
from pathlib import Path
import sys

from ispopt.explore.decode import MAX_RESPONSE
from ispopt.explore.provider import get_provider

from .experiment import Experiment


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in (
        "init",
        "status",
        "ask",
        "tell",
        "run",
        "resume",
        "lock",
        "audit",
        "report",
        "export",
    ):
        sub = commands.add_parser(name)
        sub.add_argument("run", type=Path)
        if name in ("ask", "tell", "run", "resume"):
            sub.add_argument("--group")
        if name == "init":
            sub.add_argument("project", type=Path)
            sub.add_argument("--trust-local-adapter", action="store_true")
        if name == "tell":
            sub.add_argument("file")
        if name == "run":
            sub.add_argument("--provider", required=True)
            sub.add_argument("--max-rounds", type=int)
        if name == "report":
            sub.add_argument("--format", choices=("json", "markdown"), default="json")
        if name == "export":
            sub.add_argument("output", type=Path)
    return parser.parse_args(argv)


def read_proposal(path):
    if path == "-":
        return sys.stdin.buffer.read(MAX_RESPONSE + 1)
    with Path(path).open("rb") as handle:
        return handle.read(MAX_RESPONSE + 1)


def main(argv=None):
    args = parse_args(argv)
    experiment = Experiment(args.run)
    command = args.command
    try:
        if command == "init":
            result = experiment.init(
                args.project, trust_plugin=args.trust_local_adapter
            )
        elif command == "run":
            result = experiment.search(
                "run", args.group, get_provider(args.provider), args.max_rounds
            )
        elif command == "tell":
            result = experiment.search("tell", args.group, read_proposal(args.file))
        elif command in ("ask", "resume"):
            result = experiment.search(command, args.group)
        elif command == "export":
            from .review import export

            output = args.output.resolve()
            if output.is_relative_to(experiment.directory):
                raise ValueError("export outside the private experiment directory")
            export(experiment.report(), output)
            print(output)
            return 0
        else:
            result = getattr(experiment, command)()
        if command == "report" and args.format == "markdown":
            from .review import markdown

            sys.stdout.write(markdown(result))
        else:
            print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        return 2 if command == "run" and "provider_error" in result else 0
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        ImportError,
        RecursionError,
    ) as error:
        print(str(error), file=sys.stderr)
        return 2
