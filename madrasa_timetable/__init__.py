"""Madrasa Timetable — a school timetable generator.

Reads classes, teachers and rooms from JSON and produces a conflict-free
weekly timetable with a backtracking constraint solver.
"""

from .core import (
    Lesson,
    Problem,
    Room,
    SchoolClass,
    Solver,
    Teacher,
    ValidationError,
    format_timetable,
    solve,
    validate,
    write_csv,
    write_json,
)

__all__ = [
    "Lesson",
    "Problem",
    "Room",
    "SchoolClass",
    "Solver",
    "Teacher",
    "ValidationError",
    "format_timetable",
    "solve",
    "validate",
    "write_csv",
    "write_json",
]

__version__ = "1.0.0"
