import pytest

from autopilot.adapters import parse_grid, parse_rows, validate_mapping
from autopilot.browser import PORTAL_LOGIN, trusted_url
from autopilot.workflow import validate


def test_schedule_grid_matches_observed_report_shape():
    def cell(text, span=1):
        return {"text": text, "span": span}
    data = parse_grid([
        [cell("روز/ساعت"), cell("۰۸:۰۰\n۰۹:۰۰"), cell("۰۹:۰۰\n۱۰:۰۰"), cell("۱۰:۰۰\n۱۱:۰۰")],
        [cell("شنبه"), cell(""), cell("درس آزمایشی گروه: ۰۲\nامتحان در ۱۴۰۵/۱۰/۱", 2)],
    ], "ترم نمونه")
    assert [(c.name, c.weekday, c.start, c.end, c.group) for c in data] == [
        ("درس آزمایشی", 0, "09:00", "11:00", "02"),
    ]


def test_structured_rows_and_stable_identity():
    columns = dict(name=0, day=1, start=2, end=3, code=4)
    first = parse_rows([["برنامه سازی", "سه‌شنبه", "۰۹:۰۰", "۱۰:۰۰", "123"]], columns)
    second = parse_rows([["عنوان اصلاح شده", "سه شنبه", "10:00", "11:00", "123"]], columns)
    assert first[0].key == second[0].key
    with pytest.raises(ValueError):
        parse_rows([], columns)


def test_workflow_validation_requires_connection_marker():
    workflow = {
        "steps": [{"action": "click", "target": {"selector": 'button:text-is("Listen Only")'}},
                  {"action": "tab"}],
        "connected": {"selector": "#connected", "frames": ["iframe#classroom"]},
    }
    parsed = validate(workflow)
    assert validate(parsed) == parsed
    with pytest.raises(ValueError):
        validate({"steps": [], "connected": {"selector": "#password"}})
    with pytest.raises(ValueError):
        validate({"steps": []})
    assert trusted_url(PORTAL_LOGIN, "portal.aut.ac.ir") == PORTAL_LOGIN
    with pytest.raises(ValueError):
        trusted_url("https://lms.aut.ac.ir/?ticket=value", "lms.aut.ac.ir")
    with pytest.raises(ValueError):
        validate_mapping({"platform": "lms.aut.ac.ir", "course_url": "https://outside.invalid/"})


def test_behestan_uses_exact_tooltip_times():
    from autopilot.adapters import parse_behestan_report

    [course] = parse_behestan_report([
        [{"text": "روز/ساعت"}],
        [{"text": "يك شنبه"}, {"text": " "}, {
            "text": "درس ساختگی گروه: ۰۷\nامتحان ۱۱:۰۰-۱۰:۰۰",
            "title": "نام درس : درس ساختگی شماره درس : ۸۰۷ گروه : ۰۷ ساعت : ۱۰:۴۵-۰۹:۱۵ تعداد ثبت نامي : ۱",
        }],
    ], "برنامه هفتگی دانشجو در نیمسال نمونه")
    assert (course.weekday, course.code, course.group, course.start, course.end) == (
        1, "807", "07", "09:15", "10:45",
    )
