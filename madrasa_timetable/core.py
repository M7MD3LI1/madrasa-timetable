"""Core solver for the Madrasa timetable generator.

The problem
-----------
A school week is a grid of ``days x periods_per_day`` slots.  Every class
needs a fixed number of periods of each subject per week.  Each lesson
also needs a teacher who can teach that subject and a room that fits the
class.  The hard constraints are:

* a class, a teacher and a room can each be in only one lesson per slot;
* a teacher only teaches subjects they are qualified for;
* a teacher is never scheduled in one of their unavailable slots;
* a teacher teaches at most ``max_periods_per_day`` lessons a day;
* a room's capacity must fit the class, and if the room is restricted
  to certain subjects (a science lab, say) the lesson must match;
* a class gets at most ``max_same_subject_per_day`` periods of the same
  subject in one day, so maths does not all land on Sunday morning.

The solver
----------
Plain backtracking over one variable per required lesson, with two
classic heuristics that make it practical on school-sized inputs:

* **MRV (minimum remaining values):** always branch on the unassigned
  lesson with the fewest currently-legal placements, so dead ends are
  discovered as early as possible.
* **Least-loaded value ordering:** try placements on days where the
  class has less of that subject and the teacher is less loaded first,
  which spreads lessons over the week instead of packing Monday.

Occurrences of the same (class, subject) pair are interchangeable, so
the solver only ever branches on the first unassigned occurrence of each
pair.  That removes a large amount of symmetric search for free.

Everything is standard library only; input and output are JSON/CSV so
the tool fits into whatever spreadsheet workflow a school already has.
"""

from __future__ import annotations

import csv
import io
import json
import os
from dataclasses import asdict, dataclass, field


class ValidationError(Exception):
    """Raised when the problem description itself is malformed."""


# --------------------------------------------------------------------------
# Domain objects
# --------------------------------------------------------------------------

@dataclass
class Teacher:
    id: str
    name: str
    subjects: list[str]
    max_periods_per_day: int = 6
    # Set of (day_name, period) pairs; periods are 1-based.
    unavailable: set[tuple[str, int]] = field(default_factory=set)

    def __post_init__(self) -> None:
        if not self.id or not self.id.strip():
            raise ValidationError("teacher id must not be empty")
        if not self.subjects:
            raise ValidationError(f"teacher {self.id!r} must teach at least one subject")
        if self.max_periods_per_day <= 0:
            raise ValidationError("max_periods_per_day must be positive")
        # Accept lists (from JSON) as well as tuples.
        self.unavailable = {(str(day), int(period)) for day, period in self.unavailable}


@dataclass
class SchoolClass:
    id: str
    name: str
    size: int = 30
    # subject -> required periods per week
    requirements: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.id or not self.id.strip():
            raise ValidationError("class id must not be empty")
        if self.size <= 0:
            raise ValidationError("class size must be positive")
        for subject, periods in self.requirements.items():
            if periods < 0:
                raise ValidationError(
                    f"required periods for {subject!r} must not be negative"
                )

    @property
    def total_periods(self) -> int:
        return sum(self.requirements.values())


@dataclass
class Room:
    id: str
    name: str
    capacity: int = 40
    # Empty means the room can host any subject.
    subjects: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.id or not self.id.strip():
            raise ValidationError("room id must not be empty")
        if self.capacity <= 0:
            raise ValidationError("room capacity must be positive")

    def can_host(self, school_class: SchoolClass, subject: str) -> bool:
        if self.capacity < school_class.size:
            return False
        return not self.subjects or subject in self.subjects


@dataclass
class Lesson:
    """One placed lesson in a finished timetable."""

    class_id: str
    subject: str
    day: str
    period: int  # 1-based
    teacher_id: str
    room_id: str


@dataclass
class Problem:
    days: list[str]
    periods_per_day: int
    classes: list[SchoolClass]
    teachers: list[Teacher]
    rooms: list[Room]
    max_same_subject_per_day: int = 2

    def __post_init__(self) -> None:
        if not self.days:
            raise ValidationError("at least one school day is required")
        if len(set(self.days)) != len(self.days):
            raise ValidationError("day names must be unique")
        if self.periods_per_day <= 0:
            raise ValidationError("periods_per_day must be positive")
        if self.max_same_subject_per_day <= 0:
            raise ValidationError("max_same_subject_per_day must be positive")
        for label, items in (
            ("class", self.classes),
            ("teacher", self.teachers),
            ("room", self.rooms),
        ):
            ids = [item.id for item in items]
            if len(set(ids)) != len(ids):
                raise ValidationError(f"duplicate {label} id in problem")
        slots = len(self.days) * self.periods_per_day
        for school_class in self.classes:
            if school_class.total_periods > slots:
                raise ValidationError(
                    f"class {school_class.id!r} needs "
                    f"{school_class.total_periods} periods but the week only "
                    f"has {slots} slots"
                )
        for teacher in self.teachers:
            for day, period in teacher.unavailable:
                if day not in self.days:
                    raise ValidationError(
                        f"teacher {teacher.id!r} is unavailable on unknown "
                        f"day {day!r}"
                    )
                if not 1 <= period <= self.periods_per_day:
                    raise ValidationError(
                        f"teacher {teacher.id!r} unavailable period {period} "
                        f"is outside 1..{self.periods_per_day}"
                    )

    # Lookup helpers ------------------------------------------------------

    def class_by_id(self, class_id: str) -> SchoolClass | None:
        return next((c for c in self.classes if c.id == class_id), None)

    def teacher_by_id(self, teacher_id: str) -> Teacher | None:
        return next((t for t in self.teachers if t.id == teacher_id), None)

    def room_by_id(self, room_id: str) -> Room | None:
        return next((r for r in self.rooms if r.id == room_id), None)

    @property
    def total_lessons(self) -> int:
        return sum(c.total_periods for c in self.classes)

    # Serialisation -------------------------------------------------------

    @classmethod
    def from_dict(cls, data: dict) -> "Problem":
        try:
            teachers = []
            for raw in data.get("teachers", []):
                unavailable = set()
                for entry in raw.get("unavailable", []):
                    if isinstance(entry, dict):
                        unavailable.add((entry["day"], int(entry["period"])))
                    else:  # ["Sunday", 1] pair form
                        day, period = entry
                        unavailable.add((day, int(period)))
                teachers.append(
                    Teacher(
                        id=raw["id"],
                        name=raw.get("name", raw["id"]),
                        subjects=list(raw["subjects"]),
                        max_periods_per_day=int(raw.get("max_periods_per_day", 6)),
                        unavailable=unavailable,
                    )
                )
            return cls(
                days=list(data["days"]),
                periods_per_day=int(data["periods_per_day"]),
                classes=[
                    SchoolClass(
                        id=raw["id"],
                        name=raw.get("name", raw["id"]),
                        size=int(raw.get("size", 30)),
                        requirements={
                            subject: int(periods)
                            for subject, periods in raw.get("requirements", {}).items()
                        },
                    )
                    for raw in data.get("classes", [])
                ],
                teachers=teachers,
                rooms=[
                    Room(
                        id=raw["id"],
                        name=raw.get("name", raw["id"]),
                        capacity=int(raw.get("capacity", 40)),
                        subjects=list(raw.get("subjects", [])),
                    )
                    for raw in data.get("rooms", [])
                ],
                max_same_subject_per_day=int(data.get("max_same_subject_per_day", 2)),
            )
        except KeyError as error:
            raise ValidationError(f"missing required field in problem: {error}") from None

    @classmethod
    def load(cls, path: str) -> "Problem":
        with open(path, encoding="utf-8") as handle:
            return cls.from_dict(json.load(handle))


# --------------------------------------------------------------------------
# Solver
# --------------------------------------------------------------------------

# A placement is (day_index, period, teacher_id, room_id).
_Placement = tuple[int, int, str, str]


class Solver:
    """Backtracking search with MRV variable ordering.

    ``solve()`` returns a list of :class:`Lesson`, or ``None`` when the
    problem has no conflict-free timetable.  ``nodes_explored`` counts
    the search nodes visited, which is handy when tuning an input that
    turns out to be over-constrained.
    """

    def __init__(self, problem: Problem, max_nodes: int = 500_000) -> None:
        self.problem = problem
        self.max_nodes = max_nodes
        self.nodes_explored = 0
        self._variables: list[tuple[str, str]] = []  # (class_id, subject) per lesson
        self._domains: list[list[_Placement]] = []
        self._assignment: list[_Placement | None] = []
        # Occupancy indexes, maintained incrementally during search.
        self._class_busy: set[tuple[str, int, int]] = set()
        self._teacher_busy: set[tuple[str, int, int]] = set()
        self._room_busy: set[tuple[str, int, int]] = set()
        self._teacher_day_load: dict[tuple[str, int], int] = {}
        self._class_subject_day: dict[tuple[str, str, int], int] = {}
        self._build_variables()

    def _build_variables(self) -> None:
        problem = self.problem
        for school_class in problem.classes:
            for subject in sorted(school_class.requirements):
                domain = self._static_domain(school_class, subject)
                for _ in range(school_class.requirements[subject]):
                    self._variables.append((school_class.id, subject))
                    self._domains.append(domain)
        self._assignment = [None] * len(self._variables)

    def _static_domain(
        self, school_class: SchoolClass, subject: str
    ) -> list[_Placement]:
        """Placements that satisfy every constraint not involving other lessons."""
        problem = self.problem
        placements: list[_Placement] = []
        teachers = [t for t in problem.teachers if subject in t.subjects]
        rooms = [r for r in problem.rooms if r.can_host(school_class, subject)]
        for day_index, day in enumerate(problem.days):
            for period in range(1, problem.periods_per_day + 1):
                for teacher in teachers:
                    if (day, period) in teacher.unavailable:
                        continue
                    for room in rooms:
                        placements.append((day_index, period, teacher.id, room.id))
        return placements

    # -- constraint checks against the partial assignment ------------------

    def _is_legal(self, index: int, placement: _Placement) -> bool:
        class_id, subject = self._variables[index]
        day_index, period, teacher_id, room_id = placement
        if (class_id, day_index, period) in self._class_busy:
            return False
        if (teacher_id, day_index, period) in self._teacher_busy:
            return False
        if (room_id, day_index, period) in self._room_busy:
            return False
        teacher = self.problem.teacher_by_id(teacher_id)
        assert teacher is not None  # domains only contain known teachers
        if self._teacher_day_load.get((teacher_id, day_index), 0) >= (
            teacher.max_periods_per_day
        ):
            return False
        if self._class_subject_day.get((class_id, subject, day_index), 0) >= (
            self.problem.max_same_subject_per_day
        ):
            return False
        return True

    def _place(self, index: int, placement: _Placement) -> None:
        class_id, subject = self._variables[index]
        day_index, period, teacher_id, room_id = placement
        self._assignment[index] = placement
        self._class_busy.add((class_id, day_index, period))
        self._teacher_busy.add((teacher_id, day_index, period))
        self._room_busy.add((room_id, day_index, period))
        self._teacher_day_load[(teacher_id, day_index)] = (
            self._teacher_day_load.get((teacher_id, day_index), 0) + 1
        )
        self._class_subject_day[(class_id, subject, day_index)] = (
            self._class_subject_day.get((class_id, subject, day_index), 0) + 1
        )

    def _unplace(self, index: int, placement: _Placement) -> None:
        class_id, subject = self._variables[index]
        day_index, period, teacher_id, room_id = placement
        self._assignment[index] = None
        self._class_busy.discard((class_id, day_index, period))
        self._teacher_busy.discard((teacher_id, day_index, period))
        self._room_busy.discard((room_id, day_index, period))
        self._teacher_day_load[(teacher_id, day_index)] -= 1
        self._class_subject_day[(class_id, subject, day_index)] -= 1

    # -- search --------------------------------------------------------------

    def _candidate_variables(self) -> list[int]:
        """First unassigned occurrence of each (class, subject) pair.

        Later occurrences are interchangeable with the first, so
        branching on them separately would only repeat symmetric work.
        """
        seen: set[tuple[str, str]] = set()
        candidates: list[int] = []
        for index, variable in enumerate(self._variables):
            if self._assignment[index] is None and variable not in seen:
                seen.add(variable)
                candidates.append(index)
        return candidates

    def _ordered_values(self, index: int, legal: list[_Placement]) -> list[_Placement]:
        class_id, subject = self._variables[index]

        def sort_key(placement: _Placement) -> tuple:
            day_index, period, teacher_id, room_id = placement
            return (
                self._class_subject_day.get((class_id, subject, day_index), 0),
                self._teacher_day_load.get((teacher_id, day_index), 0),
                day_index,
                period,
                teacher_id,
                room_id,
            )

        return sorted(legal, key=sort_key)

    def _search(self, assigned: int) -> bool:
        if assigned == len(self._variables):
            return True
        if self.nodes_explored >= self.max_nodes:
            return False
        self.nodes_explored += 1

        # MRV: pick the candidate variable with the fewest legal values.
        best_index: int | None = None
        best_legal: list[_Placement] | None = None
        for index in self._candidate_variables():
            legal = [p for p in self._domains[index] if self._is_legal(index, p)]
            if not legal:
                return False  # dead end; fail before branching further
            if best_legal is None or len(legal) < len(best_legal):
                best_index, best_legal = index, legal
                if len(legal) == 1:
                    break
        assert best_index is not None and best_legal is not None

        for placement in self._ordered_values(best_index, best_legal):
            self._place(best_index, placement)
            if self._search(assigned + 1):
                return True
            self._unplace(best_index, placement)
        return False

    def solve(self) -> list[Lesson] | None:
        # A lesson with an empty static domain can never be placed
        # (no qualified teacher, or no room that fits).
        if any(not domain for domain in self._domains):
            return None
        if not self._search(0):
            return None
        lessons: list[Lesson] = []
        for (class_id, subject), placement in zip(self._variables, self._assignment):
            assert placement is not None
            day_index, period, teacher_id, room_id = placement
            lessons.append(
                Lesson(
                    class_id=class_id,
                    subject=subject,
                    day=self.problem.days[day_index],
                    period=period,
                    teacher_id=teacher_id,
                    room_id=room_id,
                )
            )
        lessons.sort(
            key=lambda lesson: (
                lesson.class_id,
                self.problem.days.index(lesson.day),
                lesson.period,
            )
        )
        return lessons


def solve(problem: Problem) -> list[Lesson] | None:
    """Convenience wrapper around :class:`Solver`."""
    return Solver(problem).solve()


# --------------------------------------------------------------------------
# Validation (independent of the solver, so it can check hand-made tables)
# --------------------------------------------------------------------------

def _as_lesson(raw: Lesson | dict) -> Lesson:
    if isinstance(raw, Lesson):
        return raw
    return Lesson(
        class_id=raw["class_id"],
        subject=raw["subject"],
        day=raw["day"],
        period=int(raw["period"]),
        teacher_id=raw["teacher_id"],
        room_id=raw["room_id"],
    )


def validate(problem: Problem, lessons: list[Lesson | dict]) -> list[str]:
    """Return a list of human-readable violations; empty means valid."""
    violations: list[str] = []
    parsed = [_as_lesson(lesson) for lesson in lessons]

    class_slots: dict[tuple[str, str, int], Lesson] = {}
    teacher_slots: dict[tuple[str, str, int], Lesson] = {}
    room_slots: dict[tuple[str, str, int], Lesson] = {}
    teacher_day_load: dict[tuple[str, str], int] = {}
    class_subject_day: dict[tuple[str, str, str], int] = {}
    delivered: dict[tuple[str, str], int] = {}

    for lesson in parsed:
        where = f"{lesson.day} period {lesson.period}"
        school_class = problem.class_by_id(lesson.class_id)
        teacher = problem.teacher_by_id(lesson.teacher_id)
        room = problem.room_by_id(lesson.room_id)
        if school_class is None:
            violations.append(f"unknown class {lesson.class_id!r} at {where}")
        if teacher is None:
            violations.append(f"unknown teacher {lesson.teacher_id!r} at {where}")
        if room is None:
            violations.append(f"unknown room {lesson.room_id!r} at {where}")
        if lesson.day not in problem.days:
            violations.append(f"unknown day {lesson.day!r} for class {lesson.class_id}")
        if not 1 <= lesson.period <= problem.periods_per_day:
            violations.append(
                f"period {lesson.period} out of range for class "
                f"{lesson.class_id} on {lesson.day}"
            )

        for label, index, key in (
            ("class", class_slots, (lesson.class_id, lesson.day, lesson.period)),
            ("teacher", teacher_slots, (lesson.teacher_id, lesson.day, lesson.period)),
            ("room", room_slots, (lesson.room_id, lesson.day, lesson.period)),
        ):
            if key in index:
                violations.append(
                    f"{label} {key[0]} is double-booked on {where} "
                    f"({index[key].subject} and {lesson.subject})"
                )
            else:
                index[key] = lesson

        if teacher is not None:
            if lesson.subject not in teacher.subjects:
                violations.append(
                    f"teacher {teacher.id} cannot teach {lesson.subject} ({where})"
                )
            if (lesson.day, lesson.period) in teacher.unavailable:
                violations.append(
                    f"teacher {teacher.id} is unavailable on {where} "
                    f"but teaches class {lesson.class_id}"
                )
            load_key = (teacher.id, lesson.day)
            teacher_day_load[load_key] = teacher_day_load.get(load_key, 0) + 1
            if teacher_day_load[load_key] == teacher.max_periods_per_day + 1:
                violations.append(
                    f"teacher {teacher.id} exceeds {teacher.max_periods_per_day} "
                    f"periods on {lesson.day}"
                )
        if school_class is not None and room is not None:
            if room.capacity < school_class.size:
                violations.append(
                    f"room {room.id} holds {room.capacity} but class "
                    f"{school_class.id} has {school_class.size} students ({where})"
                )
            if room.subjects and lesson.subject not in room.subjects:
                violations.append(
                    f"room {room.id} cannot host {lesson.subject} ({where})"
                )

        subject_key = (lesson.class_id, lesson.subject, lesson.day)
        class_subject_day[subject_key] = class_subject_day.get(subject_key, 0) + 1
        if class_subject_day[subject_key] == problem.max_same_subject_per_day + 1:
            violations.append(
                f"class {lesson.class_id} has more than "
                f"{problem.max_same_subject_per_day} {lesson.subject} periods "
                f"on {lesson.day}"
            )
        delivered_key = (lesson.class_id, lesson.subject)
        delivered[delivered_key] = delivered.get(delivered_key, 0) + 1

    for school_class in problem.classes:
        for subject, required in school_class.requirements.items():
            got = delivered.get((school_class.id, subject), 0)
            if got != required:
                violations.append(
                    f"class {school_class.id} needs {required} {subject} "
                    f"periods but the timetable has {got}"
                )
    for (class_id, subject), got in sorted(delivered.items()):
        school_class = problem.class_by_id(class_id)
        if school_class is not None and subject not in school_class.requirements:
            violations.append(
                f"class {class_id} has {got} {subject} periods it never asked for"
            )
    return violations


# --------------------------------------------------------------------------
# Export and display
# --------------------------------------------------------------------------

def lessons_to_dicts(lessons: list[Lesson]) -> list[dict]:
    return [asdict(lesson) for lesson in lessons]


def write_json(lessons: list[Lesson], path: str) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"lessons": lessons_to_dicts(lessons)}, handle,
                  ensure_ascii=False, indent=2)
        handle.write("\n")


def load_lessons(path: str) -> list[Lesson]:
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    raw_lessons = data["lessons"] if isinstance(data, dict) else data
    return [_as_lesson(raw) for raw in raw_lessons]


def lessons_to_csv(lessons: list[Lesson], problem: Problem | None = None) -> str:
    day_order = {day: i for i, day in enumerate(problem.days)} if problem else {}
    ordered = sorted(
        lessons,
        key=lambda lesson: (
            day_order.get(lesson.day, 0),
            lesson.period,
            lesson.class_id,
        ),
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["day", "period", "class_id", "subject", "teacher_id", "room_id"])
    for lesson in ordered:
        writer.writerow(
            [lesson.day, lesson.period, lesson.class_id, lesson.subject,
             lesson.teacher_id, lesson.room_id]
        )
    return buffer.getvalue()


def write_csv(lessons: list[Lesson], path: str, problem: Problem | None = None) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(lessons_to_csv(lessons, problem))


def format_timetable(
    problem: Problem, lessons: list[Lesson], class_id: str | None = None
) -> str:
    """A readable weekly grid per class, for the terminal or a printout."""
    classes = (
        [c for c in problem.classes if c.id == class_id]
        if class_id
        else problem.classes
    )
    if class_id and not classes:
        raise ValidationError(f"no class with id {class_id!r}")
    by_slot = {(l.class_id, l.day, l.period): l for l in lessons}
    # Column width adapts to the longest cell so long subject names
    # (social_studies) do not run into the next column.
    cell_width = max(
        [18]
        + [
            len(f"{l.subject} ({l.teacher_id}/{l.room_id})") + 2
            for l in lessons
        ]
    )
    lines: list[str] = []
    for school_class in classes:
        lines.append(f"Class {school_class.id} — {school_class.name}")
        header = ["Day".ljust(12)] + [
            f"P{period}".ljust(cell_width)
            for period in range(1, problem.periods_per_day + 1)
        ]
        lines.append("".join(header).rstrip())
        for day in problem.days:
            row = [day.ljust(12)]
            for period in range(1, problem.periods_per_day + 1):
                lesson = by_slot.get((school_class.id, day, period))
                cell = (
                    f"{lesson.subject} ({lesson.teacher_id}/{lesson.room_id})"
                    if lesson
                    else "-"
                )
                row.append(cell.ljust(cell_width))
            lines.append("".join(row).rstrip())
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
