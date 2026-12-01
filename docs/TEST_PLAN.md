# Test plan & results

Run: `pip install -r requirements-dev.txt && pytest` (unit/integration, ~20 s) · `pytest -m e2e tests/e2e` (browser) · `TEST_DATABASE_URL=postgresql+psycopg://… pytest` (same suite on PostgreSQL).

**Result of the last run: 119 passed, 0 failed** (SQLite, 87 % line coverage). The workflow + resilience suites (52 tests) also passed on **PostgreSQL 16** with real row locks. Not covered: live SMTP/IMAP and live Claude calls (no credentials), `worker.py` loop (smoke-tested manually in real time: closed a 1-minute event and sent escalation + final report).

| Brief # | Scenario | Test (file::name) |
|---|---|---|
| 1 | Valid upload (the supplied template) | excel::test_01 · api::test_upload_creates… |
| 2,3 | Missing Guests / Event sheet | excel::test_02, test_03 |
| 4 | Empty guest list | excel::test_04 |
| 5,6 | Missing guest email / host email | excel::test_05, test_06 |
| 7 | Duplicate guest ID | excel::test_07 |
| 8 | Invalid capacity (0, −5, text, 12.5, blank, bool) | excel::test_08 |
| — | Bad reminder/window, malformed emails, corrupt/CSV/zip/oversize/formula files, multi-event rows, all errors reported together | excel::* |
| 9 | Invitation sent once | workflow::test_09 |
| 10–14 | Accept, decline, plus-one(s), dietary (confirmed only) | workflow::test_10…14 |
| 15,16 | Maybe → one clarification; still unclear → not attending | workflow::test_15, test_16 |
| 17 | Do-not-contact (no clarification, reminder, waitlist mail) | workflow::test_17, 17b |
| 18,19 | Reminder after configured gap; max two | workflow::test_18_19, test_reminder_gap_comes_from_the_workbook |
| 20,21 | No reminder after decline / DNC (incl. job queued then guest declines) | workflow::test_20, 21, test_reminder_job_queued… |
| 22,23 | VIP priority; reply-time order (not arrival order) | workflow::test_22, test_23 |
| 24 | Capacity never exceeded | state_allocation::test_24 (500 random cases) + every report asserts it |
| 25 | Waitlist + clear notice | workflow::test_25, test_waitlisted_guest_is_promoted… |
| 26,27 | VIP silent → `[EV-01] ESCALATION [G004]` | workflow::test_26_27 |
| 28,29 | Window closes; final report format & totals | workflow::test_28_29 |
| 30 | Duplicate webhook (sequential + 8 concurrent) | resilience::test_30, 30b · api::test_webhook… |
| 31 | Duplicate background job (6 concurrent workers; lease; message dedupe) | resilience::test_31, 31b |
| 32 | Provider outage: retry → deliver once; give up visibly; permanent reject | resilience::test_32, 32b, 32c |
| 33 | Restart mid-process; crash between receive and interpret | resilience::test_33, 33b |
| 34 | Late reply | workflow::test_34 + own-timestamp variant |
| 35 | Contradictory reply | workflow::test_35 · interpreter::test_contradiction |
| 36 | Concurrent replies for the last seat (12 threads × 3 rounds) | resilience::test_36 |
| + | Matching: spoofed sender, wrong event, no thread, subject-only, quoted text, auto-replies | workflow::test_unmatched…, test_match…, test_auto_replies… |
| + | Validation failure ⇒ no guest mail, host told; corrected re-upload works; duplicate event id | workflow::test_validation_failure… |
| + | Security: token auth, webhook secret, live-mode refusal, CSV injection, no stack traces, upload limits, prompt injection | api::*, interpreter::* |
| + | Browser journey: invalid file → valid → simulate replies → close → report/CSV/audit, mobile overflow, no console errors | e2e::test_full_user_journey |
| + | AI regression gate on 101 labelled replies | interpreter::test_evaluation_dataset_thresholds |
