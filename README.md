# Basil & Brass — RSVP Desk

Upload a guest list → every guest is invited, chased and understood automatically → the host gets a reliable **final headcount + dietary summary** when the RSVP window closes. The system emails **guests and the host only — never the caterer.**

* Built for the Mesa Term 2 mid-term brief (`docs/assignment_brief.pdf`); input template in `samples/`.
* **Email is simulated by default.** Nothing real is sent until you set two switches (see `docs/DEPLOYMENT.md`). Simulated messages are labelled `SIMULATED`, never `SENT`.

## Try it in 60 seconds
```bash
pip install -r requirements-dev.txt
uvicorn bb.api:app            # open http://127.0.0.1:8000
```
Create event → upload `samples/BasilBrass_Input_Template.xlsx` → *Confirm* → on the event page use **Simulation tools** to type guest replies and **Jump to window close** to see reminders, escalation and the final report.

### One-call API (no UI, no side effects)
```bash
curl -s -F file=@samples/BasilBrass_Input_Template.xlsx \
  -F 'replies=[{"guest_id":"G001","body":"Yes, bringing my wife. We are both vegetarian.","at_minute":3}]' \
  http://127.0.0.1:8000/api/simulate | python -c "import sys,json;print(json.load(sys.stdin)['final_email'])"
```

## Testing real email (SMTP/IMAP — no vendor API key needed)
Sending uses plain **SMTP**, and reading replies uses **IMAP** (or an inbound webhook), so any mailbox works. With Gmail: turn on 2-step verification, create an *App password*, then set
`EMAIL_PROVIDER=smtp`, `LIVE_EMAIL_ENABLED=true`, `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_USERNAME`, `SMTP_PASSWORD` (the app password), `SMTP_FROM` (same address), `IMAP_HOST=imap.gmail.com`, `IMAP_USERNAME`, `IMAP_PASSWORD`, `CRON_SECRET`, `EMAIL_TEST_RECIPIENT` (your own address).
Then `curl -X POST <url>/api/email/test` sends one test mail to you. Use a **separate deployment/local run** for this — keep the graded site on mock mode. The whole workflow over a real SMTP connection is covered by `tests/test_smtp_live_path.py`.

## What's inside
`bb/` backend (FastAPI + SQLAlchemy) · `public/` UI · `tests/` (119 tests) · `eval/` AI evaluation sets · `alembic/` migrations · `docs/` PRD, architecture, DB schema, API, workflow, test plan, decisions, security, deployment, component map · `DEVELOPMENT_LOG.md`.

## Read this before relying on it
* **Decisions awaiting the owner:** `docs/DECISIONS.md` (🟡 items change who gets a seat or what guests are told — e.g. parties are never split; waitlist notices are sent at close).
* **No login by default** (the assessment forbids a login wall) → don't put real guest data on a public deployment; use `AUTH_MODE=token`.
* **Live SMTP/IMAP and Claude interpretation are implemented but unverified** against real accounts (none were available). The offline rules interpreter scored 29/30 on a blind holdout.
* On Vercel you must supply a Postgres `DATABASE_URL`, otherwise data does not persist between requests; scheduled work runs lazily + via `/api/cron/tick`.

Tests: `pytest` (119 pass) · `pytest -m e2e tests/e2e` · `python eval/run_eval.py all`.
