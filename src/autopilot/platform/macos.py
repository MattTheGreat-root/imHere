"""Set up an awake-only user LaunchAgent and use caffeinate during classes."""
from contextlib import contextmanager
import os
from pathlib import Path
import plistlib
import subprocess
import sys

LABEL = "org.autopilot.worker"


def register(store, now, slots):
    directory = Path.home() / "Library" / "LaunchAgents"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{LABEL}.plist"
    domain = f"gui/{os.getuid()}"
    command = [sys.executable, "--worker"] if getattr(sys, "frozen", False) else [
        sys.executable, "-m", "autopilot.worker",
    ]
    contents = plistlib.dumps({
        "Label": LABEL, "ProgramArguments": command,
        "RunAtLoad": store.get("startup"), "StartInterval": 60,
    })
    installed = subprocess.run(["launchctl", "print", f"{domain}/{LABEL}"],
                               capture_output=True, timeout=10).returncode == 0
    if path.exists() and path.read_bytes() == contents and installed:
        return
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(contents)
    temporary.replace(path)
    if installed:
        subprocess.run(["launchctl", "bootout", f"{domain}/{LABEL}"], check=True, timeout=15)
    subprocess.run(["launchctl", "bootstrap", domain, str(path)], check=True, timeout=15)


@contextmanager
def keep_awake():
    with subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())]) as process:
        try:
            yield
        finally:
            process.terminate()


def diagnostics():
    return "AUTopilot runs from a user LaunchAgent while macOS is awake. Automatic wake and sleep are disabled."
