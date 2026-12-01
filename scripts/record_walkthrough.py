"""Records a narrated-style screen walkthrough of the whole app (captions + visible cursor) with Playwright.

Runs the real app locally in simulation mode (no real email, nothing written to production).
Usage:  python scripts/record_walkthrough.py [outdir]
Outputs: walkthrough.mp4 (silent, with captions) and narration-script.md (what to say, with timestamps).
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "walkthrough"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from conftest import make_xlsx  # noqa: E402

W, H = 1280, 720
GUESTS = [("G001", "Neha Joshi", "neha.joshi@example.com", "Yes"), ("G002", "Rahul Mehta", "rahul.mehta@example.com", "No"),
          ("G003", "Priya Nair", "priya.nair@example.com", "No"), ("G004", "Arjun Kapoor", "arjun.kapoor@example.com", "Yes"),
          ("G005", "Sneha Rao", "sneha.rao@example.com", "No"), ("G006", "Vikram Shah", "vikram.shah@example.com", "No"),
          ("G007", "Ananya Iyer", "ananya.iyer@example.com", "No"), ("G008", "Karan Desai", "karan.desai@example.com", "No")]

OVERLAY = r"""
(() => {
  if (window.__ov) return; window.__ov = true;
  let last = ['', ''], apply = null;
  window.__cap = (n, t) => { last = [n, t]; if (apply) apply(); };
  const init = () => {
  const css = document.createElement('style');
  css.textContent = `
   #cap{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);max-width:1040px;z-index:2147483000;pointer-events:none;
     background:rgba(27,22,19,.94);color:#efe6d8;font:500 21px/1.35 'Inter Tight',system-ui,sans-serif;letter-spacing:-.01em;
     padding:13px 24px;border-left:5px solid #f26a2c;box-shadow:0 10px 30px rgba(0,0,0,.35);transition:opacity .25s}
   #cap small{display:block;font:500 12px 'JetBrains Mono',monospace;color:#ffb36b;letter-spacing:.1em;margin-bottom:3px}
   #cur{position:fixed;left:0;top:0;width:22px;height:22px;margin:-11px;border-radius:50%;z-index:2147483001;pointer-events:none;
     background:rgba(255,196,80,.9);border:2px solid #fff;box-shadow:0 0 0 6px rgba(255,196,80,.3),0 2px 10px rgba(0,0,0,.4)}
   #cur.click{transform:scale(.7);transition:transform .12s}`;
  document.head.appendChild(css);
  const cap = document.createElement('div'); cap.id = 'cap'; cap.style.opacity = 0; document.body.appendChild(cap);
  const cur = document.createElement('div'); cur.id = 'cur'; document.body.appendChild(cur);
  apply = () => { cap.innerHTML = last[1] ? `<small>${last[0]}</small>${last[1]}` : ''; cap.style.opacity = last[1] ? 1 : 0; };
  apply();
  addEventListener('mousemove', e => { cur.style.transform = `translate(${e.clientX}px,${e.clientY}px)`; }, true);
  addEventListener('mousedown', () => cur.classList.add('click'), true);
  addEventListener('mouseup', () => cur.classList.remove('click'), true);
  };
  if (document.readyState === 'loading') addEventListener('DOMContentLoaded', init); else init();
})();
"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT)
    tmp = tempfile.mkdtemp()
    bad = os.path.join(tmp, "bad.xlsx")
    good = os.path.join(tmp, "guests.xlsx")
    open(bad, "wb").write(make_xlsx(guests=[("G001", "Neha Joshi", "neha.joshi@example", "Yes"), ("G001", "", "x@example.com", "No")],
                                    event=["EV-DEMO", "Annual Client Dinner", 0, "", 10, 40]))
    open(good, "wb").write(make_xlsx(guests=GUESTS, event=["EV-DEMO", "Annual Client Dinner", 6, "host@example.com", 10, 40]))

    port = free_port()
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{tmp}/demo.db", EMAIL_PROVIDER="mock", LLM_PROVIDER="rules", LIVE_EMAIL_ENABLED="false")
    for k in ("LIVE_PROVIDER", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN"):
        env.pop(k, None)
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "bb.api:app", "--port", str(port), "--log-level", "warning"], cwd=ROOT, env=env)
    for _ in range(80):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.25)
    url = f"http://127.0.0.1:{port}"

    scenes = []                      # (start_seconds, title, narration)
    t0 = [0.0]

    def scene(page, n, title, say):
        scenes.append((time.time() - t0[0], n, title, say))
        page.evaluate("([n, t]) => window.__cap(n, t)", [f"STEP {n}", title])

    def pause(page, ms):
        page.wait_for_timeout(ms)

    def go(page, loc, ms=350):
        box = loc.bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=22)
        page.wait_for_timeout(ms)

    def click(page, loc):
        go(page, loc)
        loc.click()

    def type_into(page, text):
        page.click("#simBody")
        page.keyboard.type(text, delay=38)

    exe = "/opt/pw-browsers/chromium" if os.path.exists("/opt/pw-browsers/chromium") else None
    args = ["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
            "--autoplay-policy=no-user-gesture-required"]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=exe, args=args) if exe else pw.chromium.launch(args=args)
        ctx = browser.new_context(viewport={"width": W, "height": H}, record_video_dir=tmp, record_video_size={"width": W, "height": H})
        ctx.add_init_script(OVERLAY)
        page = ctx.new_page()
        t0[0] = time.time()
        page.goto(url)
        page.wait_for_function("window.__home && window.__home.state().still", timeout=60000)
        page.mouse.move(640, 400)

        scene(page, 1, "Basil & Brass — upload a guest list, get a reliable headcount. The hand follows the cursor.",
              "This is Basil & Brass, an RSVP automation tool for event hosts. The host uploads a guest list and gets a reliable headcount and dietary summary, without chasing a single guest. The 3D hand turns to face my cursor.")
        page.wait_for_function("window.__home.state().cached > 20", timeout=60000)
        for x in (60, 1220, 640):
            page.mouse.move(x, 420, steps=45)
            pause(page, 1300)
        page.mouse.wheel(0, 900)
        pause(page, 2200)
        scene(page, 2, "About section — the stats are real totals from the database, not made-up numbers.",
              "Further down, the About section counts up real totals from the database: events, guests invited and seats confirmed.")
        pause(page, 3500)
        page.mouse.wheel(0, -2500)
        pause(page, 1200)

        scene(page, 3, "Step 1 — The host uploads the Excel template (Guests sheet + Event sheet).",
              "Step one. The host clicks Get started and uploads the Excel template. It has a Guests sheet and an Event sheet with capacity, host email, reminder gap and RSVP window.")
        click(page, page.get_by_role("link", name="Get started"))
        page.wait_for_selector("#file")
        pause(page, 1500)

        scene(page, 4, "A bad file is rejected with exact errors — and nothing is sent to any guest.",
              "First, a broken file: invalid email, duplicate guest ID, missing name, zero capacity, missing host email. The app lists every problem with sheet, row and column, and sends nothing to guests.")
        page.set_input_files("#file", bad)
        page.get_by_text("This file cannot be used").wait_for()
        pause(page, 5500)

        scene(page, 5, "A valid file shows a preview — event details and the guest list — before anything is sent.",
              "Now the corrected file. The app shows the event details and the full guest list for review. Capacity is only six seats, so waitlisting will matter. I confirm to start.")
        page.set_input_files("#file", good)
        page.get_by_text("File is valid.").wait_for()
        pause(page, 4500)
        click(page, page.get_by_role("button", name="Confirm & start (simulation)"))
        page.get_by_role("heading", name="Annual Client Dinner").wait_for()
        pause(page, 2500)

        scene(page, 6, "Every guest gets one personalised invitation (simulated here — clearly labelled, never faked as sent).",
              "Every guest receives one personalised invitation, subject starting with the event ID. In this demo email is simulated, and the system labels it as simulated, never as sent.")
        pause(page, 4000)

        scene(page, 7, "Guests reply in their own words. AI reads each reply; deterministic rules decide the outcome.",
              "Now guests reply in their own words. The AI only reads the language. Business rules decide what happens. Neha is a VIP bringing her wife, both vegetarian.")
        replies = [("G001", "Yes! Bringing my wife, we are both vegetarian."), ("G002", "Yes, count me in. No dairy please."),
                   ("G003", "Maybe, let me check my calendar."), ("G005", "Yes, I'll bring two colleagues. One has a peanut allergy."),
                   ("G006", "Yes, I'll be there!"), ("G007", "Sorry, I can't make it."), ("G008", "Please don't email me again.")]
        notes = {"G003": "A 'maybe' gets exactly one clarification email.", "G006": "The venue is full, so the whole party is waitlisted.",
                 "G008": "Do-not-contact: this guest is never emailed again."}
        for code, text in replies:
            if code in notes:
                scene(page, 7, notes[code], notes[code])
            click(page, page.locator("#simGuest"))
            page.select_option("#simGuest", code)
            type_into(page, text)
            pause(page, 500)
            click(page, page.get_by_role("button", name="Send simulated reply"))
            pause(page, 1800)

        scene(page, 8, "Guest table: status, plus-ones, dietary needs, last reply, last email — all from the database.",
              "The guest table shows each person's status, plus-ones, dietary requirements, their last reply and last email. Priya, who said maybe, has a clarification pending. Vikram is waitlisted. Karan will not be contacted again.")
        click(page, page.locator("#view .tabs a", has_text="Guests"))
        pause(page, 4500)
        click(page, page.locator("tr", has_text="G001"))
        pause(page, 1200)
        scene(page, 8, "Click a guest to see exactly what the AI extracted from their email, and why.",
              "Clicking a guest shows exactly what the AI extracted from their email, with confidence, and what the rules did with it. Everything is audited.")
        pause(page, 4500)
        page.keyboard.press("Escape")

        scene(page, 9, "Email activity: invitations, clarification, replies — every message is logged.",
              "Email activity logs every message: invitations, the one clarification, and the guests' replies.")
        click(page, page.locator("#view .tabs a", has_text="Email activity"))
        pause(page, 4500)

        scene(page, 10, "Time passes: reminders go to non-responders — maximum two — then the window closes.",
              "Now time passes. In simulation I can advance the clock. Guests who have not replied get reminders, never more than two. Then the RSVP window closes.")
        click(page, page.locator("#view .tabs a", has_text="Overview"))
        pause(page, 1500)
        click(page, page.get_by_role("button", name="+15 min"))
        pause(page, 4000)
        click(page, page.get_by_role("button", name="Jump to window close"))
        page.get_by_text("COMPLETED").first.wait_for(timeout=60000)
        pause(page, 2500)

        scene(page, 11, "The window closed: the VIP who never replied triggers an ESCALATION to the host, and is not counted.",
              "The window has closed. Arjun is a VIP who never replied, so the host gets an escalation email straight away, and he is not counted in the headcount.")
        click(page, page.locator("#view .tabs a", has_text="Email activity"))
        pause(page, 4500)

        scene(page, 12, "Final report — one line per guest, total headcount, dietary counts — built from the database.",
              "Finally, the host receives one final email. One line per guest with status and party size, the total headcount including plus-ones, and dietary counts for confirmed guests only. Capacity was never exceeded.")
        click(page, page.locator("#view .tabs a", has_text="Final report"))
        pause(page, 3500)
        page.mouse.wheel(0, 650)
        pause(page, 3500)
        page.mouse.wheel(0, 700)
        pause(page, 4500)
        page.mouse.wheel(0, -1500)
        pause(page, 800)
        with page.expect_download():
            click(page, page.get_by_role("link", name="Download CSV"))
        pause(page, 2000)

        scene(page, 13, "Audit log: who was invited, what was sent, what the AI extracted, why someone was waitlisted.",
              "The audit log records every decision: who was invited, what was sent, what the AI extracted, and why someone was waitlisted or escalated.")
        click(page, page.locator("#view .tabs a", has_text="Audit log"))
        pause(page, 4500)

        scene(page, 14, "Dashboard — all events, guests, confirmed attendance, and events needing attention.",
              "The dashboard summarises all events, guests, confirmed attendance, pending responses, waitlisted guests and anything needing attention.")
        click(page, page.get_by_role("link", name="Dashboard"))
        pause(page, 5000)

        scene(page, 15, "Also built: real Gmail sending (OAuth, opt-in per event) with guards; 140+ automated tests; deployed on Vercel + Neon Postgres.",
              "Beyond the demo: real email through the Gmail API with OAuth, opt-in per event with an access code and send caps. Over a hundred and forty automated tests, including concurrency and outage cases, and it is deployed on Vercel with a Neon Postgres database. Thank you.")
        pause(page, 6500)
        page.evaluate("() => window.__cap('', '')")
        pause(page, 800)
        ctx.close()
        vid = page.video.path()
        browser.close()
    srv.terminate()
    srv.wait(10)

    webm = os.path.join(OUT, "walkthrough.webm")
    shutil.copy(vid, webm)
    mp4 = os.path.join(OUT, "walkthrough.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", webm, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "24", "-preset", "medium",
                    "-movflags", "+faststart", "-r", "30", mp4], check=True)
    os.remove(webm)

    def ts(s):
        return f"{int(s // 60)}:{int(s % 60):02d}"
    with open(os.path.join(OUT, "narration-script.md"), "w") as f:
        f.write("# Narration script (record this in YOUR OWN voice over walkthrough.mp4)\n\n"
                "The rubric asks for a demo \"explained in your own voice\". The video has on-screen captions; read the lines below, "
                "roughly at these times. Speak naturally, in your own words if you prefer.\n\n")
        last = None
        for start, n, title, say in scenes:
            f.write(f"**[{ts(start)}] Step {n}** — {say}\n\n")
    print("done", mp4, "scenes:", len(scenes))


if __name__ == "__main__":
    main()
