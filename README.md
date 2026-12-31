# Madrasa Timetable

A school timetable generator written in pure Python (standard library
only — nothing to install). You describe the school in one JSON file —
classes and the periods each subject needs per week, teachers and what
they can teach, rooms and what they can host — and it produces a
conflict-free weekly timetable as JSON, CSV, or a printable grid.

I teach programming to school students, and every term I watch the same
scene: someone senior builds the timetable by hand on a big sheet of
paper, and one teacher ends up in two classrooms at the same time. This
is my attempt to make that sheet of paper unnecessary. The interesting
part is not the input format, it is the constraint solver underneath.

## The constraints it enforces

- A class, a teacher and a room can each be in only one lesson per slot.
- Teachers only teach subjects they are qualified for.
- Teachers are never scheduled in their unavailable slots.
- A teacher teaches at most `max_periods_per_day` lessons a day.
- A room must fit the class size, and subject-restricted rooms (a
  science lab, a computer room) only host matching lessons.
- A class gets at most `max_same_subject_per_day` periods of the same
  subject in one day, so maths does not all land on Sunday morning.
- Every class receives exactly the number of periods per subject it
  asked for — no more, no less.

If no timetable can satisfy everything, the tool says so instead of
handing back a broken one.

## Quick start

Requires Python 3.10 or newer. There are no dependencies.

```bash
git clone <this-repo>
cd madrasa-timetable

# Solve the bundled example school
python -m madrasa_timetable solve --input examples/school.json \
    --output-json timetable.json --output-csv timetable.csv

# Independently check a timetable against the problem
python -m madrasa_timetable validate --input examples/school.json \
    --timetable timetable.json

# Print one class's week as a grid
python -m madrasa_timetable show --input examples/school.json \
    --timetable timetable.json --class 1A
```

The example in [`examples/school.json`](examples/school.json) is a
Sunday-Thursday school with 6 periods a day, 3 classes, 7 teachers and
4 rooms (one of them a science lab). It needs 60 lessons a week, and
the solver places all 60 with no conflicts.

## Input format

```json
{
  "days": ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday"],
  "periods_per_day": 6,
  "max_same_subject_per_day": 2,
  "classes": [
    {"id": "1A", "name": "First preparatory A", "size": 32,
     "requirements": {"math": 5, "arabic": 5, "english": 4,
                      "science": 4, "social_studies": 2}}
  ],
  "teachers": [
    {"id": "t-math-1", "name": "Hossam Adel", "subjects": ["math"],
     "max_periods_per_day": 4, "unavailable": [["Thursday", 5]]}
  ],
  "rooms": [
    {"id": "lab-1", "name": "Science lab", "capacity": 36,
     "subjects": ["science"]}
  ]
}
```

Notes:

- Periods are 1-based everywhere (`1` is the first period of the day).
- A room with an empty or missing `subjects` list can host any subject.
- `unavailable` entries can be `["Sunday", 1]` pairs or
  `{"day": "Sunday", "period": 1}` objects.
- Malformed input (duplicate ids, a class needing more periods than the
  week has slots, an unavailable slot on a day that does not exist) is
  rejected up front with a specific message.

## How the solver works

The solver in `madrasa_timetable/core.py` is a backtracking search with
one variable per required lesson. A variable's domain is every
(day, period, teacher, room) combination that already satisfies the
static constraints — teacher qualified and available, room big enough
and allowed to host the subject. During the search, occupancy indexes
for classes, teachers and rooms plus per-day load counters make each
legality check a few set lookups.

Two heuristics keep it fast on school-sized inputs:

1. **MRV (minimum remaining values).** The search always branches on
   the unassigned lesson with the fewest currently-legal placements, so
   dead ends surface immediately instead of deep in the tree. If any
   candidate lesson has zero legal placements, the search backtracks
   before branching at all.
2. **Least-loaded value ordering.** Placements are tried in order of
   how little of that subject the class already has that day, then how
   lightly loaded the teacher is that day. This spreads lessons across
   the week instead of packing the first day.

One more trick: the five weekly maths periods of a class are
interchangeable, so the solver only ever branches on the first
unassigned occurrence of each (class, subject) pair. That removes a
large amount of symmetric search for free.

Validation is a separate, independent function — it re-checks a
timetable from scratch and returns a list of human-readable violations.
That means `validate` can also check a timetable somebody built by
hand, which is exactly the paper-sheet scenario this project came from.

The solver is also usable as a library:

```python
from madrasa_timetable import Problem, solve, validate, format_timetable

problem = Problem.load("examples/school.json")
lessons = solve(problem)
assert validate(problem, lessons) == []
print(format_timetable(problem, lessons, class_id="1A"))
```

## Tests

```bash
python -m unittest discover -s tests -v
```

28 tests cover solving small and example-sized problems, exact
requirement counts, double-booking freedom, lab-only science lessons,
teacher unavailability and daily caps, subject spreading, room
capacity, unsatisfiable inputs, determinism, input parsing, the
validation report, JSON/CSV export and the CLI.

## Project layout

```
madrasa_timetable/
    __init__.py    public API
    __main__.py    python -m entry point
    core.py        problem model, backtracking solver, validation, export
    cli.py         solve / validate / show commands
tests/
    test_core.py
    test_cli.py
examples/
    school.json    sample school (3 classes, 7 teachers, 4 rooms)
```

## License

MIT — see [LICENSE](LICENSE).

— Muhammad Ali
