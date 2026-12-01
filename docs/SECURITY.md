# Security review

| Area | Control |
|---|---|
| Secrets | Only from environment variables; `.env.example` lists them, none invented; `.env` git-ignored; secrets never returned by the API or logged; frontend contains no keys; LLM/SMTP calls are server-side only |
| Live email | Two switches required (`EMAIL_PROVIDER=smtp` **and** `LIVE_EMAIL_ENABLED=true`) plus explicit `launch=true`; default `mock` records messages as `SIMULATED` (never `SENT`) |
| Uploads | size cap, `.xlsx` + ZIP signature + `xl/workbook.xml` check, uncompressed-size (zip-bomb) cap, formulas rejected, control characters stripped, parsed only by openpyxl (no macros executed, no external links followed) |
| Injection | SQLAlchemy parameterised queries; all UI output HTML-escaped; subject/header values stripped of CR/LF (header injection); event/guest IDs restricted to `[A-Za-z0-9_-]`; CSV export neutralises `= + - @` (formula injection); AI prompt-injection handled (see AI_INTERPRETATION.md) |
| Inbound trust | reply applies only if sender == guest address **and** event identified by our thread or `[ID]`; otherwise quarantined; auto-replies/bounces ignored; webhook needs a constant-time-compared secret and is off by default |
| Abuse | no guest PII leaves the system except to the guest/host; system cannot address the caterer; DNC honoured everywhere |
| Errors | handlers return generic messages, no stack traces (tested) |
| Auditability | audit log of decisions, original emails and AI output retained |

## Known gaps (honest)
* **No login by default.** The assessment requires the live link to open without a login wall, so `AUTH_MODE=none` is the default. Anyone with the URL can read and create events. **Do not upload real guest data to a public deployment**; use `AUTH_MODE=token` (+`APP_ACCESS_TOKEN`) for real use. Real per-user accounts are on the roadmap.
* `/api/simulate` and `/api/events` are unauthenticated and un-rate-limited in the default mode (size/guest caps apply). `ALLOW_SIMULATION=false` disables the former.
* No data-retention job yet; guest rows persist until the event is deleted from the DB.
* Live SMTP/IMAP and Claude paths are implemented but have never run against real accounts.
