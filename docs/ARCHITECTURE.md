# Architecture

```
 Host ──upload .xlsx──▶ FastAPI (/api) ──▶ excel_validation (pure) ──▶ events service ──▶ DB
                                  │                                                     ▲
 Guest ◀── SMTP / mock ◀── jobs (outbox + leases) ◀── scheduler.tick ◀── cron/worker/lazy│
 Guest ──reply──▶ IMAP poll │ webhook │ simulate ──▶ inbound: dedupe → match → AI → rules ┘
                                                          │
                                  interpreter (rules | Claude tool-use) → validate → decide()
```

## Principles
* **AI only reads language.** `bb/interpreter` turns text into a validated `Interpretation`. `decide()` (pure) and the services own every business outcome. Seat allocation is a pure function (`allocation.py`) — the model never sees capacity, VIP status or other guests.
* **State lives in the database, not in timers.** Reminders, closing and retries are derived from rows (`initial_sent_at`, `closes_at`, `reminders_sent`, job `next_attempt_at`). A worker, a Vercel Cron call, or a lazy tick on API access can all drive it; every step is idempotent.
* **Durable outbox.** `email_jobs` rows are created in the same transaction as the decision that needs them. A tick *claims* a job with a lease (`UPDATE … WHERE status=PENDING`), re-validates it against current guest state right before sending (so a reminder queued earlier is skipped if the guest has since declined), checks the message-level idempotency key, sends, then records the result. Transient errors retry with exponential backoff (30 s → 10 min, 5 attempts) then become a visible `FAILED` message; permanent errors fail immediately. Lease expiry recovers jobs from crashed workers. Known residual risk: a crash *after* the provider accepted a message but *before* we commit can re-send once; the deterministic Message-ID makes this detectable and it is the standard at-least-once trade-off.
* **Concurrency.** Reply application and finalisation run under an event lock (`SELECT … FOR UPDATE` on PostgreSQL; `BEGIN IMMEDIATE` on SQLite) and re-compute allocation from scratch, so arrival order never matters and capacity cannot be exceeded. Verified with threaded tests on both engines.
* **Three-phase inbound** (store+dedupe+match → interpret with *no* DB lock → apply under lock). A `QUEUED` reply orphaned by a crash is swept up by the next tick.

## Stack & why
| Layer | Choice | Reason |
|---|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2 | Brief's recommended stack; runs on Vercel's Python runtime |
| DB | PostgreSQL (prod), SQLite (local/tests); Alembic migration | Vercel has no disk; same code on both |
| Jobs | DB outbox + `tick` instead of Redis/Celery | Serverless has no resident workers; fewer moving parts; survives restarts. Swap-in point: `services/scheduler.tick` |
| AI | Claude via forced tool-use (optional) + offline rules engine | Works without a key; LLM failure degrades to rules, never to guessing |
| Email | `mock` (default), generic SMTP+IMAP, inbound webhook | Provider-agnostic; Gmail/Graph OAuth not built (needs user's tenant) |
| Frontend | Dependency-free SPA in `public/` (vanilla JS) | Deviation from the suggested Next.js: zero build step, deploys as static files next to the API, fewer failure modes for a script-graded build. All data comes from the real API. |

## Modules
`excel_validation` · `state_machine` · `allocation` · `interpreter/{schema,rules,llm,dietary}` · `mail/{base,mock,smtp,templates,parse}` · `services/{core,events,jobs,inbound,scheduler,finalize,reports,runner,simulate}` · `api` · `worker`. Ownership by role: backend/rules → `services`, `allocation`; AI → `interpreter`; email → `mail`, `jobs`; frontend → `public`; QA → `tests`, `eval`; DevOps → Docker/Vercel; security → `SECURITY.md`.
