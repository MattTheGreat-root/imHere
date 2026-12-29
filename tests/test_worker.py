from contextlib import contextmanager
from datetime import datetime, timedelta

from autopilot.browser import exclusive
from autopilot.notifications import drain, enqueue
from autopilot.power import sleep_after_class
from autopilot.schedule import Course, Slot, TEHRAN
from autopilot.storage import Secrets, Store
from autopilot.worker import Engine


class Timeline:
    def __init__(self):
        self.start = datetime(2025, 3, 22, 8, tzinfo=TEHRAN)
        self.current = self.start

    def now(self):
        return self.current

    def wait(self, seconds):
        self.current += timedelta(seconds=seconds)


class FakeContext:
    def new_page(self):
        return object()


class FakeAdapter:
    def __init__(self, timeline, loss):
        self.timeline = timeline
        self.loss = loss
        self.joins = 0

    def open_course(self, page):
        pass

    def available(self, page):
        return True

    def join(self, page, cancelled):
        self.joins += 1
        return page

    def connected(self, page):
        return self.joins > 1 or self.timeline.current < self.loss


@contextmanager
def simulated_browser(root):
    yield FakeContext()


def test_failure_recovery_and_duplicate_prevention(tmp_path):
    store = Store(tmp_path)
    store.save(enabled=True, early_minutes=0, retry_seconds=2, poll_seconds=2)
    clock = Timeline()
    fake = FakeAdapter(clock, clock.start + timedelta(seconds=6))
    slot = Slot(Course("a", "Demo", 0, "08:00", "09:00"), clock.start, clock.start + timedelta(seconds=18))
    mapping = {"platform": "demo"}
    engine = Engine(store, None, now=clock.now, wait=clock.wait, browser=simulated_browser,
                    network=lambda domain: clock.now() >= clock.start + timedelta(seconds=2),
                    adapters={"demo": lambda mapping, secrets: fake})
    assert engine.run(slot, mapping) == "Completed"
    assert fake.joins == 2
    assert {"Waiting for network", "Connected", "Disconnected", "Reconnected", "Completed"} <= {
        row["state"] for row in store.history()
    }
    assert engine.run(slot, mapping) == "Completed"
    assert fake.joins == 2
    with exclusive(tmp_path / "lock") as first:
        assert first
        with exclusive(tmp_path / "lock") as second:
            assert not second


def test_stop_cancels_reconnect(tmp_path):
    store = Store(tmp_path)
    store.save(enabled=True, early_minutes=0, retry_seconds=2, poll_seconds=2)
    clock = Timeline()
    fake = FakeAdapter(clock, clock.start + timedelta(seconds=1))
    slot = Slot(Course("a", "Demo", 0, "08:00", "09:00"), clock.start, clock.start + timedelta(seconds=18))

    def wait(seconds):
        clock.wait(seconds)
        store.stop(slot.key)

    engine = Engine(store, None, now=clock.now, wait=wait, browser=simulated_browser,
                    network=lambda _: True, adapters={"demo": lambda *args: fake})
    assert engine.run(slot, {"platform": "demo"}) == "Cancelled"
    assert engine.run(slot, {"platform": "demo"}) == "Cancelled"
    assert fake.joins == 1


def test_secure_storage_and_durable_outbox(tmp_path):
    class Vault:
        values = {}

        def get_password(self, service, name):
            return self.values.get((service, name))

        def set_password(self, service, name, value):
            self.values[service, name] = value

        def delete_password(self, service, name):
            del self.values[service, name]

    store = Store(tmp_path)
    store.save(telegram_chat="123", telegram_events=["Connected"])
    secrets = Secrets(Vault())
    secrets.set("telegram_token", "fake-token")
    enqueue(store, "run", "Connected", "Verified")
    enqueue(store, "run", "Connected", "Duplicate")
    enqueue(store, "run", "Failed", "Filtered")
    drain(store, secrets, sender=lambda *args: False)
    with store.db() as db:
        assert db.execute("SELECT count(*), MAX(attempts) FROM outbox").fetchone()[:] == (1, 1)
        db.execute("UPDATE outbox SET available=0")
    sent = []
    drain(store, secrets, sender=lambda *args: sent.append(args) or True)
    assert sent == [("fake-token", "123", "Verified")]
    assert b"fake-token" not in store.path.read_bytes()
    secrets.set("telegram_token", "")
    assert not secrets.get("telegram_token")


def test_sleep_policy_verifies_next_wake_and_idle_state(tmp_path):
    class Integration:
        slept = False
        confirmed = False

        def idle_seconds(self):
            return 3600

        def wake_registered(self, when):
            return self.confirmed

        def suspend(self):
            self.slept = True

    store = Store(tmp_path)
    store.save(auto_sleep=True)
    clock = Timeline()
    next_slot = Slot(Course("a", "Demo", 0, "10:00", "11:00"),
                     clock.start + timedelta(hours=2), clock.start + timedelta(hours=3))
    integration = Integration()
    assert not sleep_after_class(store, integration, clock.start, next_slot, clock.start, True)
    integration.confirmed = True
    assert not sleep_after_class(store, integration, clock.start, next_slot, clock.start, False)
    assert sleep_after_class(store, integration, clock.start, next_slot, clock.start, True)
    assert integration.slept
