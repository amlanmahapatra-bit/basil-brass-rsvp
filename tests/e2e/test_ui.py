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


def _browser(pw):
    exe = os.environ.get("CHROMIUM_PATH") or ("/opt/pw-browsers/chromium" if os.path.exists("/opt/pw-browsers/chromium") else None)
    args = ["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--autoplay-policy=no-user-gesture-required"]
    return pw.chromium.launch(executable_path=exe, args=args) if exe else pw.chromium.launch(args=args)


def test_full_user_journey(server):
    url, d = server
    bad, multi = os.path.join(d, "bad.xlsx"), os.path.join(d, "multi.xlsx")
    make_bad(bad); make_multi(multi)
    errors = []
    with sync_playwright() as pw:
        b = _browser(pw)
        page = b.new_page(viewport={"width": 1360, "height": 900}, device_scale_factor=1)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        page.goto(url)
        expect(page.get_by_role("heading", name="Smarter RSVP Management")).to_be_visible()   # opens with no login wall
        page.screenshot(path=f"{SHOTS}/00-home.png")
        page.goto(url + "/#/events")
        expect(page.get_by_role("heading", name="Dashboard")).to_be_visible()
        expect(page.get_by_text("no real email is sent").first).to_be_visible()
        page.screenshot(path=f"{SHOTS}/01-dashboard-empty.png")

        # invalid file -> exact errors, nothing created
        page.goto(url + "/#/create")
        page.set_input_files("#file", bad)
        expect(page.get_by_text("This file cannot be used")).to_be_visible()
        expect(page.get_by_text("is not a valid email address")).to_be_visible()
        page.screenshot(path=f"{SHOTS}/02-validation-errors.png")

        # valid file (the supplied template) -> preview -> confirm
        page.set_input_files("#file", SAMPLE)
        expect(page.get_by_text("File is valid.")).to_be_visible()
        expect(page.get_by_text("neha.joshi@example.com")).to_be_visible()
        page.get_by_role("button", name="Confirm & start (simulation)").click()
        expect(page.get_by_role("heading", name="Annual Client Dinner")).to_be_visible()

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

        page.locator("#view .tabs a", has_text="Guests").click()
        expect(page.locator("tr", has_text="G001").get_by_text("ATTENDING")).to_be_visible()
        page.fill("#q", "Chitra")
        expect(page.locator("tbody tr")).to_have_count(1)
        expect(page.get_by_text("CLARIFICATION PENDING")).to_be_visible()
        page.fill("#q", "")
        page.screenshot(path=f"{SHOTS}/04-guests.png")
        page.locator("tr", has_text="G001").click()
        expect(page.get_by_text("What the AI extracted")).to_be_visible()
        page.screenshot(path=f"{SHOTS}/05-guest-detail.png")
        page.keyboard.press("Escape")

        page.locator("#view .tabs a", has_text="Email activity").click()
        expect(page.get_by_text("Please confirm your attendance").first).to_be_visible()
        page.screenshot(path=f"{SHOTS}/06-emails.png")

        page.locator("#view .tabs a", has_text="Overview").click()
        page.get_by_role("button", name="Jump to window close").click()
        expect(page.get_by_text("COMPLETED").first).to_be_visible(timeout=30000)
        # the nav menu reaches the report of the event we were just looking at
        page.click("#menuBtn")
        page.locator("#menu a", has_text="Final report").click()
        expect(page.get_by_text("Final.", exact=False).first).to_be_visible()
        expect(page.get_by_text("Email sent to the host")).to_be_visible()
        txt = page.locator("#view pre.mail").inner_text()
        assert "G001 | ATTENDING | 3" in txt and "G002 | ATTENDING | 1" in txt and "G005 | DECLINED | 0" in txt
        assert "G004 | NO_REPLY | 0" in txt and "Vegetarian: 3" in txt and "Dairy-free: 1" in txt
        page.screenshot(path=f"{SHOTS}/07-final-report.png", full_page=True)
        with page.expect_download() as dl:
            page.get_by_role("link", name="Download CSV").click()
        assert "G001,Asha Rao" in open(dl.value.path()).read()
        page.locator("#view .tabs a", has_text="Audit log").click()
        expect(page.get_by_text("EVENT_FINALIZED")).to_be_visible()
        page.get_by_role("link", name="Dashboard").click()
        expect(page.get_by_role("heading", name="Requiring attention")).to_be_visible()
        expect(page.get_by_text("VIP escalation").first).to_be_visible()
        page.screenshot(path=f"{SHOTS}/08-dashboard.png", full_page=True)

        # home shows REAL numbers from the database (2 events, 6 guests, 4 seats confirmed)
        page.goto(url + "/#/")
        page.wait_for_function("window.__home && window.__home.state().still", timeout=30000)
        page.locator("#stats").scroll_into_view_if_needed()
        page.wait_for_function("document.querySelector('[data-count=events]').textContent === '2' && document.querySelector('[data-count=guests]').textContent === '6' && document.querySelector('[data-count=headcount]').textContent === '4'", timeout=10000)

        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(url + "/#/e/EV-03/guests")
        page.wait_for_timeout(900)
        page.screenshot(path=f"{SHOTS}/09-mobile-guests.png")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")
        b.close()
    assert not [e for e in errors if "favicon" not in e and "status of 422" not in e], errors


def test_hero_hand_renders_and_turns_with_the_cursor(server):
    url, _ = server
    errors = []
    with sync_playwright() as pw:
        b = _browser(pw)
        page = b.new_page(viewport={"width": 1432, "height": 860})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.wait_for_function("window.__home && window.__home.state().still", timeout=30000)
        st = page.evaluate("window.__home.state()")
        assert st["gl"] and not st["mode"].startswith("unavailable"), st
        assert page.evaluate("window.__home.canvasHasPixels()") > 200                  # the keyed hand is drawn (not blank)
        # the clip is cached frame by frame so any pose can be shown instantly
        page.wait_for_function("window.__home.state().ended", timeout=40000)
        st = page.evaluate("window.__home.state()")
        assert st["cached"] >= 40 and st["mode"] == "cached", st
        # cursor at the far left -> first frame; middle -> face-on (36%); far right -> last frame
        poses = {}
        for name, x in (("left", 2), ("mid", 716), ("right", 1430)):
            page.mouse.move(x, 500, steps=6)
            page.wait_for_timeout(2600)
            poses[name] = page.evaluate("window.__home.state().pose")
        assert poses["left"] < 0.08 and abs(poses["mid"] - 0.36) < 0.06 and poses["right"] > 0.92, poses
        assert page.evaluate("window.__home.canvasHasPixels()") > 200
        # parallax: wires move WITH the cursor, the headline AGAINST it
        page.mouse.move(2, 500, steps=6); page.wait_for_timeout(1800)
        a = page.evaluate("[document.querySelector('#headline').style.transform, document.querySelector('#wires').style.transform]")
        page.mouse.move(1430, 500, steps=6); page.wait_for_timeout(1800)
        b2 = page.evaluate("[document.querySelector('#headline').style.transform, document.querySelector('#wires').style.transform]")
        assert a != b2
        px = lambda t: float(t.split("translate3d(")[1].split("px")[0])
        assert px(a[0]) > px(b2[0]) and px(a[1]) < px(b2[1])
        # idle drift: after the pointer leaves, the pose keeps moving by itself
        page.evaluate("document.dispatchEvent(new Event('mouseleave'))")
        p1 = page.evaluate("window.__home.state().pose"); page.wait_for_timeout(2500); p2 = page.evaluate("window.__home.state().pose")
        assert abs(p1 - p2) > 0.01 and page.evaluate("window.__home.state().idle")
        page.screenshot(path=f"{SHOTS}/10-hero.png")
        # layout from the spec: nav 4.7rem high, h1 two lines, hand canvas 42x56rem
        r = page.evaluate("(() => { const rem = parseFloat(getComputedStyle(document.documentElement).fontSize); const c = document.querySelector('#hand').getBoundingClientRect(); return {rem, w: c.width / rem, h: c.height / rem, logo: document.querySelector('.logobar').getBoundingClientRect().height / rem, bw: document.querySelector('.logobar').getBoundingClientRect().width / rem, hero: document.querySelector('#hero').getBoundingClientRect().height}; })()")
        assert abs(r["rem"] - 10) < 0.3 and abs(r["w"] - 42) < 1.5 and abs(r["h"] - 56) < 1.5 and abs(r["logo"] - 4.7) < 0.1 and abs(r["bw"] - 25) < 0.1, r
        b.close()
    assert not errors, errors


def test_menu_cards_and_about_section(server):
    url, _ = server
    with sync_playwright() as pw:
        b = _browser(pw)
        page = b.new_page(viewport={"width": 1432, "height": 860})
        page.goto(url)
        page.click("#menuBtn")
        assert page.get_attribute("#menuBtn", "aria-expanded") == "true"
        assert [t.split("\n")[0] for t in page.locator("#menu a").all_inner_texts()] == ["Dashboard", "Create event", "Email activity", "Final report"]
        page.keyboard.press("Escape")
        assert page.get_attribute("#menuBtn", "aria-expanded") == "false"
        # two finance-style cards fed by real data
        assert page.locator(".fcard").count() == 2
        page.wait_for_function("document.querySelector('#card1 [data-f=date]').textContent.length > 3")
        # "How it works" scrolls to About and does not break the router
        page.get_by_role("link", name="How it works").click()
        page.wait_for_timeout(1200)
        assert page.evaluate("document.getElementById('about').getBoundingClientRect().top") < 200
        assert page.evaluate("document.documentElement.classList.contains('route-app')") is False
        page.screenshot(path=f"{SHOTS}/11-about.png")
        # word-by-word reveal as the statement scrolls in
        page.evaluate("document.getElementById('statement').scrollIntoView({block:'start'})")
        page.mouse.wheel(0, 500); page.wait_for_timeout(800)
        on = page.evaluate("document.querySelectorAll('.sw.on').length"); total = page.evaluate("document.querySelectorAll('.sw').length")
        assert 0 < on <= total
        b.close()


def test_phone_layout_has_no_horizontal_scroll(server):
    url, _ = server
    with sync_playwright() as pw:
        b = _browser(pw)
        for w, h in [(320, 568), (390, 844), (768, 1024), (1024, 768), (1920, 1080), (2560, 1440)]:
            page = b.new_page(viewport={"width": w, "height": h})
            page.goto(url)
            page.wait_for_timeout(700)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), (w, h)
            page.screenshot(path=f"{SHOTS}/size-{w}x{h}.png", full_page=(w < 800))
            page.goto(url + "/#/events"); page.wait_for_timeout(400)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), (w, h, "app")
            page.close()
        b.close()


def test_reduced_motion_keeps_the_still_and_stops_animation(server):
    url, _ = server
    with sync_playwright() as pw:
        b = _browser(pw)
        page = b.new_page(viewport={"width": 1432, "height": 860}, reduced_motion="reduce")
        page.goto(url)
        page.wait_for_function("window.__home && window.__home.state().still", timeout=30000)
        st = page.evaluate("window.__home.state()")
        assert st["cached"] == 0 and st["mode"] == "still"                       # clip never loads; keyed still stays
        assert page.evaluate("window.__home.canvasHasPixels()") > 200
        assert page.evaluate("getComputedStyle(document.querySelector('#wires path.pulse')).display") == "none"
        assert page.evaluate("getComputedStyle(document.querySelector('.w')).transform") in ("none", "matrix(1, 0, 0, 1, 0, 0)")
        b.close()
