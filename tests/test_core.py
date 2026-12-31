import csv
import io
import json
import os
import sys
import tempfile
import unittest
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from madrasa_timetable import (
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
from madrasa_timetable.core import lessons_to_csv, load_lessons

EXAMPLE = os.path.join(os.path.dirname(__file__), "..", "examples", "school.json")


def small_problem(**overrides) -> Problem:
    """Two classes, three subjects, tight enough to exercise the solver."""
    data = dict(
        days=["Sunday", "Monday", "Tuesday"],
        periods_per_day=4,
        classes=[
            SchoolClass(id="1A", name="1A", size=30,
                        requirements={"math": 3, "english": 2, "science": 2}),
            SchoolClass(id="1B", name="1B", size=25,
                        requirements={"math": 3, "english": 2, "science": 2}),
        ],
        teachers=[
            Teacher(id="t-math", name="Math Teacher", subjects=["math"],
                    max_periods_per_day=3),
            Teacher(id="t-eng", name="English Teacher", subjects=["english"],
                    max_periods_per_day=3),
            Teacher(id="t-sci", name="Science Teacher", subjects=["science"],
                    max_periods_per_day=3),
        ],
        rooms=[
            Room(id="r1", name="Room 1", capacity=40,
                 subjects=["math", "english"]),
            Room(id="r2", name="Room 2", capacity=40,
                 subjects=["math", "english"]),
            Room(id="lab", name="Lab", capacity=40, subjects=["science"]),
        ],
    )
    data.update(overrides)
    return Problem(**data)


class SolverTests(unittest.TestCase):
    def test_solves_small_problem_without_violations(self):
        problem = small_problem()
        lessons = solve(problem)
        self.assertIsNotNone(lessons)
        self.assertEqual(len(lessons), 14)
        self.assertEqual(validate(problem, lessons), [])

    def test_requirement_counts_are_exact(self):
        problem = small_problem()
        lessons = solve(problem)
        counts = Counter((l.class_id, l.subject) for l in lessons)
        for school_class in problem.classes:
            for subject, required in school_class.requirements.items():
                self.assertEqual(counts[(school_class.id, subject)], required)

    def test_no_double_booking_anywhere(self):
        lessons = solve(small_problem())
        for key in (
            lambda l: (l.class_id, l.day, l.period),
            lambda l: (l.teacher_id, l.day, l.period),
            lambda l: (l.room_id, l.day, l.period),
        ):
            slots = [key(l) for l in lessons]
            self.assertEqual(len(slots), len(set(slots)))

    def test_science_always_in_the_lab(self):
        lessons = solve(small_problem())
        for lesson in lessons:
            if lesson.subject == "science":
                self.assertEqual(lesson.room_id, "lab")

    def test_teacher_unavailability_respected(self):
        problem = small_problem()
        problem.teachers[0].unavailable = {
            ("Sunday", 1), ("Sunday", 2), ("Sunday", 3), ("Sunday", 4)
        }
        lessons = solve(problem)
        self.assertIsNotNone(lessons)
        for lesson in lessons:
            if lesson.teacher_id == "t-math":
                self.assertNotEqual(lesson.day, "Sunday")

    def test_teacher_daily_cap_respected(self):
        problem = small_problem()
        for teacher in problem.teachers:
            teacher.max_periods_per_day = 2
        lessons = solve(problem)
        self.assertIsNotNone(lessons)
        loads = Counter((l.teacher_id, l.day) for l in lessons)
        self.assertTrue(all(load <= 2 for load in loads.values()))

    def test_same_subject_spread_over_days(self):
        problem = small_problem(max_same_subject_per_day=1)
        lessons = solve(problem)
        self.assertIsNotNone(lessons)
        counts = Counter((l.class_id, l.subject, l.day) for l in lessons)
        self.assertTrue(all(count == 1 for count in counts.values()))

    def test_room_capacity_respected(self):
        problem = small_problem()
        problem.rooms.append(Room(id="tiny", name="Tiny", capacity=10))
        lessons = solve(problem)
        self.assertNotIn("tiny", {l.room_id for l in lessons})

    def test_unsatisfiable_when_no_qualified_teacher(self):
        problem = small_problem()
        problem.classes[0].requirements["music"] = 1
        self.assertIsNone(solve(problem))

    def test_unsatisfiable_when_teacher_never_available(self):
        problem = small_problem()
        problem.teachers[0].unavailable = {
            (day, period)
            for day in problem.days
            for period in range(1, problem.periods_per_day + 1)
        }
        self.assertIsNone(solve(problem))

    def test_solver_is_deterministic(self):
        problem = small_problem()
        first = [(l.class_id, l.subject, l.day, l.period) for l in solve(problem)]
        second = [(l.class_id, l.subject, l.day, l.period) for l in solve(problem)]
        self.assertEqual(first, second)

    def test_example_school_solves(self):
        problem = Problem.load(EXAMPLE)
        solver = Solver(problem)
        lessons = solver.solve()
        self.assertIsNotNone(lessons)
        self.assertEqual(len(lessons), problem.total_lessons)
        self.assertEqual(validate(problem, lessons), [])


class ProblemParsingTests(unittest.TestCase):
    def test_from_dict_accepts_both_unavailable_forms(self):
        problem = Problem.from_dict(
            {
                "days": ["Sunday"],
                "periods_per_day": 2,
                "classes": [{"id": "1A", "requirements": {"math": 1}}],
                "teachers": [
                    {
                        "id": "t1",
                        "subjects": ["math"],
                        "unavailable": [["Sunday", 1], {"day": "Sunday", "period": 2}],
                    }
                ],
                "rooms": [{"id": "r1"}],
            }
        )
        self.assertEqual(
            problem.teachers[0].unavailable, {("Sunday", 1), ("Sunday", 2)}
        )

    def test_duplicate_ids_rejected(self):
        with self.assertRaises(ValidationError):
            small_problem(
                teachers=[
                    Teacher(id="t", name="A", subjects=["math"]),
                    Teacher(id="t", name="B", subjects=["english"]),
                ]
            )

    def test_class_needing_more_periods_than_the_week_rejected(self):
        with self.assertRaises(ValidationError):
            Problem(
                days=["Sunday"],
                periods_per_day=2,
                classes=[SchoolClass(id="1A", name="1A",
                                     requirements={"math": 3})],
                teachers=[Teacher(id="t", name="T", subjects=["math"])],
                rooms=[Room(id="r", name="R")],
            )

    def test_unknown_unavailable_day_rejected(self):
        with self.assertRaises(ValidationError):
            small_problem(
                teachers=[
                    Teacher(id="t", name="T", subjects=["math"],
                            unavailable={("Friday", 1)})
                ]
            )


class ValidationReportTests(unittest.TestCase):
    def test_valid_timetable_has_no_violations(self):
        problem = small_problem()
        self.assertEqual(validate(problem, solve(problem)), [])

    def test_double_booking_detected(self):
        problem = small_problem()
        lessons = [
            Lesson("1A", "math", "Sunday", 1, "t-math", "r1"),
            Lesson("1B", "math", "Sunday", 1, "t-math", "r2"),
        ]
        violations = validate(problem, lessons)
        self.assertTrue(any("double-booked" in v for v in violations))

    def test_unqualified_teacher_detected(self):
        problem = small_problem()
        lessons = [Lesson("1A", "math", "Sunday", 1, "t-eng", "r1")]
        violations = validate(problem, lessons)
        self.assertTrue(any("cannot teach" in v for v in violations))

    def test_missing_periods_detected(self):
        problem = small_problem()
        violations = validate(problem, [])
        self.assertTrue(any("needs 3 math" in v for v in violations))

    def test_wrong_room_detected(self):
        problem = small_problem()
        lessons = [Lesson("1A", "science", "Sunday", 1, "t-sci", "r1")]
        violations = validate(problem, lessons)
        self.assertTrue(any("cannot host" in v for v in violations))


class ExportTests(unittest.TestCase):
    def test_json_round_trip(self):
        problem = small_problem()
        lessons = solve(problem)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "timetable.json")
            write_json(lessons, path)
            with open(path, encoding="utf-8") as handle:
                raw = json.load(handle)
            self.assertEqual(len(raw["lessons"]), len(lessons))
            loaded = load_lessons(path)
        self.assertEqual(validate(problem, loaded), [])

    def test_csv_export(self):
        problem = small_problem()
        lessons = solve(problem)
        rows = list(csv.reader(io.StringIO(lessons_to_csv(lessons, problem))))
        self.assertEqual(
            rows[0], ["day", "period", "class_id", "subject", "teacher_id", "room_id"]
        )
        self.assertEqual(len(rows), len(lessons) + 1)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "timetable.csv")
            write_csv(lessons, path, problem)
            self.assertTrue(os.path.exists(path))

    def test_format_timetable_grid(self):
        problem = small_problem()
        text = format_timetable(problem, solve(problem), class_id="1A")
        self.assertIn("Class 1A", text)
        self.assertIn("Sunday", text)
        self.assertNotIn("Class 1B", text)
        with self.assertRaises(ValidationError):
            format_timetable(problem, [], class_id="9Z")


if __name__ == "__main__":
    unittest.main()
