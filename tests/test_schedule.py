from datetime import date, datetime, timedelta

import pytest

from autopilot.schedule import Course, Override, TEHRAN, day_number, normalized, parse_date, sleep_due
from autopilot.storage import Store, suggestions


def test_persian_and_tehran():
    assert normalized("  كلاس يكم ۱۲٣  ") == "کلاس یکم 123"
    assert day_number("سه‌شنبه") == 3
    assert parse_date("۱۴۰۴/۰۱/۰۱") == date(2025, 3, 21)
    assert datetime(2025, 3, 22, tzinfo=TEHRAN).utcoffset() == timedelta(hours=3, minutes=30)


def test_reconciliation_and_schedule(tmp_path):
    store = Store(tmp_path)
    a = Course("a", "درس", 0, "09:00", "10:00", code="۱۲")
    b = Course("b", "Practice", 0, "11:00", "12:00")
    store.save(semester_start="2025-03-22", semester_end="2025-03-29")
    assert store.reconcile([a, b]) == (True, ["a", "b"])
    assert store.reconcile([a, b]) == (False, [])
    store.map_course("a", {"platform": "lms.aut.ac.ir"})
    now = datetime(2025, 3, 22, 7, tzinfo=TEHRAN)
    assert [s.course.key for s in store.slots(now)][:4] == ["a", "b", "a", "b"]
    assert store.slots(now)[4].start.date() == date(2025, 4, 5)
    store.set_override(Override("2025-03-22", "b"))
    store.set_override(Override("2025-03-29"))
    slot, following, *_ = store.slots(now)
    assert following.start.date() == date(2025, 4, 5)
    assert slot.wake_at(5).hour == 8 and slot.wake_at(5).minute == 55
    assert sleep_due(now, slot, 5, 45)
    assert not sleep_due(slot.wake_at(5) - timedelta(minutes=45), slot, 5, 45)
    store.correct(Course("a", "Corrected", 0, "09:00", "10:00"))
    store.reconcile([b])
    assert store.courses() == [b]
    assert store.saved_mappings()[Store.mapping_key(a)]["platform"] == "lms.aut.ac.ir"
    store.reconcile([a, b])
    assert store.mappings()["a"]["platform"] == "lms.aut.ac.ir"
    assert any(c.name == "Corrected" for c in store.courses())
    assert suggestions(a, [{"name": "Different", "code": "12"}])
    with pytest.raises(ValueError):
        store.reconcile([a, a])


def test_course_mapping_is_shared_across_weekly_meetings(tmp_path):
    store = Store(tmp_path)
    a = Course("sat", "Course", 0, "09:00", "10:00", code="121", group="02")
    b = Course("mon", "Course", 2, "09:00", "10:00", code="121", group="02")
    store.reconcile([a])
    store.map_course(a.key, {"platform": "lms.aut.ac.ir"})
    store.reconcile([a, b])
    assert store.mappings()[b.key] == store.mappings()[a.key]


def test_imported_schedule_keeps_repeating_until_replaced(tmp_path):
    store = Store(tmp_path)
    now = datetime(2026, 12, 30, 8, tzinfo=TEHRAN)
    store.reconcile([Course("a", "First", 4, "13:30", "15:00"),
                     Course("b", "Second", 4, "15:00", "17:00")])
    assert [slot.course.key for slot in store.slots(now)[:2]] == ["a", "b"]
    assert [slot.course.key for slot in store.slots(now + timedelta(weeks=10))[:2]] == ["a", "b"]
    store.reconcile([Course("c", "Replacement", 4, "10:00", "11:00")])
    assert {slot.course.key for slot in store.slots(now)} == {"c"}
