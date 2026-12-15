import sys

from .cli import main, parse_args

if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
    print(
        "Autonomous commands: prepare RUN PROJECT, auto RUN. Use COMMAND --help for options.\n"
    )

if len(sys.argv) > 1 and sys.argv[1] in ("prepare", "auto"):
    from .autonomous import main as autonomous_main

    raise SystemExit(autonomous_main(sys.argv[1], sys.argv[2:]))

if len(sys.argv) > 1 and sys.argv[1] in (
    "ask",
    "tell",
    "run",
    "resume",
    "lock",
    "audit",
):
    parsed = parse_args(sys.argv[1:])
    if (parsed.run.resolve() / "autonomy.json").exists():
        print(
            "autonomous_run: use python3 -m ispopt.workflow auto RUN", file=sys.stderr
        )
        raise SystemExit(2)

raise SystemExit(main())
