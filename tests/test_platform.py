from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import plistlib

from autopilot.platform import macos, windows
from autopilot.schedule import Course, Slot, TEHRAN
from autopilot.storage import Store


def test_macos_launch_agent(tmp_path, monkeypatch):
    store = Store(tmp_path / "data")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    commands = []

    def run(args, **kwargs):
        commands.append(args)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(macos.subprocess, "run", run)
    macos.register(store, None, [])
    with (tmp_path / "Library/LaunchAgents" / f"{macos.LABEL}.plist").open("rb") as stream:
        plist = plistlib.load(stream)
    assert plist["StartInterval"] == 60
    assert plist["ProgramArguments"][-1] == "autopilot.worker"
    assert any(command[1] == "bootstrap" for command in commands)


def test_windows_wake_task_and_verification(tmp_path, monkeypatch):
    store = Store(tmp_path)
    store.save(enabled=True)
    calls = []

    def powershell(script, **values):
        calls.append((script, values))
        return "verified\n"

    monkeypatch.setattr(windows, "powershell", powershell)
    now = datetime(2025, 3, 22, 8, tzinfo=TEHRAN)
    slot = Slot(Course("a", "Demo", 0, "10:00", "11:00"), now + timedelta(hours=2), now + timedelta(hours=3))
    windows.register(store, now, [slot])
    windows.register(store, now, [slot])
    assert len(calls) == 1
    assert "-WakeToRun" in calls[0][0]
    assert "-LogonType Interactive" in calls[0][0]
    assert windows.wake_registered(slot.wake_at(5))
