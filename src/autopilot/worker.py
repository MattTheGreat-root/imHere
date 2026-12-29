"""Entry point for scheduled and interactive worker operations."""
import argparse
from datetime import datetime, timedelta
import logging
from logging.handlers import RotatingFileHandler
import socket
import subprocess
import sys
from time import sleep
import uuid

from playwright.sync_api import Error as BrowserError

from .adapters import ADAPTERS, REPORT_TABLE, StudentPortal, read_behestan_report
from .browser import CAS, ManualIntervention, chrome, exclusive, portal_entry, service_page, trusted_url
from .notifications import drain, enqueue, start_delivery
from .power import platform, sleep_after_class
from .schedule import TEHRAN
from .storage import PLATFORMS, Secrets, Store
from .workflow import record

TERMINAL = {"Completed", "Failed", "Manual intervention required", "Cancelled"}
EVENTS = (
    "Connected", "Failed", "Manual intervention required", "Disconnected",
    "Reconnected", "Schedule changed", "Mapping required", "Conflict", "Completed",
)
LOG = logging.getLogger("autopilot")


def now_tehran():
    return datetime.now(TEHRAN)


def network_available(domain):
    try:
        with socket.create_connection((domain, 443), timeout=3):
            return True
    except OSError:
        return False


def refresh(store, secrets, browser=chrome):
    with browser(store.root) as context:
        courses = StudentPortal(secrets, store.get("portal")).discover(context.new_page())
    return save_schedule(store, courses)


def save_schedule(store, courses):
    changed, added = store.reconcile(courses)
    stamp = now_tehran()
    store.save(last_sync=stamp.isoformat())
    key = stamp.isoformat(timespec="minutes")
    if changed:
        enqueue(store, key, "Schedule changed", "AUTopilot — The university schedule changed.")
    missing = set(added) - store.mappings().keys()
    if missing:
        enqueue(store, key, "Mapping required", f"AUTopilot — New course sessions need LMS mappings ({len(missing)}).")
    return len(courses)


class Engine:
    def __init__(self, store, secrets, *, browser=chrome, now=now_tehran, wait=sleep,
                 network=network_available, adapters=None):
        self.store = store
        self.secrets = secrets
        self.browser = browser
        self.now = now
        self.wait = wait
        self.network = network
        self.adapters = ADAPTERS if adapters is None else adapters

    def emit(self, slot, mapping, state, detail="", key=None):
        key = key or slot.key
        name = mapping.get("platform", "")
        old = self.store.run(key)
        if old and old["state"] == state:
            return
        self.store.event(key, state, detail, create=(slot.course.name, name, slot.start.isoformat()))
        LOG.info("%s %s", state, key.split("/", 1)[0])
        if state in EVENTS:
            stamp = self.now().strftime("%H:%M")
            text = f"AUTopilot — {state}\n{slot.course.name}\n{name}\nTehran time: {stamp}"
            if detail:
                text += f"\n{detail}"
            enqueue(self.store, key, state, text)

    def run(self, slot, mapping, *, dry=False, key=None, automatic=True):
        key = key or slot.key
        mapping = mapping or {}
        emit = lambda state, detail="": self.emit(slot, mapping, state, detail, key=key)

        def cancelled():
            row = self.store.run(key)
            return (row is not None and row["stopped"]) or (automatic and not self.store.get("enabled"))

        def pause(seconds):
            end = self.now() + timedelta(seconds=max(0, seconds))
            while self.now() < min(end, slot.end) and not cancelled():
                self.wait(max(0, min(1, (min(end, slot.end) - self.now()).total_seconds())))

        old = self.store.run(key)
        if old is not None and (old["state"] in TERMINAL or old["stopped"]):
            return old["state"]
        emit("Scheduled")
        if not mapping:
            emit("Mapping required", "Confirm an LMS course mapping in Configuration.")
            emit("Manual intervention required", "This course has no LMS mapping.")
            return "Manual intervention required"
        try:
            adapter = self.adapters[mapping["platform"]](mapping, self.secrets)
        except (KeyError, TypeError, ValueError, AttributeError):
            emit("Manual intervention required", "Review this course's LMS mapping and workflow.")
            return "Manual intervention required"

        open_only = "workflow" not in mapping and mapping["platform"] in ADAPTERS
        emit("Preparing")
        join_at = slot.start - timedelta(minutes=self.store.get("early_minutes"))
        deadline = min(slot.end, slot.start + timedelta(minutes=self.store.get("late_minutes")))
        ever_connected = bool(old and old["connected"])
        failures = 0
        base = self.store.get("retry_seconds")
        pause((join_at - self.now()).total_seconds() if automatic else 0)
        try:
            while self.now() < (slot.end if ever_connected else deadline) and not cancelled():
                retry = min(180, base * 2 ** min(failures, 4))
                if not self.network(mapping["platform"]):
                    emit("Waiting for network")
                    failures += 1
                    if dry:
                        break
                    pause(retry)
                    continue
                if ever_connected:
                    emit("Reconnecting")
                try:
                    with self.browser(self.store.root) as context:
                        page = context.new_page()
                        emit("Authenticating")
                        try:
                            adapter.open_course(page)
                        except ManualIntervention as error:
                            if not open_only or dry:
                                raise
                            emit("Course open for manual sign-in", str(error))
                        else:
                            emit("Opening course")
                        if open_only and not dry:
                            emit("Course open for manual joining", "A classroom join workflow is still needed.")
                            pause((slot.end - self.now()).total_seconds())
                            if cancelled():
                                emit("Cancelled")
                                return "Cancelled"
                            emit("Manual intervention required", "The scheduled course window ended.")
                            return "Manual intervention required"
                        if dry:
                            emit("Completed", "Dry run verified the course page. A join workflow is still needed."
                                 if open_only else "Dry run verified the course page and workflow configuration.")
                            return "Completed"
                        while not adapter.available(page) and self.now() < (slot.end if ever_connected else deadline):
                            if cancelled():
                                break
                            emit("Waiting for classroom")
                            pause(base)
                            if not cancelled() and self.now() < slot.end:
                                adapter.open_course(page)
                        if cancelled() or self.now() >= (slot.end if ever_connected else deadline):
                            break
                        emit("Connecting")
                        page = adapter.join(page, cancelled)
                        verify_until = min(slot.end if ever_connected else deadline,
                                           self.now() + timedelta(seconds=25))
                        while not cancelled() and self.now() < verify_until and not adapter.connected(page):
                            pause(2)
                        if cancelled() or self.now() >= (slot.end if ever_connected else deadline):
                            break
                        if not adapter.connected(page):
                            raise ConnectionError("Classroom connection was not verified")
                        emit("Reconnected" if ever_connected else "Connected", "Classroom connection verified.")
                        ever_connected = True
                        failures = 0
                        while self.now() < slot.end and not cancelled():
                            pause(self.store.get("poll_seconds"))
                            if self.now() < slot.end and not cancelled() and (
                                    not adapter.connected(page) or not self.network(mapping["platform"])):
                                emit("Disconnected", "The classroom connection indicator disappeared.")
                                break
                except (BrowserError, ConnectionError):
                    if ever_connected:
                        emit("Disconnected", "Chrome or the classroom service became unavailable.")
                    else:
                        emit("Waiting for classroom", "The course or classroom could not be loaded.")
                    if dry:
                        break
                failures += 1
                pause(retry)
        except ManualIntervention as error:
            emit("Manual intervention required", str(error))
            return "Manual intervention required"
        if cancelled():
            emit("Cancelled")
            return "Cancelled"
        last = self.store.run(key)
        if ever_connected and last and last["state"] in ("Connected", "Reconnected"):
            emit("Completed", "The classroom closed at the end of the scheduled session.")
            return "Completed"
        emit("Failed", "Reconnection deadline reached." if ever_connected else "Classroom connection could not be verified.")
        return "Failed"


def configure_logging(store):
    handler = RotatingFileHandler(store.root / "autopilot.log", maxBytes=512_000,
                                  backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter('{"stamp":"%(asctime)s","event":"%(message)s"}'))
    LOG.addHandler(handler)
    LOG.setLevel(logging.INFO)


def tick(store, secrets, integration, *, wake=False):
    started = now_tehran()
    with exclusive(store.root / "worker.lock") as acquired:
        if not acquired:
            return
        engine = Engine(store, secrets)
        slots = store.slots(started)
        for slot in slots:
            row = store.run(slot.key)
            if row and row["state"] not in TERMINAL and (row["stopped"] or slot.end <= started):
                engine.emit(slot, store.mappings().get(slot.course.key, {}),
                            "Cancelled" if row["stopped"] else "Failed",
                            "The worker stopped before cleanup.")
        due = [
            slot for slot in slots
            if store.get("enabled") and slot.wake_at(store.get("wake_minutes")) <= started < slot.end
            and not ((row := store.run(slot.key)) and (row["state"] in TERMINAL or row["stopped"]))
        ]
        mappings = store.mappings()
        if due:
            slot = due[0]
            overlaps = [
                other for other in slots
                if other != slot and other.start < slot.end and slot.start < other.end
                and (other in due or started < other.start and store.run(other.key) is None)
            ]
            for other in overlaps:
                engine.emit(other, mappings.get(other.course.key, {}), "Conflict",
                            "Another class has priority. Use the override controls to reschedule.")
                engine.emit(other, mappings.get(other.course.key, {}), "Cancelled", "Overlapping class.")
            with integration.keep_awake():
                result = engine.run(slot, mappings.get(slot.course.key))
            now = now_tehran()
            upcoming = [item for item in store.slots(now) if item.end > now
                        and item.course.key in mappings and store.run(item.key) is None]
            if result == "Completed":
                wake_matched = wake and abs((started - slot.wake_at(store.get("wake_minutes"))).total_seconds()) <= 90
                integration.register(store, now, upcoming)
                sleep_after_class(store, integration, now, next(iter(upcoming), None), started, wake_matched)
        elif store.get("enabled") and store.get("sync_hours") and store.get("portal").get("ready"):
            last = store.get("last_sync_attempt")
            if not last or started - datetime.fromisoformat(last) >= timedelta(hours=store.get("sync_hours")):
                store.save(last_sync_attempt=started.isoformat())
                try:
                    refresh(store, secrets)
                except (ManualIntervention, BrowserError, ConnectionError, ValueError, KeyError, IndexError):
                    LOG.warning("Schedule refresh failed")
                    enqueue(store, started.date().isoformat(), "Manual intervention required",
                            "AUTopilot — Schedule refresh failed. The cached schedule is available.")
            integration.register(store, started, [s for s in store.slots(started) if s.course.key in store.mappings()])
        elif store.get("enabled"):
            integration.register(store, started, [s for s in slots if s.course.key in mappings])


def interactive(store, secrets, args):
    if args.action == "refresh":
        count = refresh(store, secrets)
        return f"Imported {count} scheduled class sessions."
    if args.action in ("login", "portal-setup", "record"):
        with chrome(store.root) as context:
            page = context.pages[0] if context.pages else context.new_page()
            if args.action in ("login", "portal-setup"):
                if args.value in PLATFORMS:
                    service_page(page, f"https://{args.value}/")
                elif args.value == "accounts":
                    service_page(page, CAS)
                else:
                    try:
                        page = portal_entry(page)
                    except (BrowserError, ConnectionError):
                        print("Open the portal in this Chrome window if it has not loaded.", flush=True)
                while context.pages and not (store.root / "finish-setup").exists():
                    context.pages[-1].wait_for_timeout(250)
                if args.action == "portal-setup":
                    reports = [tab for tab in context.pages if tab.locator(REPORT_TABLE).count() == 1]
                    if len(reports) != 1:
                        raise ManualIntervention("Leave one weekly report open before selecting Finish Browser Setup.")
                    count = save_schedule(store, read_behestan_report(reports[0]))
                    return f"Imported {count} scheduled class sessions from the open Behestan report."
                return "Local browser setup ended. Use Refresh Schedule or Dry Run to verify the signed-in service."
            draft = store.get("recording_draft", {})
            name = draft.get("platform")
            if name not in PLATFORMS or draft.get("course") != args.value:
                raise ValueError("Select an LMS and provide a stable course URL to record")
            url = trusted_url(draft["course_url"], name)
            hosts = {name, *draft.get("classroom_hosts", [])}
            steps = record(context, url, hosts, 300,
                           finished=lambda: (store.root / "finish-setup").exists())
            store.save(recorded_workflow={**draft, "steps": steps})
            return f"Recorded {len(steps)} steps for review."
    if args.action == "discover":
        name = args.value
        config = store.get("lms_discovery", {}).get(name)
        if name not in PLATFORMS or not config:
            raise ValueError("Set a course-list URL and link selector in LMS discovery configuration")
        with chrome(store.root) as context:
            items = ADAPTERS[name].discover(context.new_page(), config, secrets)
        store.save(discovered_courses=items)
        return f"Discovered {len(items)} courses for mapping review."
    if args.action in ("dry-run", "test-run"):
        current = now_tehran()
        slots = [slot for slot in store.slots(current) if slot.end > current and
                 (not args.value or args.value == slot.course.key)]
        if not slots:
            raise ValueError("No upcoming class matches the current schedule")
        slot = slots[0]
        from .schedule import Slot
        slot = Slot(slot.course, current, current + timedelta(minutes=3))
        with exclusive(store.root / "worker.lock") as acquired:
            if not acquired:
                raise ManualIntervention("A scheduled classroom session is already running")
            return Engine(store, secrets).run(slot, store.mappings().get(slot.course.key),
                                              dry=args.action == "dry-run", key=f"test/{uuid.uuid4().hex}",
                                              automatic=False)
    raise ValueError("Unknown worker operation")


def main():
    parser = argparse.ArgumentParser(prog="autopilot-worker")
    parser.add_argument("action", nargs="?", default="tick", choices=[
        "tick", "deliver", "refresh", "login", "portal-setup", "record", "discover", "dry-run", "test-run", "register", "diagnostics",
    ])
    parser.add_argument("value", nargs="?", default="")
    parser.add_argument("--wake", action="store_true")
    args = parser.parse_args()
    store = Store()
    configure_logging(store)
    try:
        if args.action == "diagnostics":
            print(platform().diagnostics())
            return 0
        if args.action == "register":
            now = now_tehran()
            store.save(windows_registration=None)
            platform().register(store, now, [s for s in store.slots(now) if s.course.key in store.mappings()])
            print("System scheduler updated.")
            return 0
        secrets = Secrets()
        if args.action == "deliver":
            drain(store, secrets)
            print("Notification delivery attempted. Undelivered messages remain queued.")
            return 0
        stop, thread = start_delivery(store, secrets)
        try:
            if args.action == "tick":
                tick(store, secrets, platform(), wake=args.wake)
            else:
                if args.action in ("login", "portal-setup", "record"):
                    (store.root / "finish-setup").unlink(missing_ok=True)
                result = interactive(store, secrets, args)
                print(result)
                if args.action in ("dry-run", "test-run") and result != "Completed":
                    return 1
        finally:
            stop.set()
            thread.join(timeout=1)
    except ManualIntervention as error:
        print(str(error), file=sys.stderr)
        return 1
    except (BrowserError, ConnectionError, OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError) as error:
        LOG.error("Operation failed (%s)", type(error).__name__)
        print(f"{args.action.replace('-', ' ').capitalize()} failed. Review the connection and local configuration.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
