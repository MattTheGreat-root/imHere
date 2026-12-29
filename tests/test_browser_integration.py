"""Exercise the AUT handoff and Behestan popup in installed Chrome with synthetic pages."""
from playwright.sync_api import Error as BrowserError, sync_playwright
import pytest

from autopilot.adapters import StudentPortal
from autopilot.browser import ACCOUNTS, PORTAL, PORTAL_SSO


def test_portal_sso_and_report_popup(tmp_path):
    class Vault:
        def get(self, name):
            return {"university_username": "synthetic-user", "university_password": "synthetic-password"}[name]

    def serve(route):
        from urllib.parse import urlsplit

        address = urlsplit(route.request.url)
        if address.hostname == ACCOUNTS:
            if route.request.method == "POST":
                route.fulfill(status=200, content_type="text/html",
                              body=f'<script>location.href="https://{PORTAL}/dashboard"</script>')
                return
            body = """<form id="fm1" action="login" method="post"><input id="username">
                <input id="password" type="password"><input name="submit" type="submit"></form>"""
        elif address.path == "/dashboard":
            body = """<main id="dashboard"><button id="generate" onclick="
                const report = window.open('about:blank');
                report.document.body.innerHTML = document.getElementById('sample').innerHTML;
                ">Generate</button></main>
                <template id="sample">
                <h1 id="np-id-1Table1_7">برنامه هفتگی دانشجو در نیمسال نمونه</h1>
                <table><tr><td>روز/ساعت</td></tr><tr><td>شنبه</td>
                <td title="نام درس : درس ساختگی شماره درس : ۵۷ گروه : ۰۱ ساعت : ۱۱:۱۵-۰۹:۴۵">درس</td>
                </tr></table></template>"""
        elif address.hostname == PORTAL:
            body = f'<form action="https://{ACCOUNTS}/cas/login"><button>{PORTAL_SSO}</button></form>'
        else:
            route.abort()
            return
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)

    with sync_playwright() as playwright:
        try:
            context = playwright.chromium.launch_persistent_context(
                str(tmp_path / "fake-profile"), channel="chrome", headless=True,
            )
        except BrowserError as error:
            if "Distribution 'chrome' is not found" in str(error):
                pytest.skip("Installed Google Chrome is required for this integration test")
            raise
        with context:
            context.set_default_timeout(5000)
            context.route("**/*", serve)
            rules = {
                "layout": "behestan", "ready": {"selector": "#dashboard"},
                "report_popup": {"selector": "#generate"},
            }
            [meeting] = StudentPortal(Vault(), rules).discover(context.new_page())
            assert (meeting.code, meeting.start, meeting.end) == ("57", "09:45", "11:15")
