# Business decisions & ambiguities

**Legend** — ✅ *Confirmed*: stated in the assignment brief. 🟡 *Proposed*: my default; **needs the owner's approval** because it changes guest allocation or communication. Every 🟡 item is isolated in one place in the code so it can be changed cheaply (the "Where" column).

## A. The six ambiguities from the brief

| # | Question | Default implemented | Status | Where |
|---|---|---|---|---|
| 1 | Guest brings 2, only 1 seat left — is the whole party waitlisted? | **Yes. Parties are never split.** The whole party is waitlisted with a recorded reason. A *later, smaller* party that does fit still gets the seat ("skip and continue"), so seats are not left empty while someone who fits is waiting. | 🟡 | `bb/allocation.py` |
| 2 | VIP's party exceeds the remaining seats? | Same rule: the VIP party is **not split and not seated**; it is waitlisted, listed under *VIP exceptions* in the final report and flagged on the dashboard so the host can decide. We never silently seat a VIP alone. | 🟡 | `allocation.py`, `reports.py` |
| 3 | Guest corrects an earlier RSVP? | **Latest clear reply wins until the window closes** (e.g. add a plus-one, decline after accepting, accept after declining). The guest keeps their *original* reply timestamp for seat order. A later *vague* reply never downgrades an established RSVP and does not trigger another email. If a correction no longer fits, the whole party is re-evaluated by the allocator (may become WAITLISTED). | 🟡 | `inbound.apply_interpretation` |
| 4 | Reply after the window closes? | **Recorded for audit, never applied.** Status `LATE`, shown in the email log and under *Late replies* in the report. No extra email is sent (the host gets exactly one final email). Lateness uses the reply's own timestamp when it is plausible, otherwise receipt time. | 🟡 | `inbound.process_inbound` |
| 5 | Conflicting dietary requirements? | **All stated requirements are kept, no conflict is "resolved".** Latest reply replaces earlier ones for that guest. Counts are *per requirement per person* (someone with two requirements is counted under both; "we are all vegetarian" counts the whole party). Original wording is stored and shown in the guest-level detail. | 🟡 | `inbound._set_dietary`, `reports.build_report` |
| 6 | Auto-finalise at the deadline or wait for the host? | **Automatic at the deadline** — the brief says the host gets the report "when the window closes". The host's *decision* is only needed for VIP exceptions, and those are escalated immediately. | ✅ (brief) | `scheduler.tick`, `finalize.py` |

## B. Other decisions I had to make

| Topic | Decision | Status |
|---|---|---|
| Window start | `closes_at = launch time + rsvp_window_minutes` ("after the first email"). | ✅ |
| Reminder timing | Reminder 1 is due `reminder_gap_minutes` after the guest's invitation was actually sent; reminder 2 the same gap after reminder 1. Nothing is sent at or after the deadline. Max two. Only guests who have not replied at all get reminders. | ✅ gap/max from brief; "gap between reminders" 🟡 |
| Seat order reference | Timestamp of the reply that first committed the guest to attend (ties: message id). VIPs first, then others. | ✅ rule; exact reference 🟡 |
| Waitlist notice timing | Sent **at window close**, only to guests who are still waitlisted. Earlier "you are waitlisted" mails could be reversed by a cancellation, so we avoid mixed messages. Promoted guests get no mail. | 🟡 |
| What waitlisted guests are promised | Nothing automatic: "the host will contact you if a seat becomes available." | 🟡 |
| "Still unclear after one clarification" | Reported as `NO_REPLY` with 0 seats (the brief's 4 report statuses have no "unclear"); the reason is kept in the detail section. | 🟡 |
| VIP escalation scope | Sent for VIPs who never replied **and** VIPs who replied but stayed unclear after the clarification. The body states which. Waitlisted VIPs appear in the final report instead. | 🟡 |
| Plus-ones not mentioned | Counted as 0 (never assumed). Unquantified ("my kids") → clarification. > 10 plus-ones → clarification (implausible). | 🟡 |
| Implied attendance | "I'll bring my wife" / "we are three" imply attending (confidence 0.82). "I am vegetarian" alone does **not** (clarification). | 🟡 |
| Do-not-contact | Guest is suppressed from *every* later email (reminders, clarification, waitlist notice). Their RSVP, if given, still counts; if they never gave one they count as no-reply. | ✅ (brief) / details 🟡 |
| Validation failure email | If a syntactically valid host address can be read from the file, the host receives the list of errors (subject `[EV-ID] Guest list could not be processed`, or `[NO-EVENT-ID]`). Guests are never contacted. Switch off with `NOTIFY_HOST_ON_VALIDATION_FAILURE=false`. | 🟡 |
| Duplicate guest emails | Allowed with a warning; replies are matched by thread. If neither thread nor anything else disambiguates, the reply is quarantined. | 🟡 |
| Never contact the caterer | Structurally enforced: the only recipients the system can compute are guest emails and `host_email`. Tested. | ✅ |
| Access control | **No login by default** because the assessment says a login wall scores 0. `AUTH_MODE=token` is available. Do not upload real guest data to a public demo. | 🟡 (see SECURITY.md) |
| Re-uploading an existing event ID | **Replaces** the old event (all its guests, emails, replies are deleted and the new file starts fresh), so test runs can be repeated. Exception: an event that is ACTIVE with *live* email is never replaced (409), because its guests have been contacted. The validate step shows a `WILL_REPLACE_EVENT` warning. | 🟡 (owner chose replace) |
| Real email on the public site | Real email is **opt-in per event** (checkbox, optional access code), off by default, capped (guests per event, sends per day). Rejected-upload notices to hosts are never sent through the real provider. Live events cannot use simulation tools. Gmail credentials only via environment variables. | 🟡 (owner asked for real Gmail on the same site) |
| UI | Home = an editorial hero: a photographic hand (green-screen clip keyed in WebGL) that turns to face the cursor, circuit-wire parallax, two live cards and an About section whose three stats are **real totals from the database** (nothing invented). The same beige/maroon, square-cornered style carries through every app screen. The product name is Basil & Brass; the hero's invented investor line was replaced with "Built for Basil & Brass Events" and decorative icon tiles are non-interactive so no button does nothing. | 🟡 |
