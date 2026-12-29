"""Deterministic capabilities used by reviewed, locally calibrated workflows."""
import re
from urllib.parse import urlsplit

from playwright.sync_api import TimeoutError as BrowserTimeout

from .browser import ACCOUNTS, ManualIntervention, host

BLOCKED = re.compile(
    r"quiz|attendance|confirmation code|captcha|microphone|webcam|camera|حضور\s*و?\s*غیاب|آزمون",
    re.IGNORECASE,
)


def selector(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 220:
        raise ValueError("Enter a short DOM selector")
    if BLOCKED.search(value) or re.search(r"(?i)password|token|ticket|cookie|secret|javascript:", value):
        raise ValueError("This selector is outside classroom navigation")
    return value


def target(value):
    if not isinstance(value, dict) or set(value) - {"selector", "frames"}:
        raise ValueError("A target requires a selector and optional frame selectors")
    frames = value.get("frames", [])
    if not isinstance(frames, list) or len(frames) > 3:
        raise ValueError("At most three nested frame selectors are supported")
    return {"selector": selector(value.get("selector")), "frames": [selector(frame) for frame in frames]}


def validate(value):
    if not isinstance(value, dict) or set(value) - {"steps", "connected", "disconnected", "classroom_hosts"}:
        raise ValueError("Workflow fields are steps, connected, disconnected and classroom_hosts")
    raw_steps = value.get("steps", [])
    if not isinstance(raw_steps, list) or len(raw_steps) > 40:
        raise ValueError("A workflow supports up to 40 steps")
    steps = []
    for step in raw_steps:
        if not isinstance(step, dict) or set(step) - {"action", "target", "option"}:
            raise ValueError("Invalid workflow step")
        action = step.get("action")
        if action not in ("click", "wait", "select", "tab"):
            raise ValueError("Unknown workflow action")
        item = {"action": action}
        if action != "tab":
            item["target"] = target(step.get("target"))
        if action == "select":
            item["option"] = selector(step.get("option"))
        steps.append(item)
    hosts = value.get("classroom_hosts", [])
    if not isinstance(hosts, list) or len(hosts) > 8 or any(
        not isinstance(name, str) or name == ACCOUNTS or not re.fullmatch(r"[a-z0-9.-]+", name)
        for name in hosts
    ):
        raise ValueError("Enter the exact observed classroom hostnames")
    return {"steps": steps, "connected": target(value.get("connected")),
            "disconnected": target(value["disconnected"]) if value.get("disconnected") else None,
            "classroom_hosts": hosts}


def locate(page, spec):
    scope = page
    for frame in spec.get("frames", []):
        scope = scope.frame_locator(frame)
    return scope.locator(spec["selector"])


def allowed(page, hosts):
    return urlsplit(page.url).scheme == "https" and host(page.url) in hosts


def visible(page, spec):
    locator = locate(page, spec)
    return locator.count() == 1 and locator.is_visible()


def replay(page, workflow, platform, cancelled=lambda: False):
    hosts = {platform, *workflow["classroom_hosts"]}
    known = set(page.context.pages)
    pending = []
    listener = pending.append
    page.context.on("page", listener)
    try:
        for step in workflow["steps"]:
            if cancelled():
                return page
            if step["action"] == "tab":
                for _ in range(35):
                    candidates = [item for item in pending if item not in known and not item.is_closed()]
                    if len(candidates) == 1 and allowed(candidates[0], hosts):
                        page = candidates[0]
                        known.add(page)
                        break
                    if len(candidates) > 1:
                        raise ManualIntervention("Multiple classroom tabs opened")
                    page.wait_for_timeout(200)
                else:
                    raise BrowserTimeout("Expected classroom tab did not open")
                continue
            if not allowed(page, hosts):
                raise ManualIntervention("Workflow reached a different host from the reviewed configuration")
            element = locate(page, step["target"])
            if step["action"] == "wait":
                element.wait_for(state="visible")
            elif step["action"] == "click":
                element.click()
            else:
                element.select_option(label=step["option"])
        return page
    finally:
        page.context.remove_listener("page", listener)


def connected(page, workflow, platform):
    return (not page.is_closed() and allowed(page, {platform, *workflow["classroom_hosts"]})
            and visible(page, workflow["connected"])
            and not (workflow["disconnected"] and visible(page, workflow["disconnected"])))


# Only collect stable IDs and selected labels. Input values, URLs, form interactions
# and clicks on AUT's sign-in domain are excluded before they reach Python.
RECORDER_JS = """() => {
    if (window.__autopilotRecorder) return;
    window.__autopilotRecorder = true;
    function send(event, action) {
        const e = event.target.closest(action === 'select' ? 'select[id]' :
            'button[id], a[id], [role="button"][id]');
        if (!event.isTrusted || !e || e.closest('form') ||
            !/^[a-zA-Z][a-zA-Z_-]{1,60}$/.test(e.id)) return;
        if (/password|captcha|attendance|quiz|camera|microphone/i.test(e.id)) return;
        const step = {action, target: {selector: '#' + e.id, frames: []}};
        if (action === 'select') step.option = e.selectedOptions[0]?.label || '';
        window.__autopilotStep(step).catch(() => {});
    }
    window.addEventListener('click', e => send(e, 'click'), true);
    window.addEventListener('change', e => send(e, 'select'), true);
}"""


def record(context, url, hosts, seconds, finished=lambda: False):
    from time import monotonic

    steps, seen = [], set()
    active = None

    def capture(source, raw):
        nonlocal active
        page, frame = source["page"], source["frame"]
        if not allowed(page, hosts) or urlsplit(frame.url).scheme != "https" or host(frame.url) not in hosts:
            return
        if len(steps) >= 38 or not isinstance(raw, dict):
            return
        try:
            if raw["action"] not in ("click", "select"):
                return
            spec = target(raw["target"])
            if not re.fullmatch(r"#[a-zA-Z][a-zA-Z_-]{1,60}", spec["selector"]):
                return
            frames = []
            while frame.parent_frame and len(frames) < 3:
                element = frame.frame_element()
                frame_id = element.get_attribute("id")
                if not frame_id or not re.fullmatch(r"[a-zA-Z][a-zA-Z_-]{1,60}", frame_id):
                    return
                frames.insert(0, f"iframe#{frame_id}")
                frame = frame.parent_frame
            if frame.parent_frame:
                return
            spec["frames"] = frames
            step = {"action": raw["action"], "target": spec}
            if raw["action"] == "select":
                step["option"] = selector(raw["option"])
        except (ValueError, KeyError):
            return
        if active is not None and active != page:
            if page in seen:
                return
            steps.append({"action": "tab"})
        active = page
        seen.add(page)
        steps.append(step)

    context.expose_binding("__autopilotStep", capture)
    context.add_init_script(
        f"if ({list(sorted(hosts))!r}.includes(location.hostname)) ({RECORDER_JS})();"
    )
    active = context.pages[0] if context.pages else context.new_page()
    seen.add(active)
    active.goto(url, wait_until="domcontentloaded")
    deadline = monotonic() + seconds
    while context.pages and monotonic() < deadline and not finished():
        context.pages[-1].wait_for_timeout(250)
    return steps
