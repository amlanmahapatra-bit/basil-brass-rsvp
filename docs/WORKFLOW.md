# Workflow & RSVP state machine

1. **Upload** → whole-file validation → (invalid: errors shown, host emailed, nothing created) → event `DRAFT`.
2. **Launch** (auto in mock mode; explicit in live mode) → `ACTIVE`, window opens, one `INVITATION` job per guest.
3. **Tick** (worker / cron / lazy): sends jobs; queues `REMINDER n` when `now ≥ base + gap` and `< closes_at`; at `closes_at` finalises.
4. **Reply** → dedupe → match (thread + sender, or `[EVENT-ID]` + sender) → AI extraction → `decide()` → state change → reallocate seats.
5. **Close** (single transaction): final allocation; ATTENDING→CONFIRMED; INVITED/MAYBE/CLARIFICATION_PENDING→NO_REPLY; VIP escalations; waitlist notices; report persisted; `FINAL_REPORT` job. Emails order: escalations → waitlist → final report.

```
INVITED ──clear yes──▶ ATTENDING ◀──▶ WAITLISTED          (allocator moves seats both ways)
   │ ├─clear no──▶ DECLINED ──(changes mind, window open)──▶ ATTENDING
   │ └─unclear──▶ MAYBE ──▶ CLARIFICATION_PENDING ──clear──▶ ATTENDING / DECLINED
   │                         └──still unclear / no answer──▶ NO_REPLY
   └─window closes, no reply──▶ NO_REPLY          ATTENDING ──window closes──▶ CONFIRMED
```
Anything else (e.g. CONFIRMED→DECLINED, INVITED→WAITLISTED) raises `InvalidTransition`. Every transition is audited with a reason.

**Report status mapping:** CONFIRMED/ATTENDING→`ATTENDING` (party size), DECLINED, WAITLISTED, everything else→`NO_REPLY`.
