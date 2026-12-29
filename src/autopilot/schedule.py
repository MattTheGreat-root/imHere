"""Schedule rules and normalization. Weekdays are numbered Saturday first."""
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from unicodedata import normalize
from zoneinfo import ZoneInfo

import jdatetime

TEHRAN = ZoneInfo("Asia/Tehran")
DAYS = ("شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه")
DAY_NAMES = ("Saturday", "Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩يك", "01234567890123456789یک",
) | {ord(char): " " for char in "\u200c\u200e\u200f\u202a\u202b\u202c\u202d\u202e"}


def normalized(value: str) -> str:
    return " ".join(normalize("NFKC", value).translate(_TRANSLATION).split())


def day_number(value: str) -> int:
    token = normalized(value).replace(" ", "").casefold()
    for index, (persian, english) in enumerate(zip(DAYS, DAY_NAMES, strict=True)):
        if token in (normalized(persian).replace(" ", ""), english.lower()):
            return index
    raise ValueError("Unknown weekday")


def parse_date(value: str) -> date:
    year, month, day = map(int, normalized(value).replace("/", "-").split("-"))
    if year < 1700:
        result = jdatetime.date(year, month, day).togregorian()
        return date(result.year, result.month, result.day)
    return date(year, month, day)


def clock_time(value: str) -> time:
    hour, minute = map(int, normalized(value).split(":"))
    return time(hour, minute)


@dataclass(frozen=True)
class Course:
    key: str
    name: str
    weekday: int
    start: str
    end: str
    code: str = ""
    group: str = ""
    instructor: str = ""
    semester: str = ""

    def __post_init__(self):
        if not self.key.strip() or not self.name.strip() or not 0 <= self.weekday <= 6:
            raise ValueError("Course needs a key, name and weekday")
        if clock_time(self.start) >= clock_time(self.end):
            raise ValueError("Class end time must follow its start time on the same day")


@dataclass(frozen=True)
class Override:
    day: str
    key: str = ""
    cancelled: bool = True
    start: str = ""
    end: str = ""
    added: bool = False


@dataclass(frozen=True)
class Slot:
    course: Course
    start: datetime
    end: datetime

    @property
    def key(self) -> str:
        return f"{self.start.date().isoformat()}/{self.course.key}"

    def wake_at(self, minutes: int) -> datetime:
        return self.start - timedelta(minutes=minutes)


def occurrences(courses, first: date, last: date, overrides=()):
    by_day = {(item.day, item.key): item for item in overrides}
    result = []
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        iso = day.isoformat()
        if (iso, "") in by_day and by_day[iso, ""].cancelled:
            continue
        for course in courses:
            change = by_day.get((iso, course.key))
            if change and change.cancelled:
                continue
            if course.weekday != (day.weekday() + 2) % 7 and not (change and change.added):
                continue
            if change:
                course = replace(course, start=change.start or course.start, end=change.end or course.end)
            result.append(Slot(
                course, datetime.combine(day, clock_time(course.start), TEHRAN),
                datetime.combine(day, clock_time(course.end), TEHRAN),
            ))
    return sorted(result, key=lambda slot: (slot.start, slot.course.key))


def sleep_due(now: datetime, next_slot: Slot | None, wake_minutes: int, threshold: int) -> bool:
    return next_slot is None or next_slot.wake_at(wake_minutes) - now > timedelta(minutes=threshold)
