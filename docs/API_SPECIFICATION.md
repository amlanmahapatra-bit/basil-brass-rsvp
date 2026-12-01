# API specification (interactive docs at `/api/docs`)

All paths are under `/api`. JSON in/out unless stated. Errors: `{"error":{"code","message"}}`. With `AUTH_MODE=token` send `Authorization: Bearer <token>` (except health/config/webhook/cron).

## For automated checks
### `POST /api/simulate` — whole workflow, no side effects
`multipart/form-data`: `file` = the .xlsx; optional `replies` = JSON array `[{"guest_id":"G001","body":"Yes, bringing my wife","at_minute":3}]` (`at_minute` = minutes after launch; optional `from`, `message_id`).
Runs invitations → replies → reminders → window close → report on a private in-memory DB with the mock mailer and a simulated clock. Returns `ok`, `validation`, `report` (structured), `final_email` (exact text of the `Final headcount` email), `csv`, `emails[]` (every message incl. `kind`, `subject`, `to`), `ignored_replies`. Invalid workbook → `{"ok":false,"validation":{"errors":[…]}}` and no emails. Nothing is persisted or sent.

### `POST /api/events` — create (and start) a real event
`multipart`: `file`; optional `launch` (default `true` in mock mode; **must be explicitly `true` in live mode**). `201` `{created, event_code, launched}` or `422` `{created:false, validation:{errors:[{code,sheet,row,column,message}]}, host_notified}`. Re-uploading an existing event ID **replaces** that event (`replaced_existing:true`); `409 DUPLICATE_EVENT` only for an ACTIVE live-email event; `400 NO_FILE`.

## Endpoints
| Method & path | Purpose |
|---|---|
| `GET /health`, `GET /config` | liveness + db check; mode (mock/live), interpreter, auth mode |
| `POST /uploads/validate` | validate only (no side effects) → `{ok, errors, warnings, event, guests}` |
| `GET /dashboard`, `GET /events` | totals / per-event summaries incl. `attention` reasons |
| `GET /events/{code}` | overview counts, deadline, seconds remaining |
| `POST /events/{code}/launch` | start a DRAFT event (queues one invitation per guest) |
| `GET /events/{code}/guests?q=&status=` | guest table |
| `GET /events/{code}/guests/{gid}` | guest detail: messages, AI extractions, audit |
| `GET /events/{code}/emails?kind=` | email activity + queue counts |
| `GET /events/{code}/audit` | audit log |
| `GET /events/{code}/report` | provisional (open) or final report built from persisted rows + emailed text |
| `GET /events/{code}/report.csv` / `.txt` | downloads (CSV is formula-injection safe) |
| `POST /events/{code}/simulate-reply` `{guest_code, body}` | **mock mode only** — injects a reply through the real inbound pipeline |
| `POST /events/{code}/advance-clock` `{minutes}` | **mock mode only** — steps the scheduler minute by minute |
| `POST /webhooks/inbound-email` | provider webhook; header `X-Webhook-Secret`; disabled (503) until `INBOUND_WEBHOOK_SECRET` is set. Body `{message_id, from, to, subject, body, in_reply_to, references, date, headers}` → `PROCESSED / DUPLICATE / UNMATCHED / LATE / IGNORED` |
| `POST /email/test` | sends one test message through the configured provider to `EMAIL_TEST_RECIPIENT` only (mock mode: simulated, says so) |
| `GET/POST /cron/tick` | run one scheduler cycle (poll inbox, reminders, close, sends). `Authorization: Bearer $CRON_SECRET` |

Event URLs use the event ID from the workbook (`EV-01`).
