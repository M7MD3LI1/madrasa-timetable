import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from madrasa_timetable.cli import main

EXAMPLE = os.path.join(os.path.dirname(__file__), "..", "examples", "school.json")


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.timetable = os.path.join(self.tmp.name, "timetable.json")
        self.csv_path = os.path.join(self.tmp.name, "timetable.csv")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def solve_example(self):
        code, out, err = self.run_cli(
            "solve", "--input", EXAMPLE,
            "--output-json", self.timetable,
            "--output-csv", self.csv_path,
        )
        self.assertEqual(code, 0, err)
        return out

    def test_solve_writes_json_and_csv(self):
        out = self.solve_example()
        self.assertIn("no conflicts", out)
        with open(self.timetable, encoding="utf-8") as handle:
            data = json.load(handle)
        self.assertEqual(len(data["lessons"]), 60)
        with open(self.csv_path, encoding="utf-8") as handle:
            self.assertEqual(len(handle.read().strip().splitlines()), 61)

    def test_validate_and_show(self):
        self.solve_example()
        code, out, _ = self.run_cli(
            "validate", "--input", EXAMPLE, "--timetable", self.timetable
        )
        self.assertEqual(code, 0)
        self.assertIn("no violations", out)

        code, out, _ = self.run_cli(
            "show", "--input", EXAMPLE, "--timetable", self.timetable,
            "--class", "1A",
        )
        self.assertEqual(code, 0)
        self.assertIn("Class 1A", out)

    def test_validate_rejects_broken_timetable(self):
        self.solve_example()
        with open(self.timetable, encoding="utf-8") as handle:
            data = json.load(handle)
        data["lessons"] = data["lessons"][:-1]  # drop a lesson
        with open(self.timetable, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        code, out, _ = self.run_cli(
            "validate", "--input", EXAMPLE, "--timetable", self.timetable
        )
        self.assertEqual(code, 1)
        self.assertIn("violation", out)

    def test_unsatisfiable_input_reports_cleanly(self):
        problem = {
            "days": ["Sunday"],
            "periods_per_day": 1,
            "classes": [{"id": "1A", "requirements": {"music": 1}}],
            "teachers": [{"id": "t1", "subjects": ["math"]}],
            "rooms": [{"id": "r1"}],
        }
        path = os.path.join(self.tmp.name, "impossible.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(problem, handle)
        code, _, err = self.run_cli("solve", "--input", path)
        self.assertEqual(code, 1)
        self.assertIn("No conflict-free timetable", err)


if __name__ == "__main__":
    unittest.main()
