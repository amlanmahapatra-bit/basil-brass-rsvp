# Deployment

## Local
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env              # defaults are safe: mock email, SQLite, rules interpreter
uvicorn bb.api:app --reload       # UI + API on http://127.0.0.1:8000
python -m bb.worker               # optional: background loop (the UI/API also advance work lazily)
pytest                            # 119 tests
```

## Docker (Postgres + API + worker)
```bash
export POSTGRES_PASSWORD='choose-one'
docker compose up --build         # runs `alembic upgrade head`, then api :8000 and worker
```

## Vercel (what the assessment asks for)
1. Push this folder to a **public** GitHub repo; import it in Vercel (framework preset: *Other*). `vercel.json`, `api/index.py` and `public/` are already wired: static UI from `public/`, FastAPI at `/api/*`.
2. **Provision a Postgres** (Vercel Marketplace → Neon, or any) and set `DATABASE_URL`. Without it the app still runs, but SQLite on Vercel lives in `/tmp` and is lost between invocations — the UI shows a banner when that is the case. Set `AUTO_CREATE_SCHEMA=true` for the first request or run `DATABASE_URL=… alembic upgrade head` once.
3. Keep `EMAIL_PROVIDER=mock` for the assessment. Optional: `ANTHROPIC_API_KEY` to use Claude for interpretation.
4. **Scheduling on serverless.** There is no resident worker. Due work is advanced (a) lazily whenever the UI/API is used, (b) by `/api/cron/tick`. `vercel.json` ships a *daily* cron (the Hobby plan limit); for minute-level reliability use Vercel Pro (`* * * * *`) or point any external pinger (cron-job.org, GitHub Actions) at `GET /api/cron/tick` with `Authorization: Bearer $CRON_SECRET`. The `/api/simulate` endpoint needs none of this.
5. Live email later: set `EMAIL_PROVIDER=smtp`, `LIVE_EMAIL_ENABLED=true`, `SMTP_*`, `IMAP_*`, `CRON_SECRET`, and `AUTH_MODE=token`; do a dry run with your own address first.

## Operations
Health: `GET /api/health`. Logs: stdout (no secrets). Backups: use the managed Postgres' point-in-time recovery, or `pg_dump`; the schema is migration-managed. Recovery after an outage: just restart — all state is in the DB and the next tick resumes (see ARCHITECTURE.md). Failed deliveries surface on the dashboard ("N email(s) failed to send").
