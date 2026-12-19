"""Command routing for the ISP workflow."""

import sys


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    command = argv[0] if argv else None
    if command in ("-V", "--version"):
        print("ispopt.workflow 4.0.0")
        return 0
    if command in ("-h", "--help"):
        print(
            "Operational commands:\n"
            "  scaffold DIRECTORY   Create an editable point-kernel smoke project.\n"
            "  doctor PROJECT       Check assets and provider configuration offline.\n"
            "  prepare RUN PROJECT  Freeze a project and produce the task card.\n"
            "  auto RUN             Execute or resume the frozen autonomous workflow.\n"
            "  inspect RUN          Observe saved progress and blockers without waiting.\n"
            "  verify               Validate the proof for a completed delivery.\n"
            "  research             Analyze source structure and optional development signals offline.\n"
            "  study RUN            Inspect lead decisions, research and local counterexamples.\n"
            "  replay               Review or replay recorded workflow learning.\n"
            "  evolve               Propose, qualify and activate a research policy offline.\n"
            "  promote MATRIX       Check strategy promotion and rollback evidence.\n"
            "Use --version for the CLI version and COMMAND --help for options.\n"
            "Manual commands follow below.\n"
        )
    if command in ("prepare", "auto"):
        from .autonomous import main as autonomous_main

        return autonomous_main(command, argv[1:])
    if command in ("scaffold", "doctor", "inspect"):
        from .operations import main as operations_main

        return operations_main(command, argv[1:])
    if command == "verify":
        from .verification import main as verification_main

        return verification_main(argv[1:])
    if command == "replay":
        from .learning import main as learning_main

        return learning_main(argv[1:])

    if command == "study":
        from .prestudy import main as study_main

        return study_main(argv[1:])

    if command == "research":
        from .research_cli import main as research_main

        return research_main(argv[1:])

    if command == "evolve":
        from .evolution import main as evolution_main

        return evolution_main(argv[1:])

    if command == "promote":
        from .promotion import main as promotion_main

        return promotion_main(argv[1:])

    from .cli import main as manual_main, parse_args

    if command in ("ask", "tell", "run", "resume", "lock", "audit"):
        parsed = parse_args(argv)
        if (parsed.run.resolve() / "autonomy.json").exists():
            print(
                "autonomous_run: use python3 -m ispopt.workflow auto RUN",
                file=sys.stderr,
            )
            return 2
    return manual_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
