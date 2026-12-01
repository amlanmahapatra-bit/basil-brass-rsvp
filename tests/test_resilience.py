"""Idempotency, outages, restarts and concurrency (scenarios 30-33, 36)."""
import threading
from datetime import timedelta
from sqlalchemy import select, func
from bb.models import EmailJob, EmailMessage, Event, Guest, RsvpResponse
from bb.services.inbound import process_inbound
from bb.services.jobs import claim, process_jobs
from bb.services.runner import inbound_from_guest
from conftest import Env, guests_n


def _inbound(env, core, code, body, minute, mid=None):
    g = core.session.execute(select(Guest).where(Guest.guest_code == code)).scalar_one()
    m = inbound_from_guest(core, env.event_id, g.id, body, env.t(minute), mid)
    core.session.commit()
    return m


def test_30_duplicate_webhook_is_processed_once(env):
    core = env.launch(guests_n(2))
    m = _inbound(env, core, "G001", "Yes, bringing my wife", 3, "<same-id@provider>")
    assert process_inbound(core, m, env.t(3))["status"] == "PROCESSED"
    assert process_inbound(core, m, env.t(3))["status"] == "DUPLICATE"
    assert process_inbound(core, m, env.t(4))["status"] == "DUPLICATE"
    assert core.session.execute(select(func.count()).select_from(RsvpResponse)).scalar() == 1
    assert env.guest(core, "G001").plus_ones == 1


def test_30b_duplicate_webhook_concurrent_delivery(env):
    core = env.launch(guests_n(1))
    m = _inbound(env, core, "G001", "Yes", 3, "<race@provider>")
    results = []

    def go():
        c = env.core()
        try:
            results.append(process_inbound(c, m, env.t(3))["status"])
        finally:
            c.session.close()
    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert results.count("PROCESSED") == 1 and results.count("DUPLICATE") == 7
    assert env.sent("INVITATION")  # sanity


def test_31_duplicate_background_job_sends_once(env):
    core = env.launch(guests_n(5))
    # launch() already ticked once; re-queue is impossible (idempotency key) and re-running is harmless
    errs = []

    def go():
        c = env.core()
        try:
            process_jobs(c, env.t(1))
        except Exception as e:     # noqa: BLE001
            errs.append(e)
        finally:
            c.session.close()
    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errs
    assert len(env.sent("INVITATION")) == 5
    assert len({m.to_addr for m in env.sent("INVITATION")}) == 5


def test_31b_second_claim_of_same_job_fails_and_message_level_dedupe(env):
    env_ = env
    from bb.services.runner import submit_upload
    from conftest import make_xlsx
    core = env_.core()
    submit_upload(core, make_xlsx(guests=guests_n(1)), "t.xlsx", False, env_.t(0))
    ev = core.session.execute(select(Event)).scalar_one(); env_.event_id = ev.id
    from bb.services.events import launch_event
    launch_event(core, ev.id, env_.t(0)); core.session.commit()
    job = core.session.execute(select(EmailJob)).scalar_one()
    assert claim(core, job.id, env_.t(0)) is True
    assert claim(core, job.id, env_.t(0)) is False            # lease held: no second worker may take it
    # simulate: provider accepted the mail but the worker died before marking the job done -> lease expires
    from bb.services.jobs import execute
    job = core.session.get(EmailJob, job.id)
    assert execute(core, job, env_.t(0)) == "SENT"
    job = core.session.get(EmailJob, job.id); job.status = "IN_PROGRESS"; job.locked_until = env_.t(-10); core.session.commit()
    process_jobs(core, env_.t(5))
    assert len(env_.sent("INVITATION")) == 1                    # message-level idempotency key blocks the resend
    assert len(env_.adapter.deliveries) == 1


def test_32_provider_outage_retries_then_delivers_exactly_once(env):
    env.adapter.outage = True
    core = env.launch(guests_n(3))
    assert env.sent("INVITATION") == []                          # nothing falsely recorded as sent
    jobs = core.session.execute(select(EmailJob)).scalars().all()
    assert {j.status for j in jobs} == {"PENDING"} and all(j.attempts == 1 for j in jobs)
    env.tick(core, 0.2)                                          # still down, 12s < 30s backoff -> no extra attempts
    assert all(j.attempts == 1 for j in core.session.execute(select(EmailJob)).scalars())
    env.adapter.outage = False
    env.tick(core, 2)
    assert len(env.sent("INVITATION")) == 3
    env.run_to(core, 3, 10)
    assert len(env.sent("INVITATION")) == 3


def test_32b_persistent_outage_ends_as_visible_failure_not_silent_loss(env):
    env.adapter.outage = True
    core = env.launch(guests_n(1))
    for m in range(1, 40):
        env.tick(core, m)
        if env.guest(core, "G001").initial_sent_at is None and core.session.execute(select(EmailJob)).scalar_one().status == "DEAD":
            break
    job = core.session.execute(select(EmailJob)).scalar_one()
    assert job.status == "DEAD" and job.attempts == job.max_attempts
    failed = core.session.execute(select(EmailMessage).where(EmailMessage.status == "FAILED")).scalars().all()
    assert len(failed) == 1 and "gave up" in failed[0].error
    from bb.api import event_summary
    ev = core.session.get(Event, env.event_id)
    assert any("failed to send" in a for a in event_summary(core, ev)["attention"])


def test_32c_permanent_rejection_is_not_retried_and_does_not_block_others(env):
    env.adapter.reject.add("g2@example.com")
    core = env.launch(guests_n(3))
    assert {m.to_addr for m in env.sent("INVITATION")} == {"g1@example.com", "g3@example.com"}
    j = core.session.execute(select(EmailJob).where(EmailJob.guest_id == env.guest(core, "G002").id)).scalar_one()
    assert j.status == "DEAD" and j.attempts == 1
    assert core.session.execute(select(EmailMessage).where(EmailMessage.status == "FAILED")).scalars().all()[0].to_addr == "g2@example.com"


def test_33_restart_mid_process_resumes_from_database_state(env):
    core = env.launch(guests_n(3))
    env.run_to(core, 1, 16)                                      # reminder #1 sent for everyone
    assert len(env.sent("REMINDER")) == 3
    core.session.close()                                         # "server restart": brand-new objects, same database
    fresh = env.core()
    assert len(env.sent("REMINDER")) == 3
    env.tick(fresh, 17)
    assert len(env.sent("REMINDER")) == 3                        # no duplicate after restart
    env.tick(fresh, 31)
    assert len(env.sent("REMINDER")) == 6                        # second reminder still happens
    env.run_to(fresh, 32, 46)
    assert env.event_status() == "COMPLETED" and len(env.sent("FINAL_REPORT")) == 1


def test_33b_crash_between_receiving_and_interpreting_is_recovered(env):
    core = env.launch(guests_n(1))
    m = _inbound(env, core, "G001", "Yes, with my husband", 3)
    from bb.services import inbound as ib
    real = ib._interpret_and_apply
    ib._interpret_and_apply = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("worker crashed"))
    try:
        try:
            process_inbound(core, m, env.t(3))
        except RuntimeError:
            core.session.rollback()
    finally:
        ib._interpret_and_apply = real
    stored = core.session.execute(select(EmailMessage).where(EmailMessage.direction == "IN")).scalar_one()
    assert stored.status == "QUEUED" and env.guest(core, "G001").status == "INVITED"
    env.tick(core, 5)                                            # next tick sweeps the orphaned reply
    assert env.guest(core, "G001").status == "ATTENDING" and env.guest(core, "G001").party_size == 2
    env.tick(core, 6)
    assert core.session.execute(select(func.count()).select_from(RsvpResponse)).scalar() == 1


def test_one_job_failing_unexpectedly_does_not_stop_the_batch(env):
    core = env.launch(guests_n(3))
    orig = env.adapter.send
    calls = {"n": 0}

    def flaky(msg):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("boom")
        return orig(msg)
    env.adapter.send = flaky
    core2 = env.launch.__self__.core()
    env.tick(core2, 1)
    env.adapter.send = orig
    env.tick(core2, 2)
    env.tick(core2, 3)
    env.tick(core2, 4)
    assert len({m.to_addr for m in env.sent("INVITATION")}) == 3


def test_36_concurrent_replies_competing_for_final_seat(tmp_path):
    for round_ in range(3):
        (tmp_path / f"r{round_}").mkdir()
        env = Env(tmp_path=str(tmp_path / f"r{round_}"))
        core = env.launch(guests_n(12, vip=(9,)), event=["EV-01", "D", 3, "h@x.com", 15, 45])
        msgs = []
        for i in range(1, 13):
            code = f"G{i:03d}"
            body = "Yes, bringing my wife" if i == 1 else "Yes"
            # original timestamps: G012 wrote first (minute 1) ... G001 last; VIP G009 is in the middle
            msgs.append(_inbound(env, core, code, body, 13 - i))
        core.session.close()
        threads = []

        def go(m):
            c = env.core()
            try:
                process_inbound(c, m, env.t(20))
            finally:
                c.session.close()
        for m in msgs:
            threads.append(threading.Thread(target=go, args=(m,)))
        [t.start() for t in threads]; [t.join() for t in threads]
        c = env.core()
        gs = {g.guest_code: g for g in c.session.execute(select(Guest)).scalars()}
        seated = {k: g.party_size for k, g in gs.items() if g.status == "ATTENDING"}
        assert sum(seated.values()) <= 3                                  # never overbooked, whatever the thread order
        assert "G009" in seated                                           # VIP wins first
        # remaining 2 seats go to the earliest *original* timestamps: G012 (min 1) and G011 (min 2)
        assert set(seated) == {"G009", "G012", "G011"}
        assert sum(1 for g in gs.values() if g.status == "WAITLISTED") == 9
        assert c.session.execute(select(func.count()).select_from(RsvpResponse)).scalar() == 12
        c.session.close()
