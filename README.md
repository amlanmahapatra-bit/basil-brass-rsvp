# Basil & Brass — RSVP Desk

Upload a guest list → every guest is invited, chased and understood automatically → the host gets a reliable **final headcount + dietary summary** when the RSVP window closes. The system emails **guests and the host only — never the caterer.**

* Built for the Mesa Term 2 mid-term brief (`docs/assignment_brief.pdf`); input template in `samples/`.
* **Email is simulated by default.** Nothing real is sent until you set two switches (see `docs/DEPLOYMENT.md`). Simulated messages are labelled `SIMULATED`, never `SENT`.

## Try it in 60 seconds
```bash
pip install -r requirements-dev.txt
uvicorn bb.api:app            # open http://127.0.0.1:8000
```
Move your mouse over the hero (the hand turns to face it); click **Get started** → upload `samples/BasilBrass_Input_Template.xlsx` → *Confirm* → on the event page use **Simulation tools** to type guest replies and **Jump to window close** to see reminders, escalation and the final report.

### One-call API (no UI, no side effects)
```bash
curl -s -F file=@samples/BasilBrass_Input_Template.xlsx \
  -F 'replies=[{"guest_id":"G001","body":"Yes, bringing my wife. We are both vegetarian.","at_minute":3}]' \
  http://127.0.0.1:8000/api/simulate | python -c "import sys,json;print(json.load(sys.stdin)['final_email'])"
```

## Real email through Gmail (same website, opt-in per event)
On the Create screen a **"Send real emails"** box appears once Gmail is configured. Unticked = simulated (the default, and what automated graders get); ticked = real emails from your Gmail, replies read back from the same inbox and processed automatically.
Guards: `LIVE_EMAIL_ENABLED` must be true, optional `LIVE_ACCESS_CODE`, max `LIVE_MAX_GUESTS_PER_EVENT` guests, `LIVE_DAILY_SEND_CAP` per 24 h, and live events cannot use the simulation tools.

**Create the OAuth credentials (you must do this in your own Google account — about 10 min):**
1. https://console.cloud.google.com → new project → *APIs & Services → Library* → enable **Gmail API**.
2. *OAuth consent screen* → External → add your Gmail as a **test user**; then click **Publish app** (a "Testing" app's refresh token expires after 7 days; published-unverified is fine for your own account).
3. *Credentials → Create credentials → OAuth client ID* → **Web application** → authorised redirect URI `https://developers.google.com/oauthplayground` → copy the **Client ID** and **Client secret**.
4. https://developers.google.com/oauthplayground → ⚙ → tick *Use your own OAuth credentials* → paste them → in Step 1 enter scope `https://www.googleapis.com/auth/gmail.modify` → Authorize → *Exchange authorization code for tokens* → copy the **Refresh token**.
5. In Vercel → Project → Settings → Environment Variables add: `LIVE_PROVIDER=gmail`, `LIVE_EMAIL_ENABLED=true`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN`, `GMAIL_SENDER` (your address), `CRON_SECRET` (random), `LIVE_ACCESS_CODE` (random), `EMAIL_TEST_RECIPIENT` (your address) → redeploy.
6. Check: `curl -X POST https://<site>/api/email/test` should email you one test message.
Plain SMTP/IMAP is also supported (`LIVE_PROVIDER=smtp` + `SMTP_*`/`IMAP_*`). The Gmail adapter is tested against a mocked Google API; the SMTP path against a real SMTP server — neither has run against your real account yet.

## What's inside
`bb/` backend (FastAPI + SQLAlchemy) · `public/` UI · `tests/` (119 tests) · `eval/` AI evaluation sets · `alembic/` migrations · `docs/` PRD, architecture, DB schema, API, workflow, test plan, decisions, security, deployment, component map · `DEVELOPMENT_LOG.md`.

## Read this before relying on it
* **Decisions awaiting the owner:** `docs/DECISIONS.md` (🟡 items change who gets a seat or what guests are told — e.g. parties are never split; waitlist notices are sent at close).
* **No login by default** (the assessment forbids a login wall) → don't put real guest data on a public deployment; use `AUTH_MODE=token`.
* **Live SMTP/IMAP and Claude interpretation are implemented but unverified** against real accounts (none were available). The offline rules interpreter scored 29/30 on a blind holdout.
* On Vercel you must supply a Postgres `DATABASE_URL`, otherwise data does not persist between requests; scheduled work runs lazily + via `/api/cron/tick`.

Tests: `pytest` (119 pass) · `pytest -m e2e tests/e2e` · `python eval/run_eval.py all`.
