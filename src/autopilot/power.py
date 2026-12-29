"""Platform selection and conservative post-class power policy."""
import sys

from .schedule import sleep_due


def platform():
    if sys.platform == "win32":
        from .platform import windows
        return windows
    if sys.platform == "darwin":
        from .platform import macos
        return macos
    raise RuntimeError("Scheduling is supported on macOS and Windows")


def sleep_after_class(store, integration, now, next_slot, started, wake_triggered):
    if not store.get("auto_sleep") or not wake_triggered or not hasattr(integration, "suspend"):
        return False
    if not sleep_due(now, next_slot, store.get("wake_minutes"), store.get("sleep_threshold")):
        return False
    if integration.idle_seconds() < max((now - started).total_seconds(), store.get("idle_minutes") * 60):
        return False
    if next_slot is not None and not integration.wake_registered(next_slot.wake_at(store.get("wake_minutes"))):
        return False
    integration.suspend()
    return True
