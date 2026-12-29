"""Local SQLite state. Each operation has an independent transaction."""
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

from platformdirs import user_data_path

from .schedule import Course, Override, TEHRAN, occurrences, parse_date, normalized

DEFAULTS = {
    "enabled": False, "startup": True, "wake_minutes": 5, "early_minutes": 3,
    "retry_seconds": 30, "late_minutes": 30, "poll_seconds": 15,
    "auto_sleep": False, "sleep_threshold": 45, "idle_minutes": 10,
    "sync_hours": 0, "semester_start": "", "semester_end": "", "portal": {},
    "telegram_chat": "", "telegram_events": [],
}
PLATFORMS = ("lms.aut.ac.ir", "lmshome.aut.ac.ir")


def data_dir() -> Path:
    path = user_data_path("AUTopilot", appauthor=False, roaming=False)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


class Secrets:
    def __init__(self, backend=None):
        if backend is None:
            if sys.platform == "darwin":
                from keyring.backends.macOS import Keyring
            elif sys.platform == "win32":
                from keyring.backends.Windows import WinVaultKeyring as Keyring
            else:
                raise RuntimeError("This platform has no configured OS credential vault")
            backend = Keyring()
        self.backend = backend

    def get(self, name: str) -> str:
        return self.backend.get_password("AUTopilot", name) or ""

    def set(self, name: str, value: str):
        if value:
            self.backend.set_password("AUTopilot", name, value)
        elif self.get(name):
            self.backend.delete_password("AUTopilot", name)


class Store:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else data_dir()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = self.root / "autopilot.sqlite3"
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS courses (
                    id TEXT PRIMARY KEY, imported TEXT, correction TEXT, active INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS mappings (id TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS overrides (
                    day TEXT, id TEXT, value TEXT NOT NULL, PRIMARY KEY(day, id)
                );
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, course TEXT, platform TEXT, scheduled TEXT,
                    state TEXT NOT NULL, connected TEXT, stopped INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS history (
                    seq INTEGER PRIMARY KEY, id TEXT, stamp TEXT, state TEXT, detail TEXT
                );
                CREATE TABLE IF NOT EXISTS delivered (id TEXT PRIMARY KEY, stamp REAL);
                CREATE TABLE IF NOT EXISTS outbox (
                    id TEXT PRIMARY KEY, body TEXT, available REAL, attempts INTEGER DEFAULT 0
                );
            """)

    @contextmanager
    def db(self):
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def get(self, name, default=None):
        with self.db() as db:
            row = db.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
        return json.loads(row["value"]) if row else DEFAULTS.get(name, default)

    def save(self, **values):
        with self.db() as db:
            db.executemany("REPLACE INTO settings VALUES (?, ?)", [
                (key, json.dumps(value, ensure_ascii=False)) for key, value in values.items()
            ])

    def courses(self):
        with self.db() as db:
            rows = db.execute("SELECT COALESCE(correction, imported) AS data FROM courses WHERE active=1")
            return [Course(**json.loads(row["data"])) for row in rows]

    def reconcile(self, discovered):
        incoming = {item.key: json.dumps(asdict(item), ensure_ascii=False) for item in discovered}
        if len(incoming) != len(discovered):
            raise ValueError("Duplicate schedule identities")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = dict(db.execute("SELECT id, imported FROM courses WHERE imported IS NOT NULL AND active=1"))
            db.execute("UPDATE courses SET active=0 WHERE imported IS NOT NULL")
            db.executemany("""
                INSERT INTO courses(id, imported, active) VALUES (?, ?, 1)
                ON CONFLICT(id) DO UPDATE SET imported=excluded.imported, active=1
            """, incoming.items())
        return incoming != previous, sorted(incoming.keys() - previous.keys())

    def correct(self, course: Course):
        with self.db() as db:
            db.execute("""
                INSERT INTO courses(id, correction, active) VALUES (?, ?, 1)
                ON CONFLICT(id) DO UPDATE SET correction=excluded.correction
            """, (course.key, json.dumps(asdict(course), ensure_ascii=False)))

    def saved_mappings(self):
        with self.db() as db:
            return {row["id"]: json.loads(row["value"]) for row in db.execute("SELECT * FROM mappings")}

    @staticmethod
    def mapping_key(course):
        identity = (normalized(course.semester), normalized(course.code or course.name), normalized(course.group))
        return f"course-{sha256(repr(identity).encode()).hexdigest()[:24]}"

    def mapping_courses(self):
        with self.db() as db:
            rows = db.execute("SELECT COALESCE(imported, correction) AS data FROM courses WHERE active=1")
            return [Course(**json.loads(row["data"])) for row in rows]

    def mappings(self):
        saved = self.saved_mappings()
        result = {key: value for key, value in saved.items() if not key.startswith("course-")}
        for course in self.mapping_courses():
            shared = saved.get(self.mapping_key(course))
            if course.key not in result and shared:
                result[course.key] = shared
        return result

    def map_course(self, key, mapping):
        courses = self.mapping_courses()
        course = next((item for item in courses if item.key == key), None)
        if course is None:
            self.save_mappings({key: mapping})
            return
        shared = self.mapping_key(course)
        related = [item.key for item in courses if self.mapping_key(item) == shared]
        with self.db() as db:
            db.executemany("DELETE FROM mappings WHERE id=?", [(item,) for item in related])
            db.execute("REPLACE INTO mappings VALUES (?, ?)", (shared, json.dumps(mapping, ensure_ascii=False)))

    def save_mappings(self, mappings):
        rows = [(key, json.dumps(mapping, ensure_ascii=False)) for key, mapping in mappings.items()]
        with self.db() as db:
            db.executemany("REPLACE INTO mappings VALUES (?, ?)", rows)

    def set_override(self, item: Override):
        parse_date(item.day)
        with self.db() as db:
            db.execute("REPLACE INTO overrides VALUES (?, ?, ?)",
                       (item.day, item.key, json.dumps(asdict(item))))

    def clear_override(self, day, key):
        with self.db() as db:
            db.execute("DELETE FROM overrides WHERE day=? AND id=?", (day, key))

    def overrides(self):
        with self.db() as db:
            return [Override(**json.loads(row["value"])) for row in db.execute("SELECT value FROM overrides")]

    def slots(self, now: datetime):
        start, end = self.get("semester_start"), self.get("semester_end")
        if not start or not end:
            return []
        first = max(now.astimezone(TEHRAN).date(), parse_date(start))
        return occurrences(self.courses(), first, parse_date(end), self.overrides())

    def event(self, key, state, detail="", *, create=None):
        stamp = datetime.now(TEHRAN).isoformat(timespec="seconds")
        with self.db() as db:
            if create:
                db.execute("""
                    INSERT INTO runs(id, course, platform, scheduled, state) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO NOTHING
                """, (key, *create, state))
            db.execute("""UPDATE runs SET state=?, connected=CASE WHEN ?='Connected'
                          THEN COALESCE(connected, ?) ELSE connected END WHERE id=?""",
                       (state, state, stamp, key))
            db.execute("INSERT INTO history(id, stamp, state, detail) VALUES (?, ?, ?, ?)",
                       (key, stamp, state, detail))

    def run(self, key):
        with self.db() as db:
            return db.execute("SELECT * FROM runs WHERE id=?", (key,)).fetchone()

    def stop(self, key):
        with self.db() as db:
            db.execute("UPDATE runs SET stopped=1 WHERE id=?", (key,))

    def history(self):
        with self.db() as db:
            return list(db.execute("""
                SELECT h.*, r.course, r.platform, r.scheduled, r.connected, r.stopped
                FROM history h LEFT JOIN runs r USING (id) ORDER BY h.seq DESC LIMIT 300
            """))


def suggestions(course, discovered):
    title = normalized(course.name).casefold()
    code = normalized(course.code)
    by_code = [option for option in discovered if code and code == normalized(option.get("code", ""))]
    return by_code or [option for option in discovered if normalized(option["name"]).casefold() == title]
