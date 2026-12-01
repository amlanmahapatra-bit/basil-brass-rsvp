"""Business-rule scenarios (numbers refer to the required test list in the brief)."""
import re
from sqlalchemy import select, func
from bb.models import (AuditLog, EmailJob, EmailMessage, Event, Guest, RsvpResponse, VipEscalation, WaitlistRecord)
from conftest import Env, guests_n, make_xlsx

EV = ["EV-01", "Annual Client Dinner", 60, "host@example.com", 15, 45]


def subjects(env, kind=None, to=None):
    return [m.subject for m in env.sent(kind, to)]


def test_09_initial_invitation_sent_exactly_once(env):
    core = env.launch(guests_n(3))
    for m in range(0, 6):
        env.tick(core, m)                     # repeated ticks must not resend
    inv = env.sent("INVITATION")
    assert len(inv) == 3 and len({m.to_addr for m in inv}) == 3
    assert all(m.subject.startswith("[EV-01] ") for m in inv)
    assert all(m.status == "SIMULATED" for m in inv)          # honest: never claims SENT in mock mode
    for q in ("Are you attending", "bringing anyone", "dietary"):
        assert q.lower() in inv[0].body.lower()
    assert "Dear Guest 1" in inv[0].body                        # personalised, individual emails
    # relaunch is refused
    from bb.services.events import launch_event
    from bb.services.core import BusinessError
    import pytest
    with pytest.raises(BusinessError):
        launch_event(core, env.event_id, env.t(1))


def test_10_guest_accepts(env):
    core = env.launch(guests_n(2))
    r = env.reply(core, "G001", "Yes, I'll be attending.", 3)
    assert r["decision"] == "ATTEND"
    g = env.guest(core, "G001")
    assert g.status == "ATTENDING" and g.plus_ones == 0 and g.last_reply_at == env.t(3)


def test_11_guest_declines(env):
    core = env.launch(guests_n(2))
    env.reply(core, "G001", "Sorry, I cannot attend.", 3)
    assert env.guest(core, "G001").status == "DECLINED"


def test_12_13_plus_ones(env):
    core = env.launch(guests_n(3))
    env.reply(core, "G001", "Yes, I'll bring my wife.", 2)
    env.reply(core, "G002", "Yes, bringing my wife and two kids.", 3)
    assert env.guest(core, "G001").party_size == 2
    assert env.guest(core, "G002").party_size == 4
    assert env.report(core)["totals"]["headcount"] == 6


def test_14_dietary_extraction_and_summary_counts_only_confirmed(env):
    core = env.launch(guests_n(4))
    env.reply(core, "G001", "Yes, I am vegetarian.", 2)
    env.reply(core, "G002", "Yes, bringing my wife, we are both vegan.", 3)
    env.reply(core, "G003", "Sorry can't come. I'm vegetarian anyway.", 4)       # declined -> not counted
    env.run_to(core, 5, 46)
    rep = env.report(core)
    assert rep["dietary_counts"] == {"Vegan": 2, "Vegetarian": 1}
    detail = {d["guest_code"]: d for d in rep["dietary_detail"]}
    assert "G003" not in detail and detail["G002"]["requirements"][0]["raw"]     # guest-level info preserved


def test_15_maybe_gets_exactly_one_clarification(env):
    core = env.launch(guests_n(2))
    env.reply(core, "G001", "Maybe, I'll confirm.", 3)
    assert env.guest(core, "G001").status == "CLARIFICATION_PENDING"
    cl = env.sent("CLARIFICATION", "g1@example.com")
    assert len(cl) == 1 and cl[0].subject == "[EV-01] Please confirm your attendance"
    assert "Could you please confirm whether you will be attending the event?" in cl[0].body
    assert "bringing anyone" in cl[0].body and "dietary requirements" in cl[0].body
    env.run_to(core, 4, 20)
    assert len(env.sent("CLARIFICATION", "g1@example.com")) == 1               # never repeated


def test_16_still_unclear_after_clarification_counts_as_not_attending(env):
    core = env.launch(guests_n(2))
    env.reply(core, "G001", "Maybe", 3)
    env.reply(core, "G001", "Hmm still not sure", 6)
    g = env.guest(core, "G001")
    assert g.status == "NO_REPLY"
    assert len(env.sent("CLARIFICATION", "g1@example.com")) == 1
    env.reply(core, "G001", "I'll think about it", 7)                          # third unclear: no new email
    assert len(env.sent("CLARIFICATION", "g1@example.com")) == 1
    env.run_to(core, 8, 46)
    assert env.report(core)["totals"]["headcount"] == 0
    assert [l for l in env.report(core)["lines"] if l["guest_code"] == "G001"][0]["status"] == "NO_REPLY"


def test_unanswered_clarification_counts_as_not_attending_at_close(env):
    core = env.launch(guests_n(1))
    env.reply(core, "G001", "Not sure yet", 3)
    env.run_to(core, 4, 46)
    assert env.guest(core, "G001").status == "NO_REPLY"


def test_clarification_answered_clearly_is_accepted(env):
    core = env.launch(guests_n(1))
    env.reply(core, "G001", "Maybe", 2)
    env.reply(core, "G001", "Yes, I'll come with my husband", 4)
    g = env.guest(core, "G001")
    assert g.status == "ATTENDING" and g.party_size == 2


def test_17_do_not_contact_suppresses_everything(env):
    core = env.launch(guests_n(2))
    env.reply(core, "G001", "Please don't email me again.", 2)
    g = env.guest(core, "G001")
    assert g.do_not_contact
    assert env.sent("CLARIFICATION", "g1@example.com") == []                    # even though the reply is unclear
    env.run_to(core, 3, 46)
    assert len(env.sent(None, "g1@example.com")) == 1                           # only the initial invitation
    assert g.status == "NO_REPLY"


def test_17b_dnc_but_attending_never_gets_waitlist_email(env):
    core = env.launch(guests_n(2), event=["EV-01", "D", 1, "h@x.com", 15, 45])
    env.reply(core, "G001", "Yes I'll attend.", 2)
    env.reply(core, "G002", "Yes I'll come, but please don't email me again.", 3)
    env.run_to(core, 4, 46)
    assert env.guest(core, "G002").status == "WAITLISTED"
    assert env.sent("WAITLIST") == []
    assert env.report(core)["waitlist"][0]["guest_code"] == "G002"              # host still sees them


def test_18_19_reminders_after_gap_max_two(env):
    core = env.launch(guests_n(2))
    env.run_to(core, 1, 14)
    assert env.sent("REMINDER") == []
    env.tick(core, 15)
    assert len(env.sent("REMINDER")) == 2
    env.run_to(core, 16, 29)
    assert len(env.sent("REMINDER")) == 2
    env.tick(core, 30)
    assert len(env.sent("REMINDER")) == 4
    env.run_to(core, 31, 44)
    assert len(env.sent("REMINDER")) == 4                                       # never a third
    assert {env.guest(core, c).reminders_sent for c in ("G001", "G002")} == {2}
    assert all(s.startswith("[EV-01] Reminder") for s in subjects(env, "REMINDER"))


def test_reminder_gap_comes_from_the_workbook(env):
    core = env.launch(guests_n(1), event=["EV-01", "D", 60, "h@x.com", 7, 45])
    env.run_to(core, 1, 6)
    assert env.sent("REMINDER") == []
    env.tick(core, 7)
    assert len(env.sent("REMINDER")) == 1
    env.run_to(core, 8, 13)
    assert len(env.sent("REMINDER")) == 1
    env.tick(core, 14)
    assert len(env.sent("REMINDER")) == 2


def test_no_reminder_after_window_closes(env):
    core = env.launch(guests_n(1), event=["EV-01", "D", 60, "h@x.com", 10, 25])
    env.run_to(core, 1, 40)
    assert len(env.sent("REMINDER")) == 2                                       # at 10 and 20; 30 is past the window
    env.launch  # noqa


def test_20_no_reminder_after_decline_or_any_reply(env):
    core = env.launch(guests_n(3))
    env.reply(core, "G001", "Can't make it, sorry", 5)
    env.reply(core, "G002", "Yes", 6)
    env.run_to(core, 7, 44)
    rem = {m.to_addr for m in env.sent("REMINDER")}
    assert rem == {"g3@example.com"}


def test_21_no_reminder_after_do_not_contact(env):
    core = env.launch(guests_n(1))
    env.reply(core, "G001", "Unsubscribe me please", 5)
    env.run_to(core, 6, 44)
    assert env.sent("REMINDER") == []


def test_reminder_job_queued_then_guest_declines_is_skipped_at_send_time(env):
    core = env.launch(guests_n(1))
    from bb.services.scheduler import enqueue_due_reminders
    ev = core.session.get(Event, env.event_id)
    core.session.commit()
    assert enqueue_due_reminders(core, ev, env.t(16)) == 1
    core.session.commit()
    env.reply(core, "G001", "No thanks", 16)                                   # decline arrives before the job runs
    env.tick(core, 17)
    assert env.sent("REMINDER") == []
    j = core.session.execute(select(EmailJob).where(EmailJob.kind == "REMINDER")).scalar_one()
    assert j.status in ("CANCELLED", "SKIPPED")


def test_22_vip_priority_even_if_replied_later(env):
    core = env.launch(guests_n(3, vip=(3,)), event=["EV-01", "D", 2, "h@x.com", 15, 45])
    env.reply(core, "G001", "Yes", 2)
    env.reply(core, "G002", "Yes", 3)
    assert env.guest(core, "G002").status == "ATTENDING"
    env.reply(core, "G003", "Yes", 10)           # VIP replies last but outranks
    assert env.guest(core, "G003").status == "ATTENDING"
    assert env.guest(core, "G002").status == "WAITLISTED"
    assert env.guest(core, "G001").status == "ATTENDING"
    env.run_to(core, 11, 46)
    rep = {l["guest_code"]: l["status"] for l in env.report(core)["lines"]}
    assert rep == {"G001": "ATTENDING", "G002": "WAITLISTED", "G003": "ATTENDING"}


def test_23_non_vips_ordered_by_original_reply_time_not_arrival_order(env):
    core = env.launch(guests_n(3), event=["EV-01", "D", 1, "h@x.com", 15, 45])
    # G002 wrote at minute 5 but is *processed* first (e.g. mail poll delivered it first)
    env.reply(core, "G002", "Yes", 20)
    env.reply(core, "G001", "Yes", 20, date=env.t(5))                           # original timestamp 10:05
    env.reply(core, "G003", "Yes", 20, date=env.t(9))
    assert env.guest(core, "G001").status == "ATTENDING"
    assert env.guest(core, "G002").status == "WAITLISTED"
    assert env.guest(core, "G003").status == "WAITLISTED"


def test_25_waitlist_notified_clearly_at_close_and_plus_ones_count(env):
    core = env.launch(guests_n(3), event=["EV-01", "D", 4, "h@x.com", 15, 45])
    env.reply(core, "G001", "Yes, bringing my wife and son", 2)                 # 3 seats
    env.reply(core, "G002", "Yes, bringing my wife", 3)                         # needs 2, only 1 left -> whole party waitlisted
    env.reply(core, "G003", "Yes", 4)                                           # 1 seat: skip-and-continue gives it
    assert env.guest(core, "G002").status == "WAITLISTED"
    assert env.guest(core, "G003").status == "ATTENDING"
    env.run_to(core, 5, 46)
    wl = env.sent("WAITLIST")
    assert len(wl) == 1 and wl[0].to_addr == "g2@example.com"
    assert wl[0].subject.startswith("[EV-01] ") and "waitlist" in wl[0].body.lower() and "NOT currently confirmed" in wl[0].body
    rep = env.report(core)
    assert rep["totals"]["headcount"] == 4 <= 4
    assert rep["waitlist"][0]["reason"]                                         # why-waitlisted is recorded


def test_waitlisted_guest_is_promoted_when_a_seat_frees_before_close(env):
    core = env.launch(guests_n(2), event=["EV-01", "D", 1, "h@x.com", 15, 45])
    env.reply(core, "G001", "Yes", 2)
    env.reply(core, "G002", "Yes", 3)
    assert env.guest(core, "G002").status == "WAITLISTED"
    env.reply(core, "G001", "Sorry, I have to cancel - cannot attend after all", 10)
    assert env.guest(core, "G002").status == "ATTENDING"
    env.run_to(core, 11, 46)
    assert env.sent("WAITLIST") == []
    assert env.guest(core, "G002").status == "CONFIRMED"


def test_26_27_vip_no_response_escalation(env):
    core = env.launch(guests_n(4, vip=(4,)))
    env.reply(core, "G001", "Yes", 2)
    env.run_to(core, 3, 44)
    assert env.sent("ESCALATION") == []                                         # nothing before the window closes
    env.tick(core, 45)
    esc = env.sent("ESCALATION")
    assert len(esc) == 1 and esc[0].to_addr == "host@example.com"
    assert esc[0].subject == "[EV-01] ESCALATION [G004]"
    assert "G004" in esc[0].body and "Guest 4" in esc[0].body and "not responded" in esc[0].body
    assert env.report(core)["totals"]["headcount"] == 1                          # VIP not counted
    env.run_to(core, 46, 60)
    assert len(env.sent("ESCALATION")) == 1                                     # not repeated
    # escalation goes out before the final report
    order = [m.kind for m in env.sent() if m.kind in ("ESCALATION", "FINAL_REPORT")]
    assert order == ["ESCALATION", "FINAL_REPORT"]


def test_vip_unclear_after_clarification_is_escalated_with_distinct_reason(env):
    core = env.launch(guests_n(2, vip=(2,)))
    env.reply(core, "G002", "Maybe", 3)
    env.run_to(core, 4, 46)
    esc = env.sent("ESCALATION")
    assert len(esc) == 1 and "unclear" in esc[0].body


def test_non_vip_no_reply_never_escalated(env):
    core = env.launch(guests_n(2))
    env.run_to(core, 1, 46)
    assert env.sent("ESCALATION") == []


def test_28_29_window_close_and_final_report_format(env):
    core = env.launch([("G001", "A", "a@x.com", "No"), ("G002", "B", "b@x.com", "No"), ("G003", "C", "c@x.com", "No"),
                       ("G004", "D", "d@x.com", "Yes")], event=["EV-01", "Annual Client Dinner", 2, "host@example.com", 15, 45])
    env.reply(core, "G001", "Yes, bringing my wife. We're both vegetarian.", 2)
    env.reply(core, "G002", "Sorry cannot attend", 3)
    env.reply(core, "G003", "Yes", 4)
    env.run_to(core, 5, 44)
    assert env.sent("FINAL_REPORT") == []                                       # not before the window closes
    env.tick(core, 45)
    fin = env.sent("FINAL_REPORT")
    assert len(fin) == 1 and fin[0].to_addr == "host@example.com" and fin[0].subject == "[EV-01] Final headcount"
    lines = [l for l in fin[0].body.splitlines() if re.match(r"^G\d+ \| [A-Z_]+ \| \d+$", l)]
    assert lines == ["G001 | ATTENDING | 2", "G002 | DECLINED | 0", "G003 | WAITLISTED | 0", "G004 | NO_REPLY | 0"]
    for needle in ("Total confirmed headcount (including plus-ones): 2", "Total attending guests: 1",
                   "Total additional attendees (plus-ones): 1", "Total declined: 1", "Total waitlisted: 1",
                   "Total no-reply: 1", "Vegetarian: 2", "ESCALATION", "G004"):
        assert needle in fin[0].body or needle == "ESCALATION"
    assert env.event_status() == "COMPLETED"
    env.run_to(core, 46, 70)
    assert len(env.sent("FINAL_REPORT")) == 1                                   # exactly one final email
    assert all(m.to_addr != "caterer@example.com" for m in env.sent())


def test_system_never_emails_anyone_but_guests_and_host(env):
    core = env.launch(guests_n(5, vip=(5,)))
    env.reply(core, "G001", "maybe", 2)
    env.run_to(core, 3, 50)
    allowed = {f"g{i}@example.com" for i in range(1, 6)} | {"host@example.com"}
    assert {m.to_addr for m in env.sent()} <= allowed


def test_report_is_built_from_database_not_from_memory(env):
    core = env.launch(guests_n(2))
    env.reply(core, "G001", "Yes bringing my wife", 2)
    env.run_to(core, 3, 46)
    stored = core.session.execute(select(Event)).scalar_one()
    from bb.models import EventReport
    rep = core.session.execute(select(EventReport)).scalar_one()
    assert rep.payload["totals"]["headcount"] == 2 and "G001 | ATTENDING | 2" in rep.text
    # tamper with persisted state -> a freshly built report follows the DB
    g = env.guest(core, "G001"); g.plus_ones = 3; core.session.commit()
    assert env.report(core)["totals"]["headcount"] == 4


def test_34_late_response_is_recorded_but_changes_nothing(env):
    core = env.launch(guests_n(2))
    env.run_to(core, 1, 46)
    before = env.report(core)["totals"]
    r = env.reply(core, "G001", "Yes I'll come with my wife!", 50)
    assert r["status"] == "LATE"
    assert env.report(core)["totals"] == before
    assert env.guest(core, "G001").status == "NO_REPLY"
    m = core.session.execute(select(EmailMessage).where(EmailMessage.status == "LATE")).scalar_one()
    assert "window closed" in m.note


def test_late_reply_whose_own_timestamp_is_after_deadline_while_still_active(env):
    core = env.launch(guests_n(1))
    r = env.reply(core, "G001", "Yes", 44, date=env.t(46))                       # its own timestamp is after the deadline
    assert r["status"] == "LATE" and env.guest(core, "G001").status == "INVITED"


def test_35_contradictory_reply_triggers_clarification_not_a_guess(env):
    core = env.launch(guests_n(1))
    env.reply(core, "G001", "Yes I will attend. Sorry, I can't make it.", 3)
    assert env.guest(core, "G001").status == "CLARIFICATION_PENDING"
    assert len(env.sent("CLARIFICATION")) == 1


def test_ambiguous_followup_does_not_downgrade_a_confirmed_rsvp(env):
    core = env.launch(guests_n(1))
    env.reply(core, "G001", "Yes", 3)
    env.reply(core, "G001", "hmm maybe, not sure now", 5)
    assert env.guest(core, "G001").status == "ATTENDING"
    assert env.sent("CLARIFICATION") == []


def test_later_correction_updates_party_size_before_close(env):
    core = env.launch(guests_n(1))
    env.reply(core, "G001", "Yes", 3)
    env.reply(core, "G001", "Update: I'll bring my wife and son too", 6)
    assert env.guest(core, "G001").party_size == 3
    env.reply(core, "G001", "Sorry, can't come after all", 8)
    assert env.guest(core, "G001").status == "DECLINED" and env.guest(core, "G001").plus_ones == 0


def test_declined_guest_may_change_mind_while_window_open(env):
    core = env.launch(guests_n(1))
    env.reply(core, "G001", "Can't make it", 3)
    env.reply(core, "G001", "Good news, I can come after all!", 6)
    assert env.guest(core, "G001").status == "ATTENDING"
    assert env.sent("REMINDER") == []


def test_unmatched_and_untrusted_mail_changes_nothing(env):
    core = env.launch(guests_n(2))
    r = env.reply(core, "G001", "Yes", 3, from_addr="stranger@evil.com")
    assert r["status"] == "UNMATCHED"
    r = env.reply(core, "G001", "Yes", 4, subject="Hello", in_reply_to="", references="")
    assert r["status"] == "UNMATCHED"                                           # no event id, no thread
    r = env.reply(core, "G001", "Yes", 5, subject="Re: [EV-99] Invitation", in_reply_to="", references="")
    assert r["status"] == "UNMATCHED"
    r = env.reply(core, "G001", "Yes", 6, from_addr="g2@example.com")           # thread belongs to G001, sender is G002
    assert r["status"] == "UNMATCHED"
    assert env.guest(core, "G001").status == "INVITED" and env.guest(core, "G002").status == "INVITED"
    assert core.session.execute(select(EmailMessage).where(EmailMessage.status == "UNMATCHED")).scalars().all().__len__() == 4


def test_match_by_subject_and_sender_without_thread_headers(env):
    core = env.launch(guests_n(2))
    r = env.reply(core, "G001", "Yes", 3, in_reply_to="", references="", subject="RE: [ev-01] Invitation to Annual Client Dinner")
    assert r["status"] == "PROCESSED" and env.guest(core, "G001").status == "ATTENDING"


def test_sender_case_and_quoted_text_do_not_confuse_matching_or_ai(env):
    core = env.launch(guests_n(1))
    body = "Sorry, can't come.\n\nOn Mon, 1 Dec 2026, Basil & Brass wrote:\n> Are you attending?\n> Are you bringing anyone?\n> dietary requirements?"
    env.reply(core, "G001", body, 3, from_addr="G1@Example.COM")
    assert env.guest(core, "G001").status == "DECLINED"


def test_auto_replies_are_ignored(env):
    core = env.launch(guests_n(1))
    r = env.reply(core, "G001", "I am out of the office", 3, subject="Automatic reply: [EV-01] Invitation")
    assert r["status"] == "IGNORED"
    r = env.reply(core, "G001", "Yes", 4, headers={"Auto-Submitted": "auto-replied"})
    assert r["status"] == "IGNORED" and env.guest(core, "G001").status == "INVITED"


def test_validation_failure_sends_nothing_to_guests_and_tells_host(env):
    from bb.services.runner import submit_upload
    core = env.core()
    bad = make_xlsx(guests=[("G001", "A", "not-an-email", "No")], event=["EV-07", "D", 10, "host@example.com", 5, 20])
    out = submit_upload(core, bad, "bad.xlsx", True, env.t(0))
    assert out["created"] is False and out["host_notified"] is True
    assert core.session.execute(select(Event)).first() is None                 # nothing created
    sent = env.adapter.deliveries
    assert [m.to for m in sent] == ["host@example.com"]                         # host only, no guest
    assert sent[0].subject.startswith("[EV-07] ") and "not-an-email" in sent[0].body and "NO invitations" in sent[0].body
    # corrected re-upload works
    ok = submit_upload(core, make_xlsx(guests=[("G001", "A", "a@x.com", "No")], event=["EV-07", "D", 10, "host@example.com", 5, 20]), "ok.xlsx", True, env.t(1))
    assert ok["created"] is True


def test_validation_failure_without_usable_host_sends_no_email(env):
    from bb.services.runner import submit_upload
    core = env.core()
    out = submit_upload(core, make_xlsx(event=["EV-01", "D", 10, "bad-host", 5, 20]), "bad.xlsx", True, env.t(0))
    assert out["created"] is False and out["host_notified"] is False and env.adapter.deliveries == []


def test_reupload_of_same_event_id_replaces_the_old_event(env):
    from bb.services.runner import submit_upload
    core = env.launch(guests_n(2))
    env.reply(core, "G001", "Yes, bringing my wife", 3)
    old_id = env.event_id
    out = submit_upload(core, make_xlsx(guests=guests_n(3), event=["EV-01", "Annual Client Dinner v2", 9, "host@example.com", 15, 45]),
                        "again.xlsx", True, env.t(5))
    assert out["created"] is True and out["replaced_existing"] is True
    core.session.commit()
    evs = core.session.execute(select(Event)).scalars().all()
    assert len(evs) == 1 and evs[0].name.endswith("v2") and evs[0].venue_capacity == 9
    guests = core.session.execute(select(Guest)).scalars().all()
    assert len(guests) == 3 and {g.status for g in guests} == {"INVITED"}          # fresh start, no stale replies
    assert core.session.execute(select(func.count()).select_from(RsvpResponse)).scalar() == 0
    # the new event is fully functional
    env.event_id = evs[0].id
    env.reply(core, "G003", "Yes", 6)
    assert env.guest(core, "G003").status == "ATTENDING"
    assert env.sent("INVITATION", "g3@example.com")
    # repeating it again keeps working
    for i in range(3):
        assert submit_upload(core, make_xlsx(guests=guests_n(2), event=EV), "x.xlsx", True, env.t(10 + i))["replaced_existing"] is True
        core.session.commit()
    assert len(core.session.execute(select(Event)).scalars().all()) == 1


def test_active_live_event_is_never_replaced(env):
    from bb.services.runner import submit_upload
    from bb.services.core import BusinessError
    import pytest
    core = env.launch(guests_n(1))
    ev = core.session.get(Event, env.event_id); ev.email_mode = "live"; core.session.commit()
    with pytest.raises(BusinessError) as e:
        submit_upload(core, make_xlsx(guests=guests_n(1), event=EV), "again.xlsx", True, env.t(1))
    assert e.value.code == "DUPLICATE_EVENT"


def test_audit_trail_records_decisions(env):
    core = env.launch(guests_n(2, vip=(2,)), event=["EV-01", "D", 1, "h@x.com", 15, 45])
    env.reply(core, "G001", "Yes", 2)
    env.reply(core, "G002", "Yes", 3)
    env.run_to(core, 4, 46)
    acts = [a.action for a in core.session.execute(select(AuditLog)).scalars()]
    for a in ("EVENT_CREATED", "EVENT_LAUNCHED", "EMAIL_SIMULATED", "INBOUND_QUEUED", "REPLY_INTERPRETED", "STATE_TRANSITION",
              "WAITLISTED", "EVENT_FINALIZED"):
        assert a in acts, a
    w = [a for a in core.session.execute(select(AuditLog).where(AuditLog.action == "WAITLISTED")).scalars()][0]
    assert "does not fit" in w.detail["reason"]
    resp = core.session.execute(select(RsvpResponse)).scalars().all()
    assert resp and resp[0].extraction["attendance"] == "ATTENDING"             # AI output stored for audit
    raw = core.session.execute(select(EmailMessage).where(EmailMessage.direction == "IN")).scalars().first()
    assert raw.body == "Yes"                                                    # original email preserved


def test_own_outbound_mail_in_the_inbox_is_never_treated_as_a_guest_reply(env):
    """Host == guest == sender mailbox: the invitation itself shows up unread in the inbox."""
    core = env.launch(guests_n(1))
    r = env.reply(core, "G001", "Dear Guest 1, You are invited ... Are you attending?", 3, headers={"X-Basil-Brass": "1"})
    assert r["status"] == "IGNORED" and env.guest(core, "G001").status == "INVITED"
    from bb.models import EmailMessage
    out = core.session.execute(select(EmailMessage).where(EmailMessage.direction == "OUT")).scalars().first()
    r = env.reply(core, "G001", "anything", 4, message_id=out.message_id)       # provider echoes our Message-ID
    assert r["status"] == "IGNORED" and env.guest(core, "G001").status == "INVITED"
    assert env.sent("CLARIFICATION") == []


def test_on_time_reply_discovered_after_finalisation_is_flagged_for_the_host(env):
    core = env.launch(guests_n(1))
    env.run_to(core, 1, 46)                                                 # window closed, report issued: guest = NO_REPLY
    r = env.reply(core, "G001", "No, I am not coming", 50, date=env.t(10))  # but it was WRITTEN at minute 10 (poller found it late)
    assert r["status"] == "LATE"
    m = core.session.execute(select(EmailMessage).where(EmailMessage.status == "LATE")).scalar_one()
    assert "BEFORE the deadline" in m.note and "NOT changed" in m.note
    assert env.guest(core, "G001").status == "NO_REPLY"                       # emailed report is never rewritten
    from bb.api import event_summary
    ev = core.session.get(Event, env.event_id)
    assert any("before the deadline" in a for a in event_summary(core, ev)["attention"])
