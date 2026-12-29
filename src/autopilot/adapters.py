"""AUT service adapters. Authenticated DOM rules are supplied by local calibration."""
from hashlib import sha256
import re
from urllib.parse import urlsplit

from playwright.sync_api import TimeoutError as BrowserTimeout

from .browser import ACCOUNTS, PORTAL, ManualIntervention, host, portal_entry, service_page, sign_in, trusted_url
from .schedule import Course, clock_time, day_number, normalized
from .storage import PLATFORMS
from .workflow import connected, locate, replay, target, validate, visible


def _course_rows(rows):
    counts = {}
    courses = []
    for data in rows:
        identity = (data["semester"], data["code"] or data["name"], data["group"], data["weekday"])
        ordinal = counts.get(identity, 0)
        counts[identity] = ordinal + 1
        key = sha256(repr((*identity, ordinal)).encode()).hexdigest()[:24]
        courses.append(Course(key=key, **data))
    return courses


def parse_rows(rows, columns, semester=""):
    required = ("name", "day", "start", "end")
    if any(field not in columns for field in required):
        raise ValueError("Map columns for course, weekday, start and end")
    if not rows:
        raise ValueError("The schedule selector returned no data rows")
    parsed = []
    for row in rows:
        def field(name):
            return normalized(row[columns[name]]) if name in columns else ""
        parsed.append({
            "name": field("name"), "weekday": day_number(field("day")),
            "start": clock_time(field("start")).strftime("%H:%M"),
            "end": clock_time(field("end")).strftime("%H:%M"),
            "code": field("code"), "group": field("group"), "instructor": field("instructor"),
            "semester": field("semester") or semester,
        })
    return _course_rows(parsed)


def parse_behestan_report(rows, semester):
    """Read the exact times from the tooltips on AUT report 1857 class cells."""
    if len(rows) < 2:
        raise ValueError("The Behestan report contains no weekday rows")
    meetings = []
    for row in rows[1:]:
        weekday = day_number(row[0]["text"])
        for cell in row[1:]:
            title = normalized(cell.get("title", ""))
            if not title:
                if normalized(cell["text"]):
                    raise ValueError("A Behestan class cell is missing its metadata")
                continue
            fields = re.fullmatch(
                r"نام درس\s*:\s*(.+?)\s+شماره درس\s*:\s*(.+?)\s+گروه\s*:\s*(.+?)"
                r"\s+ساعت\s*:\s*(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})(?:\s+.*)?", title,
            )
            if not fields:
                raise ValueError("A Behestan class cell has an unexpected metadata format")
            name, code, group, first, second = fields.groups()
            begin, end = sorted((clock_time(first), clock_time(second)))
            meetings.append({
                "name": name, "code": code, "group": group, "weekday": weekday,
                "start": begin.strftime("%H:%M"), "end": end.strftime("%H:%M"),
                "semester": semester, "instructor": "",
            })
    if not meetings:
        raise ValueError("The Behestan report had no class metadata")
    return _course_rows(meetings)


REPORT_TABLE = 'table:has(> tbody > tr > td[title*="شماره درس"]):has(> tbody > tr > td:text-is("روز/ساعت"))'
REPORT_TITLE = "برنامه هفتگی دانشجو"
REPORT_CELL_DATA = """rows => rows.map(row => Array.from(row.cells,
    c => ({text: c.innerText, span: c.colSpan, rowspan: c.rowSpan, title: c.title})))"""


def read_behestan_report(page):
    if page.evaluate("window.origin") != f"https://{PORTAL}":
        raise ManualIntervention("The weekly report did not come from the AUT portal")
    table = page.locator(REPORT_TABLE)
    table.wait_for(state="visible", timeout=10_000)
    if table.count() != 1:
        raise ValueError("Expected one weekly report timetable")
    label = normalized(page.locator("#np-id-1Table1_7").inner_text())
    if not label.startswith(REPORT_TITLE):
        raise ValueError("The report heading was not recognized")
    return parse_behestan_report(table.locator(":scope > tbody > tr").evaluate_all(REPORT_CELL_DATA), label)


def parse_grid(rows, semester=""):
    """Parse day-first merged cells using clock labels and header column spans."""
    if len(rows) < 2 or len(rows[0]) < 2:
        raise ValueError("Select a timetable beginning with the time header")
    boundaries = {}
    position = 0
    for cell in rows[0][1:]:
        stamps = re.findall(r"\d{1,2}:\d{2}", normalized(cell["text"]))
        if len(stamps) != 2:
            raise ValueError("Each timetable header cell needs two clock labels")
        start, end = sorted(clock_time(value) for value in stamps)
        boundaries[position] = start
        position += cell["span"]
        boundaries[position] = end
    data = []
    for row in rows[1:]:
        weekday = day_number(row[0]["text"])
        position = 0
        for cell in row[1:]:
            start = position
            position += cell["span"]
            if position > max(boundaries):
                raise ValueError("Timetable rows exceed the header grid")
            lines = [normalized(line) for line in cell["text"].splitlines() if normalized(line)]
            if not lines:
                continue
            if start not in boundaries or position not in boundaries:
                raise ValueError("A class cell does not align with timetable clock labels")
            title, _, group = lines[0].partition("گروه")
            data.append({
                "name": title.strip(" :،"), "weekday": weekday,
                "start": boundaries[start].strftime("%H:%M"),
                "end": boundaries[position].strftime("%H:%M"),
                "code": "", "group": group.strip(" :،"), "instructor": "", "semester": semester,
            })
    if not data:
        raise ValueError("No classes were found. The cached schedule was preserved")
    return _course_rows(data)


class StudentPortal:
    def __init__(self, secrets, configuration):
        self.secrets = secrets
        self.configuration = configuration

    def entry(self, page):
        return portal_entry(page)

    def discover(self, page):
        config = self.configuration
        if (not config.get("rows") and config.get("layout") != "behestan") or not config.get("ready"):
            raise ManualIntervention("Calibrate the signed-in portal schedule before refreshing")
        original = page
        page = self.entry(page)
        if host(page.url) == ACCOUNTS:
            page = sign_in(page, self.secrets, PORTAL, original=original)
        # Some SSO popups close and update the original window.
        if page.is_closed():
            page = original
        if config.get("schedule_url"):
            service_page(page, trusted_url(config["schedule_url"], PORTAL))
        ready = locate(page, target(config["ready"]))
        ready.wait_for(state="visible")
        if host(page.url) != PORTAL:
            raise ManualIntervention("Unexpected navigation while opening the portal schedule")
        for step in config.get("navigation", []):
            locate(page, target(step)).click()
        if config.get("layout") == "behestan":
            if config.get("report_popup"):
                with page.expect_popup(timeout=20_000) as popup:
                    locate(page, target(config["report_popup"])).click()
                page = popup.value
            return read_behestan_report(page)
        rows = locate(page, target(config["rows"]))
        rows.first.wait_for(state="visible")
        cells = rows.evaluate_all(REPORT_CELL_DATA)
        if any(c["rowspan"] != 1 for row in cells for c in row):
            raise ValueError("This schedule uses unsupported vertically merged cells")
        semester = normalized(locate(page, target(config["semester_target"])).inner_text()) \
            if config.get("semester_target") else normalized(config.get("semester", ""))
        if config.get("layout") == "grid":
            return parse_grid(cells, semester)
        columns = config.get("columns", {})
        if any(type(index) is not int or index < 0 for index in columns.values()):
            raise ValueError("Column indexes must be nonnegative integers")
        return parse_rows([[cell["text"] for cell in row] for row in cells], columns, semester)


def validate_mapping(mapping):
    if not isinstance(mapping, dict) or set(mapping) - {
        "platform", "course_url", "login", "ready", "available", "workflow", "course_tab"
    }:
        raise ValueError("Invalid course mapping fields")
    platform = mapping.get("platform")
    if platform not in PLATFORMS:
        raise ValueError("Select one of the two AUT LMS platforms")
    result = {
        "platform": platform, "course_url": trusted_url(mapping.get("course_url", ""), platform),
        "ready": target(mapping.get("ready")),
    }
    if mapping.get("workflow") is not None:
        result["workflow"] = validate(mapping["workflow"])
    for field in ("login", "available", "course_tab"):
        if mapping.get(field):
            result[field] = target(mapping[field])
    return result


class CalibratedLMS:
    def __init__(self, mapping, secrets):
        self.mapping = validate_mapping(mapping)
        if self.mapping["platform"] != self.platform:
            raise ValueError("Course mapping belongs to a different LMS")
        self.secrets = secrets

    def open_course(self, page):
        service_page(page, self.mapping["course_url"])
        ready = locate(page, self.mapping["ready"])
        self.handle_service_redirect(page, ready)
        login = self.mapping.get("login")
        if host(page.url) == self.platform and login:
            try:
                locate(page, login).or_(ready).first.wait_for()
            except BrowserTimeout:
                pass
            if host(page.url) == self.platform and visible(page, login) and not visible(page, self.mapping["ready"]):
                locate(page, login).click()
                page.wait_for_url(lambda url: host(url) == ACCOUNTS, timeout=10000)
        if host(page.url) == ACCOUNTS:
            sign_in(page, self.secrets, self.platform)
            if not visible(page, self.mapping["ready"]):
                service_page(page, self.mapping["course_url"])
        sign_in(page, self.secrets, self.platform, ready)
        if self.mapping.get("course_tab"):
            tab = locate(page, self.mapping["course_tab"])
            if tab.get_attribute("aria-expanded") != "true":
                tab.click()

    def handle_service_redirect(self, page, ready):
        pass

    @classmethod
    def discover(cls, page, config, secrets):
        service_page(page, trusted_url(config["url"], cls.platform))
        ready = locate(page, target(config["links"]))
        sign_in(page, secrets, cls.platform, ready.first)
        records = ready.evaluate_all("""links => links.map(link => ({
            name: link.innerText.trim(), url: link.href
        }))""")
        matching = []
        for item in records:
            if not item["name"]:
                continue
            try:
                trusted_url(item["url"], cls.platform)
            except ValueError:
                continue
            matching.append(item)
        return matching

    def available(self, page):
        marker = self.mapping.get("available")
        return not marker or visible(page, marker)

    def join(self, page, cancelled):
        return replay(page, self.mapping["workflow"], self.platform, cancelled)

    def connected(self, page):
        return connected(page, self.mapping["workflow"], self.platform)

    @staticmethod
    def close(context):
        context.close()


class PrimaryLMS(CalibratedLMS):
    platform = PLATFORMS[0]
    moodle = "courses.aut.ac.ir"

    def handle_service_redirect(self, page, ready):
        for _ in range(60):
            if host(page.url) in (self.moodle, ACCOUNTS) or ready.is_visible():
                break
            page.wait_for_timeout(200)
        if host(page.url) != self.moodle:
            return
        if urlsplit(page.url).path == "/login/index.php":
            page.get_by_text("ورود با سامانه یکپارچه", exact=True).click()
            page.wait_for_url(lambda url: host(url) in (ACCOUNTS, self.platform) or (
                host(url) == self.moodle and urlsplit(url).path != "/login/index.php"
            ), timeout=15000)
            if host(page.url) == ACCOUNTS:
                sign_in(page, self.secrets, (self.moodle, self.platform))
        if host(page.url) == self.moodle:
            service_page(page, self.mapping["course_url"])


class HomeLMS(CalibratedLMS):
    platform = PLATFORMS[1]


ADAPTERS = {adapter.platform: adapter for adapter in (PrimaryLMS, HomeLMS)}
