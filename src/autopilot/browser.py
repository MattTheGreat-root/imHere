"""A private persistent Chrome session and the verified public AUT sign-in form."""
from contextlib import contextmanager
import json
import os
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, TimeoutError as BrowserTimeout

ACCOUNTS = "accounts.aut.ac.ir"
CAS = f"https://{ACCOUNTS}/cas/login"
PORTAL = "portal.aut.ac.ir"
PORTAL_LOGIN = f"https://{PORTAL}/browser/fa/#/auth/login"
PORTAL_SSO = "ورود از درگاه سامانه یکپارچه"


class ManualIntervention(RuntimeError):
    pass


def host(url):
    return urlsplit(url).hostname


def trusted_url(url, expected, *, allow_query=False):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname != expected or parsed.username
            or parsed.password or parsed.port not in (None, 443)
            or (parsed.query and not allow_query) or len(url) > 450):
        raise ValueError("Enter a stable HTTPS URL for the selected AUT service")
    if not allow_query and ("?" in parsed.fragment or "=" in parsed.fragment):
        raise ValueError("Remove session or query parameters from the service URL")
    return url


@contextmanager
def exclusive(path):
    """OS locks are released automatically when the owning process exits."""
    with path.open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            lock = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            unlock = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            lock = lambda: fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            unlock = lambda: fcntl.flock(stream, fcntl.LOCK_UN)
        try:
            lock()
        except OSError:
            yield False
        else:
            try:
                yield True
            finally:
                unlock()


@contextmanager
def chrome(root):
    with exclusive(root / "chrome.lock") as acquired:
        if not acquired:
            raise ManualIntervention("The dedicated Chrome profile is in use")
        profile = root / "chrome-profile"
        preferences = profile / "Default" / "Preferences"
        if not preferences.exists():
            preferences.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            preferences.write_text(json.dumps({"profile": {"default_content_setting_values": {
                "media_stream_mic": 2, "media_stream_camera": 2,
            }}}), encoding="utf-8")
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                str(profile), channel="chrome", headless=False,
                accept_downloads=False,
                args=["--deny-permission-prompts", "--no-first-run", "--no-default-browser-check"],
                timeout=20_000,
            )
            context.set_default_timeout(6500)
            context.set_default_navigation_timeout(15_000)
            try:
                yield context
            finally:
                context.close()


def service_page(page, url):
    response = page.goto(url, wait_until="commit")
    if response is not None and response.status >= 400:
        raise ConnectionError(f"Service returned HTTP {response.status}")


def sign_in(page, secrets, expected_host, ready=None, original=None):
    """Submit only the observed CAS form. Confirm a redirect to an expected service."""
    expected_hosts = {expected_host} if isinstance(expected_host, str) else set(expected_host)
    if host(page.url) != ACCOUNTS and ready is not None:
        try:
            ready.wait_for(state="visible", timeout=3500)
        except BrowserTimeout:
            pass
        else:
            return
    if host(page.url) != ACCOUNTS:
        raise ManualIntervention("The service did not reach a recognized sign-in or signed-in state")
    parsed = urlsplit(page.url)
    if parsed.scheme != "https" or parsed.path != "/cas/login":
        raise ManualIntervention("AUT sign-in requires manual interaction")
    form = page.locator("form#fm1")
    username = form.locator("input#username")
    password = form.locator("input#password")
    submit = form.locator("input[type=submit][name=submit]")
    unexpected = form.locator(
        'input:not([type="hidden"]):not(#username):not(#password):not([type="submit"]), iframe'
    )
    action = form.get_attribute("action", timeout=2500) if form.count() == 1 else None
    if (action not in ("login", "/cas/login", CAS)
            or not all(field.count() == 1 and field.is_visible() for field in (username, password, submit))
            or unexpected.count() or page.locator('iframe[src*="captcha" i]').count()):
        raise ManualIntervention("AUT sign-in requires manual interaction")
    user, secret = secrets.get("university_username"), secrets.get("university_password")
    if not user or not secret:
        raise ManualIntervention("Save AUT credentials using the local Configuration page")
    username.fill(user)
    password.fill(secret)
    submit.click()
    try:
        for _ in range(45):
            if page.is_closed() and original is not None:
                page = original
            if host(page.url) in expected_hosts:
                break
            page.wait_for_timeout(200)
        else:
            raise BrowserTimeout("Expected service redirect")
        if ready is not None:
            ready.wait_for(state="visible", timeout=9000)
        return page
    except BrowserTimeout:
        raise ManualIntervention("AUT did not confirm sign-in. Check credentials or complete the sign-in prompt.") from None


def portal_entry(page):
    service_page(page, PORTAL_LOGIN)
    sso = page.get_by_role("button", name=PORTAL_SSO, exact=True)
    if sso.count() == 0:
        try:
            sso.wait_for(timeout=25000)
        except BrowserTimeout:
            if host(page.url) not in (PORTAL, ACCOUNTS):
                raise
            return page
    before = set(page.context.pages)
    sso.click()
    for _ in range(30):
        for candidate in page.context.pages:
            if (candidate == page or candidate not in before) and host(candidate.url) == ACCOUNTS:
                return candidate
        # Pump events for a redirect or popup. The bound is shared by both paths.
        page.wait_for_timeout(150)
    return next((candidate for candidate in page.context.pages if candidate not in before), page)
