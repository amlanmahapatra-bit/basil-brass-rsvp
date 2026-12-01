"""Records a ~1 minute narrated walkthrough of the whole app (captions + visible cursor + AI voice).

Runs the real app locally in simulation mode (no real email, nothing written to production).
Usage:  python scripts/record_walkthrough.py [outdir]
Outputs: walkthrough.mp4 (AI voice, with captions) and narration-script.md (the lines, with timestamps, so you can re-record them in your own voice).
Needs: ffmpeg, playwright (+chromium), gTTS (pip install gTTS) for the voice.
"""
import base64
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



SCENES = [
    (1, "Basil & Brass: upload a guest list, get a reliable headcount.",
     "Basil and Brass: upload a guest list, get a reliable headcount without chasing anyone."),
    (2, "Broken files are rejected with exact errors. A valid file shows a preview.",
     "Broken Excel files are rejected with exact errors. A valid file shows a preview."),
    (3, "One personalised invitation per guest; guests reply in their own words.",
     "Each guest gets a personalised invitation and replies in their own words."),
    (4, "AI reads each reply; business rules decide: plus-ones, VIP first, waitlist.",
     "AI reads the replies, rules decide: plus-ones take seats, VIPs go first, and a full venue means a waitlist."),
    (5, "Every guest's status, dietary needs and what the AI understood.",
     "Every guest's status, dietary needs, and what the AI understood."),
    (6, "Max two reminders. At the deadline a silent VIP alerts the host.",
     "Reminders chase non-responders, twice at most. A silent VIP alerts the host."),
    (7, "Final report: a line per guest, total headcount, dietary counts.",
     "One final email: a line per guest, total headcount, dietary counts."),
    (8, "Audited end to end. Real Gmail built in. 140+ tests. Live on Vercel.",
     "Fully audited, with real Gmail sending, over one hundred forty tests, live on Vercel. Thank you."),
]
REPLIES = [("G001", "Yes! Bringing my wife, we are both vegetarian."), ("G002", "Yes, count me in. No dairy please."), ("G003", "Maybe, let me check."),
           ("G005", "Yes, bringing two colleagues. One has a peanut allergy."), ("G006", "Yes, I'll be there!"),
           ("G008", "Please don't email me again.")]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def audio_len(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", path],
                         capture_output=True, text=True, check=True).stdout
    return float(out.strip())


def make_voice(tmp):
    from gtts import gTTS
    clips = []
    for n, _title, say in SCENES:
        raw, fast = os.path.join(tmp, f"v{n}_raw.mp3"), os.path.join(tmp, f"v{n}.mp3")
        gTTS(say, lang="en", tld="co.in").save(raw)                 # AI voice (Google TTS, Indian-English)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", raw, "-filter:a", "atempo=1.2", fast], check=True)
        clips.append((fast, audio_len(fast)))
    return clips


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT)
    tmp = tempfile.mkdtemp()
    voice = make_voice(tmp)
    print("voice seconds:", round(sum(d for _, d in voice), 1))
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
    starts = {}

    exe = "/opt/pw-browsers/chromium" if os.path.exists("/opt/pw-browsers/chromium") else None
    args = ["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
            "--autoplay-policy=no-user-gesture-required"]
    frames = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=exe, args=args) if exe else pw.chromium.launch(args=args)
        ctx = browser.new_context(viewport={"width": W, "height": H})
        ctx.add_init_script(OVERLAY)
        page = ctx.new_page()
        page.goto(url)
        page.wait_for_function("window.__home && window.__home.state().cached > 30", timeout=90000)   # hand ready before we record
        page.mouse.move(640, 420)
        cdp = ctx.new_cdp_session(page)

        def on_frame(params):
            frames.append((params["metadata"]["timestamp"], base64.b64decode(params["data"])))
            try:
                cdp.send("Page.screencastFrameAck", {"sessionId": params["sessionId"]})
            except Exception:       # noqa: BLE001
                pass
        cdp.on("Page.screencastFrame", on_frame)
        cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 85, "maxWidth": W, "maxHeight": H, "everyNthFrame": 1})

        def go(loc, steps=14, ms=150):
            box = loc.bounding_box()
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=steps)
            page.wait_for_timeout(ms)

        def click(loc):
            go(loc)
            loc.click()

        def begin(i):
            n, title, _say = SCENES[i]
            starts[n] = time.time()
            page.evaluate("([n, t]) => window.__cap(n, t)", [f"STEP {n} / {len(SCENES)}", title])

        def end(i, extra=0.35):
            left = voice[i][1] + extra - (time.time() - starts[SCENES[i][0]])
            if left > 0:
                page.wait_for_timeout(int(left * 1000))

        # 1 — hero
        begin(0)
        page.mouse.move(70, 420, steps=28); page.wait_for_timeout(300)
        page.mouse.move(1210, 420, steps=45); page.wait_for_timeout(200)
        page.mouse.move(640, 430, steps=20)
        end(0)
        # 2 — upload: bad file, then good file
        begin(1)
        click(page.get_by_role("link", name="Get started"))
        page.wait_for_selector("#file")
        page.set_input_files("#file", bad)
        page.get_by_text("This file cannot be used").wait_for()
        page.wait_for_timeout(2200)
        page.set_input_files("#file", good)
        page.get_by_text("File is valid.").wait_for()
        end(1)
        # 3 — confirm -> invitations
        begin(2)
        click(page.get_by_role("button", name="Confirm & start (simulation)"))
        page.get_by_role("heading", name="Annual Client Dinner").wait_for()
        end(2)
        # 4 — replies
        begin(3)
        for code, text in REPLIES:
            page.select_option("#simGuest", code)
            page.click("#simBody")
            page.keyboard.type(text, delay=7)
            click(page.get_by_role("button", name="Send simulated reply"))
            page.wait_for_timeout(750)
        end(3)
        # 5 — guest table + AI detail
        begin(4)
        click(page.locator("#view .tabs a", has_text="Guests"))
        page.wait_for_timeout(1300)
        click(page.locator("tr", has_text="G001"))
        page.wait_for_timeout(1700)
        page.keyboard.press("Escape")
        end(4)
        # 6 — reminders, window close, escalation
        begin(5)
        click(page.locator("#view .tabs a", has_text="Overview"))
        click(page.get_by_role("button", name="Jump to window close"))
        page.get_by_text("COMPLETED").first.wait_for(timeout=60000)
        click(page.locator("#view .tabs a", has_text="Email activity"))
        end(5)
        # 7 — final report
        begin(6)
        click(page.locator("#view .tabs a", has_text="Final report"))
        page.wait_for_timeout(1500)
        page.mouse.wheel(0, 900)
        page.wait_for_timeout(1700)
        page.mouse.wheel(0, 700)
        end(6)
        # 8 — audit + dashboard
        begin(7)
        page.mouse.wheel(0, -2000)
        click(page.locator("#view .tabs a", has_text="Audit log"))
        page.wait_for_timeout(1500)
        click(page.get_by_role("link", name="Dashboard"))
        end(7, extra=1.0)
        cdp.send("Page.stopScreencast")
        browser.close()
    srv.terminate()
    srv.wait(10)

    # ---- video from screencast frames
    t_first = frames[0][0]
    fdir = os.path.join(tmp, "frames")
    os.makedirs(fdir)
    lines = []
    for i, (t, data) in enumerate(frames):
        fn = os.path.join(fdir, f"{i:06d}.jpg")
        open(fn, "wb").write(data)
        dur = (frames[i + 1][0] - t) if i + 1 < len(frames) else 0.8
        lines.append(f"file '{fn}'\nduration {max(dur, 0.001):.4f}")
    lines.append(f"file '{os.path.join(fdir, f'{len(frames) - 1:06d}.jpg')}'")
    lst = os.path.join(tmp, "frames.txt")
    open(lst, "w").write("\n".join(lines))
    silent = os.path.join(tmp, "silent.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-vf", "fps=30,format=yuv420p",
                    "-c:v", "libx264", "-crf", "24", "-preset", "medium", silent], check=True)
    # ---- mix the voice lines in at each scene's start
    offsets = [max(0.0, starts[n] - t_first) for n, _t, _s in SCENES]
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", silent] + sum([["-i", v[0]] for v in voice], [])
    fc = ";".join(f"[{i + 1}:a]adelay={int(o * 1000)}|{int(o * 1000)}[a{i}]" for i, o in enumerate(offsets))
    fc += ";" + "".join(f"[a{i}]" for i in range(len(offsets))) + f"amix=inputs={len(offsets)}:normalize=0[aout]"
    mp4 = os.path.join(OUT, "walkthrough.mp4")
    subprocess.run(cmd + ["-filter_complex", fc, "-map", "0:v", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
                          "-movflags", "+faststart", "-shortest", mp4], check=True)

    def ts(x):
        return f"{int(x // 60)}:{int(x % 60):02d}"
    with open(os.path.join(OUT, "narration-script.md"), "w") as f:
        f.write("# Narration script\n\nThe video's voice is AI-generated (Google TTS). To use your own voice instead, record these lines "
                "over the video at roughly these times.\n\n")
        for (n, title, say), o in zip(SCENES, offsets):
            f.write(f"**[{ts(o)}] Step {n}** - {say}\n\n")
    print("done", mp4, "duration", round(audio_len(mp4), 1), "s, frames", len(frames))


if __name__ == "__main__":
    main()
