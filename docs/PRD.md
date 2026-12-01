# Product requirements — Basil & Brass RSVP Desk

**Problem.** ~15 events/month (40–120 guests). Executives email guests, chase, read free-text replies and tally in Excel; ~1 in 3 headcounts is wrong → ₹40–60k catering over-orders per affected event.

**Goal.** Host uploads the Excel template → guests are invited, chased, understood and seated automatically → host receives a reliable final headcount and dietary summary when the RSVP window closes. The system talks to guests and the host only — **never the caterer**.

**Users.** Event host (non-technical). Secondary: Basil & Brass executives monitoring events.

## Functional requirements (all implemented — see TEST_PLAN.md for the evidence)
1. Upload & whole-file validation of the template (Guests: guest_id,name,email,vip; Event: event_id,event_name,venue_capacity,host_email,reminder_gap_minutes,rsvp_window_minutes). Invalid → exact errors, host told, **nothing sent**.
2. One personalised invitation per guest; subject starts `[EVENT-ID]`.
3. Inbound replies matched to event+guest, deduplicated, interpreted by AI into a validated schema; original + extraction stored.
4. State machine: INVITED, ATTENDING, DECLINED, MAYBE, CLARIFICATION_PENDING, NO_REPLY, WAITLISTED, CONFIRMED; invalid transitions rejected.
5. ≤2 reminders, spaced by `reminder_gap_minutes`; never after a reply, decline, do-not-contact or window close.
6. Ambiguous/contradictory reply → exactly one clarification; still unclear → counted as not attending.
7. Plus-ones consume seats; capacity is never exceeded; VIPs first, then reply order; non-fitting parties waitlisted and told clearly.
8. At close: VIP who has not replied → immediate `[EV] ESCALATION [Gxxx]` email to host, not counted.
9. At close: one `[EV] Final headcount` email, one line per guest `G001 | ATTENDING | 2`, totals, dietary counts (confirmed attendees only), VIP summary.
10. UI: dashboard, create event, event overview, guest table, email activity, final report (CSV/TXT download), audit log.

## Non-functional
Idempotent (no duplicate emails or replies), restart-safe, auditable, no secrets in the frontend, mock email by default, explicit activation for live sending.

## Out of scope / not built
Gmail/Microsoft Graph OAuth (generic SMTP/IMAP + webhook are provided instead), multi-tenant users & roles, per-event editing of the guest list after launch, i18n.
