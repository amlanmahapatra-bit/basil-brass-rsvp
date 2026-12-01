"""Browser end-to-end: real server, real SQLite file, real UI. Run: pytest -m e2e tests/e2e"""
import os
import socket
import subprocess
import sys
import tempfile
import time
import pytest

pytest.importorskip("playwright")
from playwright.sync_api import sync_playwright, expect   # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
SAMPLE = os.path.join(ROOT, "samples", "BasilBrass_Input_Template.xlsx")
SHOTS = os.path.join(ROOT, "e2e-artifacts")
pytestmark = pytest.mark.e2e


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server():
    port = free_port()
    d = tempfile.mkdtemp()
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{d}/e2e.db", EMAIL_PROVIDER="mock", LLM_PROVIDER="rules", LAZY_TICK="true")
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "bb.api:app", "--port", str(port), "--log-level", "warning"], cwd=ROOT, env=env)
    for _ in range(60):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.25)
    yield f"http://127.0.0.1:{port}", d
    p.terminate()
    p.wait(10)


def make_bad(path):
    sys.path.insert(0, os.path.join(ROOT, "tests"))
    from conftest import make_xlsx
    open(path, "wb").write(make_xlsx(guests=[("G001", "A", "nope", "No")], event=["EV-02", "Bad", 0, "host@example.com", 5, 20]))


def make_multi(path):
    sys.path.insert(0, os.path.join(ROOT, "tests"))
    from conftest import make_xlsx
    g = [("G001", "Asha Rao", "asha@example.com", "No"), ("G002", "Ben Dsouza", "ben@example.com", "No"), ("G003", "Chitra Iyer", "chitra@example.com", "No"),
         ("G004", "Dev Malhotra", "dev@example.com", "Yes"), ("G005", "Esha Kulkarni", "esha@example.com", "No")]
    open(path, "wb").write(make_xlsx(guests=g, event=["EV-03", "Founders Offsite", 4, "host@example.com", 10, 30]))


def test_full_user_journey(server):
    url, d = server
    bad, multi = os.path.join(d, "bad.xlsx"), os.path.join(d, "multi.xlsx")
    make_bad(bad); make_multi(multi)
    errors = []
    with sync_playwright() as pw:
        exe = os.environ.get("CHROMIUM_PATH") or ("/opt/pw-browsers/chromium" if os.path.exists("/opt/pw-browsers/chromium") else None)
        b = pw.chromium.launch(executable_path=exe, args=["--no-sandbox"]) if exe else pw.chromium.launch()
        page = b.new_page(viewport={"width": 1360, "height": 900}, device_scale_factor=1, color_scheme=os.environ.get("E2E_SCHEME", "light"))
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        page.goto(url)
        expect(page.get_by_role("heading", name="Dashboard")).to_be_visible()          # opens with no login wall
        expect(page.get_by_text("Simulation mode").first).to_be_visible()
        page.screenshot(path=f"{SHOTS}/01-dashboard-empty.png")

        # invalid file -> exact errors, nothing created
        page.goto(url + "/#/create")
        page.set_input_files("#file", bad)
        expect(page.get_by_text("This file cannot be used")).to_be_visible()
        expect(page.get_by_text("is not a valid email address")).to_be_visible()
        expect(page.get_by_text("Venue capacity")).to_be_visible()
        page.screenshot(path=f"{SHOTS}/02-validation-errors.png")

        # valid file (the supplied template) -> preview -> confirm
        page.set_input_files("#file", SAMPLE)
        expect(page.get_by_text("File is valid.")).to_be_visible()
        expect(page.get_by_text("neha.joshi@example.com")).to_be_visible()
        page.get_by_role("button", name="Confirm & start (simulation)").click()
        expect(page.get_by_role("heading", name="Annual Client Dinner")).to_be_visible()
        expect(page.get_by_text("Venue capacity", exact=True)).to_be_visible()

        # multi-guest event with capacity pressure
        page.goto(url + "/#/create")
        page.set_input_files("#file", multi)
        page.get_by_role("button", name="Confirm & start (simulation)").click()
        expect(page.get_by_role("heading", name="Founders Offsite")).to_be_visible()
        for code, text in [("G001", "Yes, bringing my wife and son. We're all vegetarian."), ("G002", "Yes, count me in. No dairy please."),
                           ("G003", "Maybe, I'll let you know"), ("G005", "Sorry, I can't make it.")]:
            page.select_option("#simGuest", code)
            page.fill("#simBody", text)
            page.get_by_role("button", name="Send simulated reply").click()
            page.wait_for_timeout(500)
        page.screenshot(path=f"{SHOTS}/03-overview.png", full_page=True)

        page.get_by_role("link", name="Guests").click()
        row = page.locator("tr", has_text="G001")
        expect(row.get_by_text("ATTENDING")).to_be_visible()
        page.fill("#q", "Chitra")
        expect(page.locator("tbody tr")).to_have_count(1)
        expect(page.get_by_text("CLARIFICATION PENDING")).to_be_visible()
        page.fill("#q", "")
        page.screenshot(path=f"{SHOTS}/04-guests.png")
        page.locator("tr", has_text="G001").click()
        expect(page.get_by_text("What the AI extracted")).to_be_visible()
        page.screenshot(path=f"{SHOTS}/05-guest-detail.png")
        page.keyboard.press("Escape")

        page.get_by_role("link", name="Email activity").click()
        expect(page.get_by_text("Please confirm your attendance").first).to_be_visible()
        page.screenshot(path=f"{SHOTS}/06-emails.png")

        page.get_by_role("link", name="Overview").click()
        page.get_by_role("button", name="Jump to window close").click()
        expect(page.get_by_text("COMPLETED").first).to_be_visible(timeout=30000)
        page.get_by_role("link", name="Final report").click()
        expect(page.get_by_text("Final.", exact=False).first).to_be_visible()
        expect(page.get_by_text("Email sent to the host")).to_be_visible()
        txt = page.locator("#view pre.mail").inner_text()
        assert "G001 | ATTENDING | 3" in txt and "G002 | ATTENDING | 1" in txt and "G005 | DECLINED | 0" in txt
        assert "G004 | NO_REPLY | 0" in txt and "ESCALATION" not in page.title()
        assert "Vegetarian: 3" in txt and "Dairy-free: 1" in txt
        page.screenshot(path=f"{SHOTS}/07-final-report.png", full_page=True)
        with page.expect_download() as dl:
            page.get_by_role("link", name="Download CSV").click()
        assert "G001,Asha Rao" in open(dl.value.path()).read()

        page.get_by_role("link", name="Audit log").click()
        expect(page.get_by_text("EVENT_FINALIZED")).to_be_visible()
        page.goto(url + "/#/")
        expect(page.get_by_role("heading", name="Requiring attention")).to_be_visible()
        expect(page.get_by_text("VIP escalation").first).to_be_visible()
        page.screenshot(path=f"{SHOTS}/08-dashboard.png", full_page=True)

        page.set_viewport_size({"width": 390, "height": 800})
        page.goto(url + "/#/e/EV-03/guests")
        page.wait_for_timeout(600)
        page.screenshot(path=f"{SHOTS}/09-mobile-guests.png")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")
        b.close()
    assert not [e for e in errors if "favicon" not in e and "status of 422" not in e], errors
