# Component Map (trigger → input → context → processing → AI → output)

| Actor (role) | Trigger | Input | Context | Processing (no AI) | AI | Output |
|---|---|---|---|---|---|---|
| **Host** (uploads, reviews VIP exceptions) | Opens app, uploads .xlsx | Guests + Event sheets | — | ◆ **Human review gate #1:** reviews the validation preview and clicks *Confirm* before any invitation | — | Decides on VIP escalations; may share headcount with caterer *themselves* |
| **Validator** (code) | Upload | workbook bytes | template schema, limits | file checks → sheet/column/row/email/ID/capacity checks → errors or event+guests | — | Valid event **or** exact error list (+host email); nothing sent on error |
| **Scheduler** (code, tick) | Cron / worker / page view | DB state | `reminder_gap`, `rsvp_window`, clock | queue invitations; reminder ≤2; close window; retries | — | Jobs in outbox |
| **Mailer** (code) | Job due | job + guest | templates, suppression flags | re-check eligibility, idempotency key, send via adapter | — | Invitation / reminder / clarification / waitlist / escalation / final report |
| **Guest** (external) | Receives email | — | — | — | — | Free-text reply |
| **Inbound matcher** (code) | Reply arrives (IMAP/webhook) | raw email | event list, our Message-IDs, guest emails | dedupe → match event+guest → strip quotes → quarantine if doubtful | — | Matched reply or `UNMATCHED/LATE/IGNORED` |
| **Interpreter** (Claude **or** rules) | Matched reply | cleaned text | event name, guest's current status (nothing else) | — | **AI step:** text → structured JSON | `Interpretation` |
| **Validator #2 / Decision rules** (code) | Interpretation | JSON | threshold, state machine | schema validation, plausibility, `decide()`: ATTEND / DECLINE / AMBIGUOUS | — | State change or the one clarification |
| **Allocator** (code) | Any change, and at close | all attending parties | capacity, VIP flags, reply timestamps | pure function: VIP first, then reply order, no split parties | — | Seated / waitlisted + reasons |
| **Reporter** (code) | Window closes | persisted DB rows | — | totals, dietary counts, escalations | — | Final headcount email (host only) |
| **Host** | Receives final email / escalation | report | — | ◆ **Human review gate #2:** host decides on VIPs and shares headcount with the caterer | — | Final decision |

Where a person checks AI output: low confidence, contradictions, unquantified party sizes and implausible sizes never reach the outbox as decisions — they become a clarification to the guest, and unmatched mail is quarantined in the email log for the host to see.
