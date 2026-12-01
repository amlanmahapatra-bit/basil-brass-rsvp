# Database schema (migration: `alembic/versions/0001_initial_schema.py`)

```
events 1───* guests 1───* dietary_requirements
  │            │ 1───* rsvp_responses *───1 email_messages(IN)
  │            │ 1───* email_jobs
  │            └ 1───0..1 waitlist_records / vip_escalations
  ├─* email_messages (IN/OUT)      ├─* email_jobs      ├─1 event_reports      ├─* audit_logs
upload_attempts (rejected/accepted uploads, no FK)
```

| Table | Purpose / key constraints |
|---|---|
| `events` | `event_code` UNIQUE (the EV-01 id). `status` DRAFT→ACTIVE→COMPLETED, `launched_at`, `closes_at`, `finalized_at`, `sim_offset_seconds` (demo clock, mock only) |
| `guests` | UNIQUE(`event_id`,`guest_code`) — guest IDs are unique **per event**. `status` (state machine), `plus_ones`, `reminders_sent`, `clarification_sent_at`, `do_not_contact`, `first_attend_at/seq` (allocation order), last reply/email, `waitlist_reason` |
| `dietary_requirements` | normalised label, `persons` (NULL = whole party), original text, source response |
| `email_messages` | every IN and OUT message. UNIQUE(`direction`,`message_id`) → inbound dedupe; UNIQUE `idempotency_key` → outbound dedupe. OUT status `SENT` (real) / `SIMULATED` (mock) / `FAILED`; IN `QUEUED`/`RECEIVED`/`UNMATCHED`/`LATE`/`IGNORED` |
| `email_jobs` | durable outbox: UNIQUE `idempotency_key`, `status`, `attempts`, `next_attempt_at`, `locked_until` (lease) |
| `rsvp_responses` | original reply link + interpreter name, full extraction JSON, confidence, decision, outcome (UNIQUE per inbound message) |
| `waitlist_records` | why/when waitlisted; `active` flag, resolved when promoted |
| `vip_escalations` | UNIQUE(event, guest) — at most one escalation per VIP |
| `event_reports` | the final report payload + the exact text emailed to the host (UNIQUE per event) |
| `audit_logs` | who/what/why for invitations, sends, AI extractions, transitions, waitlisting, escalations |
| `upload_attempts` | filename, ok, errors |

`users` is intentionally absent (no login — see DECISIONS.md / SECURITY.md). Capacity allocation and finalisation each run in a single transaction under the event lock.
