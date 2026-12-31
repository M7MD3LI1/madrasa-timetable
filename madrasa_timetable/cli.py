"""Command-line interface for Madrasa Timetable.

Usage examples::

    python -m madrasa_timetable solve --input examples/school.json \
        --output-json timetable.json --output-csv timetable.csv
    python -m madrasa_timetable validate --input examples/school.json \
        --timetable timetable.json
    python -m madrasa_timetable show --input examples/school.json \
        --timetable timetable.json --class 1A
"""

from __future__ import annotations

import argparse
import sys

from .core import (
    Problem,
    Solver,
    ValidationError,
    format_timetable,
    load_lessons,
    validate,
    write_csv,
    write_json,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="madrasa-timetable",
        description="Generate a conflict-free weekly school timetable.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("solve", help="solve a problem JSON file")
    p.add_argument("--input", required=True, help="problem JSON file")
    p.add_argument("--output-json", default=None, help="write timetable JSON here")
    p.add_argument("--output-csv", default=None, help="write timetable CSV here")

    p = sub.add_parser("validate", help="check a timetable against a problem")
    p.add_argument("--input", required=True, help="problem JSON file")
    p.add_argument("--timetable", required=True, help="timetable JSON file")

    p = sub.add_parser("show", help="print a timetable as a weekly grid")
    p.add_argument("--input", required=True, help="problem JSON file")
    p.add_argument("--timetable", required=True, help="timetable JSON file")
    p.add_argument("--class", dest="class_id", default=None,
                   help="only show this class id")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        problem = Problem.load(args.input)
        if args.command == "solve":
            solver = Solver(problem)
            lessons = solver.solve()
            if lessons is None:
                print(
                    "No conflict-free timetable exists for this input "
                    f"(searched {solver.nodes_explored} nodes). "
                    "Loosen a constraint and try again.",
                    file=sys.stderr,
                )
                return 1
            violations = validate(problem, lessons)
            if violations:  # Defensive: the solver should never produce these.
                print("Internal error: solver output failed validation:",
                      file=sys.stderr)
                for violation in violations:
                    print(f"  - {violation}", file=sys.stderr)
                return 1
            if args.output_json:
                write_json(lessons, args.output_json)
                print(f"Wrote {len(lessons)} lessons to {args.output_json}")
            if args.output_csv:
                write_csv(lessons, args.output_csv, problem)
                print(f"Wrote {len(lessons)} lessons to {args.output_csv}")
            if not args.output_json and not args.output_csv:
                print(format_timetable(problem, lessons), end="")
            else:
                print(
                    f"Solved: {len(lessons)} lessons, no conflicts "
                    f"({solver.nodes_explored} search nodes)."
                )
        elif args.command == "validate":
            lessons = load_lessons(args.timetable)
            violations = validate(problem, lessons)
            if violations:
                print(f"Invalid timetable — {len(violations)} violation(s):")
                for violation in violations:
                    print(f"  - {violation}")
                return 1
            print(f"Valid timetable: {len(lessons)} lessons, no violations.")
        elif args.command == "show":
            lessons = load_lessons(args.timetable)
            print(format_timetable(problem, lessons, args.class_id), end="")
    except (ValidationError, OSError, KeyError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
