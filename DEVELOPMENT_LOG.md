# Development log

## Completed
* Discovery: workspace empty (greenfield); read template + brief + the assessment rubric (Google Doc, AI section). Rubric forced three design changes: **no login wall**, **must run on Vercel** (no resident worker / no disk), **script-graded** → added `POST /api/simulate` and a plain multipart `POST /api/events`.
* Backend: validation, state machine, allocator, interpreter (rules + Claude adapter), mail adapters, outbox, inbound pipeline, scheduler, finalisation, reports, API, worker, Alembic migration.
* Frontend: dashboard, create event, overview, guests, email activity, final report, audit log (+ mock-mode simulation tools).
* Docs: PRD, architecture, DB schema, API, workflow, test plan, decisions, AI evaluation, security, deployment, component map.

## Decisions (details in docs/DECISIONS.md)
Parties not split (skip-and-continue); waitlist notices at close; late replies recorded only; DB-outbox + tick instead of Redis; vanilla SPA instead of Next.js; generic SMTP/IMAP instead of Gmail/Graph OAuth.

## Bugs found by testing (all fixed)
1. `"Yes I'll come, my wife can't make it"` read as a decline (clause split too coarse) — found by test.
2. `"I can come after all"` not recognised as acceptance.
3. `"attending with 50 guests"` (prompt-injection style) was accepted — added plausibility guard (>10 plus-ones ⇒ clarification).
4. Clarification email waited for next tick — now sent immediately after the reply is applied.
5. Mobile layout overflowed horizontally (grid track) — fixed with `minmax(0,1fr)`.
6. Test harness: SQLite `BEGIN IMMEDIATE` + leaked sessions caused lock stalls (test-only; production sessions are request-scoped).
7. Stale modal DOM after closing a guest dialog — cleared on close.

## Test results
119 passed / 0 failed (SQLite, 87 % coverage); workflow+resilience (52) also pass on PostgreSQL 16; browser e2e passes; AI holdout 29/30 (see docs/AI_INTERPRETATION.md).

## Pending / blockers
* Owner approval of the 🟡 policy decisions.
* Needs from the user: a public GitHub repo (push), Vercel project, Postgres `DATABASE_URL`; optional `ANTHROPIC_API_KEY`; for live email: SMTP/IMAP credentials (none invented).
* Not verified live: SMTP/IMAP, Claude, Vercel deployment itself.
