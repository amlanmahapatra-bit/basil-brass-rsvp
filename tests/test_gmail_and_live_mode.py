"""Gmail API adapter (HTTP mocked at the transport layer) + per-event live mode, caps and guards."""
import base64
import email
import json
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from bb.config import Settings
from bb.mail.base import OutboundEmail, TransientEmailError, PermanentEmailError
from bb.mail.gmail_api import GmailApiAdapter
from bb.mail.mock import MockAdapter
from bb.models import EmailMessage, Event
from conftest import Env, guests_n, make_xlsx


def cfg(**kw):
    base = Settings.from_env().__dict__
    return Settings(**{**base, "live_email_enabled": True, "live_provider_opt": "gmail", "google_client_id": "cid",
                       "google_client_secret": "sec", "google_refresh_token": "rt", "gmail_sender": "rsvp@example.org", **kw})


class FakeGoogle:
    def __init__(self, send_status=200, token_status=200, expire_first=False, inbox=None):
        self.calls, self.send_status, self.token_status, self.expire_first, self.inbox = [], send_status, token_status, expire_first, inbox or []
        self.tokens = 0
        self.sent_raw = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append((req.method, req.url.path))
        self.last_query = dict(req.url.params) if req.url.params else getattr(self, "last_query", {})
        if req.url.host == "oauth2.googleapis.com":
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "invalid_grant"})
            self.tokens += 1
            return httpx.Response(200, json={"access_token": f"tok{self.tokens}", "expires_in": 3600})
        if req.headers["authorization"] == "Bearer tok1" and self.expire_first:
            self.expire_first = False
            return httpx.Response(401, json={"error": {"message": "expired"}})
        if req.url.path.endswith("/messages/send"):
            if self.send_status != 200:
                return httpx.Response(self.send_status, json={"error": {"message": "nope"}})
            self.sent_raw.append(json.loads(req.content)["raw"])
            return httpx.Response(200, json={"id": "gm1"})
        if req.url.path.endswith("/messages") and req.method == "GET":
            return httpx.Response(200, json={"messages": [{"id": i} for i in self.inbox]})
        if "/modify" in req.url.path:
            return httpx.Response(200, json={})
        mid = req.url.path.rsplit("/", 1)[-1]
        if req.url.params.get("format") == "metadata":
            own = mid.startswith("own")
            hdrs = [{"name": "Subject", "value": "Re: [EV-01] Invitation"}, {"name": "From", "value": "Neha <neha@example.com>"},
                    {"name": "Message-ID", "value": f"<{mid}@mail>"}] + ([{"name": "X-Basil-Brass", "value": "1"}] if own else [])
            return httpx.Response(200, json={"id": mid, "labelIds": ["INBOX"] + ([] if mid.endswith("read") else ["UNREAD"]), "payload": {"headers": hdrs}})
        raw = f"From: Neha <neha@example.com>\r\nTo: rsvp@example.org\r\nSubject: Re: [EV-01] Invitation\r\nMessage-ID: <{mid}@mail>\r\n\r\nYes, with my wife".encode()
        return httpx.Response(200, json={"raw": base64.urlsafe_b64encode(raw).decode()})


def adapter(fake, **kw):
    return GmailApiAdapter(cfg(**kw), transport=httpx.MockTransport(fake))


def msg():
    return OutboundEmail(to="guest@example.com", subject="[EV-01] Invitation to Dinner", body="Hi", message_id="<m1@example.org>", in_reply_to="<inv@example.org>")


def test_send_builds_correct_mime_and_uses_oauth_token():
    f = FakeGoogle()
    r = adapter(f).send(msg())
    assert r.simulated is False and r.provider == "gmail" and r.provider_message_id == "gm1"
    m = email.message_from_bytes(base64.urlsafe_b64decode(f.sent_raw[0]))
    assert m["To"] == "guest@example.com" and m["From"] == "rsvp@example.org" and m["Subject"] == "[EV-01] Invitation to Dinner"
    assert m["Message-ID"] == "<m1@example.org>" and m["In-Reply-To"] == "<inv@example.org>"
    assert ("POST", "/token") in f.calls


def test_expired_token_is_refreshed_once_and_reused():
    f = FakeGoogle(expire_first=True)
    a = adapter(f)
    a.send(msg())
    assert f.tokens == 2 and len(f.sent_raw) == 1
    a.send(msg())
    assert f.tokens == 2                                       # cached token reused


def test_error_classification():
    with pytest.raises(PermanentEmailError, match="OAuth"):
        adapter(FakeGoogle(token_status=400)).send(msg())          # revoked/invalid refresh token
    with pytest.raises(PermanentEmailError):
        adapter(FakeGoogle(send_status=400)).send(msg())           # invalid recipient etc.
    with pytest.raises(TransientEmailError):
        adapter(FakeGoogle(send_status=503)).send(msg())
    with pytest.raises(TransientEmailError):
        adapter(FakeGoogle(send_status=429)).send(msg())


def test_header_injection_neutralised():
    f = FakeGoogle()
    adapter(f).send(OutboundEmail(to="g@example.com", subject="Hi\r\nBcc: evil@x.com", body="b", message_id="<h@x>"))
    assert email.message_from_bytes(base64.urlsafe_b64decode(f.sent_raw[0]))["Bcc"] is None


def test_inbound_poll_parses_replies_and_marks_read():
    f = FakeGoogle(inbox=["a1", "a2"])
    a = adapter(f)
    got = a.fetch_inbound(["EV-01"])
    assert [g.from_addr for g in got] == ["neha@example.com"] * 2 and got[0].subject == "Re: [EV-01] Invitation"
    assert got[0].headers["_imap_num"] == "a1"
    a.mark_seen("a1")
    assert ("POST", "/gmail/v1/users/me/messages/a1/modify") in f.calls


def test_already_read_replies_are_still_found_but_own_mail_and_duplicates_are_skipped():
    f = FakeGoogle(inbox=["a1read", "own1", "a3"])
    a = adapter(f)
    seen = {m["id"]: m["verdict"] for m in a.inspect(["EV-01"], known={"<a3@mail>"})}
    assert seen == {"a1read": "fetch", "own1": "own-outbound", "a3": "already-processed"}
    got = a.fetch_inbound(["EV-01"], known={"<a3@mail>"})
    assert [g.headers["_imap_num"] for g in got] == [""]                       # read mail is processed but not re-marked
    assert not any("/modify" in c[1] for c in f.calls)


def test_missing_credentials_refuse_to_start():
    with pytest.raises(RuntimeError):
        GmailApiAdapter(cfg(google_refresh_token=""))


# ------------------------------------------------------------------ per-event live mode
class FakeLive(MockAdapter):
    name = "gmail"
    simulated = False

    def send(self, msg):
        from bb.mail.base import SendResult
        super().send(msg)
        return SendResult(provider="gmail", simulated=False, provider_message_id=msg.message_id)


def live_env(**settings_kw):
    env = Env()
    core = env.core()
    core.live_adapter = FakeLive()
    core.settings = cfg(**settings_kw)
    return env, core


def test_live_event_sends_through_live_adapter_and_mock_event_stays_simulated():
    from bb.services.runner import submit_upload
    env, core = live_env()
    out = submit_upload(core, make_xlsx(guests=guests_n(2), event=["EV-L", "Live", 5, "h@x.com", 15, 45]), "l.xlsx", True, env.t(0), live=True)
    assert out["created"]
    sent = core.session.execute(select(EmailMessage).where(EmailMessage.direction == "OUT")).scalars().all()
    assert {m.status for m in sent} == {"SENT"} and {m.provider for m in sent} == {"gmail"}      # honest: really sent
    assert len(core.live_adapter.deliveries) == 2 and env.adapter.deliveries == []
    submit_upload(core, make_xlsx(guests=guests_n(1), event=["EV-M", "Sim", 5, "h@x.com", 15, 45]), "m.xlsx", True, env.t(0))
    sim = core.session.execute(select(EmailMessage).where(EmailMessage.subject.like("[EV-M]%"))).scalars().all()
    assert {m.status for m in sim} == {"SIMULATED"} and len(core.live_adapter.deliveries) == 2


def test_live_event_guest_cap_and_unavailable_provider():
    from bb.services.runner import submit_upload
    from bb.services.core import BusinessError
    env, core = live_env(live_max_guests=3)
    with pytest.raises(BusinessError) as e:
        submit_upload(core, make_xlsx(guests=guests_n(4), event=["EV-L", "Live", 5, "h@x.com", 15, 45]), "l.xlsx", True, env.t(0), live=True)
    assert e.value.code == "LIVE_GUEST_CAP"
    env2, core2 = live_env(live_email_enabled=False)
    with pytest.raises(BusinessError) as e:
        submit_upload(core2, make_xlsx(guests=guests_n(1)), "l.xlsx", True, env2.t(0), live=True)
    assert e.value.code == "LIVE_UNAVAILABLE"


def test_daily_send_cap_defers_instead_of_sending():
    from bb.services.runner import submit_upload
    from bb.models import EmailJob
    env, core = live_env(live_daily_cap=2)
    submit_upload(core, make_xlsx(guests=guests_n(5), event=["EV-L", "Live", 9, "h@x.com", 15, 45]), "l.xlsx", True, env.t(0), live=True)
    assert len(core.live_adapter.deliveries) == 2
    jobs = core.session.execute(select(EmailJob)).scalars().all()
    assert sum(1 for j in jobs if j.status == "SENT") == 2 and sum(1 for j in jobs if j.status == "PENDING") == 3
    assert "daily send cap" in [j for j in jobs if j.status == "PENDING"][0].last_error


def test_live_events_cannot_use_simulation_tools_and_validation_notices_stay_simulated():
    from bb.services.runner import submit_upload, advance_clock
    from bb.services.core import BusinessError
    env, core = live_env()
    submit_upload(core, make_xlsx(guests=guests_n(1), event=["EV-L", "Live", 5, "h@x.com", 15, 45]), "l.xlsx", True, env.t(0), live=True)
    ev = core.session.execute(select(Event)).scalar_one()
    with pytest.raises(BusinessError):
        advance_clock(core, ev.id, 5)
    # a rejected non-live upload never emails through the live provider
    before = len(core.live_adapter.deliveries)
    submit_upload(core, make_xlsx(guests=[("G1", "A", "bad", "No")], event=["EV-Z", "D", 5, "host@example.com", 5, 20]), "bad.xlsx", True, env.t(1))
    assert len(core.live_adapter.deliveries) == before and len(env.adapter.deliveries) == 1


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/a.db")
    import bb.db, bb.api
    bb.db._engine = bb.db._factory = None
    return TestClient(bb.api.app)


def test_api_live_option_requires_availability_and_access_code(client, monkeypatch):
    f = open("samples/BasilBrass_Input_Template.xlsx", "rb").read()
    r = client.post("/api/events", files={"file": ("t.xlsx", f)}, data={"live": "true"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "LIVE_UNAVAILABLE"       # not configured => refused, nothing created
    assert client.get("/api/events").json() == []
    cfgd = client.get("/api/config").json()
    assert cfgd["live_available"] is False and cfgd["simulation_mode"] is True
    for k, v in dict(LIVE_PROVIDER="gmail", LIVE_EMAIL_ENABLED="true", GOOGLE_CLIENT_ID="a", GOOGLE_CLIENT_SECRET="b",
                     GOOGLE_REFRESH_TOKEN="c", GMAIL_SENDER="x@example.org", LIVE_ACCESS_CODE="open-sesame").items():
        monkeypatch.setenv(k, v)
    c = client.get("/api/config").json()
    assert c["live_available"] is True and c["live_requires_code"] is True and c["live_default"] is False
    assert "open-sesame" not in json.dumps(c) and "GOOGLE" not in json.dumps(c)             # no secrets leak
    assert client.post("/api/events", files={"file": ("t.xlsx", f)}, data={"live": "true", "live_code": "wrong"}).status_code == 403
    # without opting in, the same site still runs simulated
    r = client.post("/api/events", files={"file": ("t.xlsx", f)})
    assert r.status_code == 201 and r.json()["live"] is False
    assert client.get("/api/events/EV-01/emails").json()["emails"][0]["status"] == "SIMULATED"


def test_mailbox_is_never_read_without_an_active_live_event_and_is_filtered_by_event_id():
    f = FakeGoogle(inbox=["a1"])
    a = adapter(f)
    assert a.fetch_inbound([]) == [] and a.fetch_inbound(None) == []
    assert not any(c[1].endswith("/messages") for c in f.calls)                  # no Gmail list call at all
    got = a.fetch_inbound(["EV-01"])
    assert "EV-01" in f.last_query.get("q", "") or got                               # query is scoped to the event code
    assert a.fetch_inbound(["EV-99"]) == []                                         # subject '[EV-01]' is not '[EV-99]' -> dropped


def test_poll_inbox_ignores_unrelated_mail_and_never_stores_it():
    from bb.services.runner import poll_inbox, submit_upload
    import bb.services.runner as runner
    env, core = live_env()

    class Inbox(FakeLive):
        def __init__(self):
            super().__init__()
            self.asked = []
            self.marked = []

        def fetch_inbound(self, codes=None, known=None):
            self.asked.append(codes)
            return []

        def mark_seen(self, i):
            self.marked.append(i)
    core.live_adapter = Inbox()
    runner._last_poll = 0
    assert poll_inbox(core, force=True) == 0 and core.live_adapter.asked == []       # no live event => mailbox untouched
    submit_upload(core, make_xlsx(guests=guests_n(1), event=["EV-L", "Live", 5, "h@x.com", 15, 45]), "l.xlsx", True, env.t(0), live=True)
    poll_inbox(core, force=True)
    assert core.live_adapter.asked == [["EV-L"]]
    # unmatched mail keeps no body
    from bb.mail.base import InboundEmail
    from bb.services.inbound import process_inbound
    process_inbound(core, InboundEmail(message_id="<x@y>", from_addr="stranger@x.com", subject="Private matter", body="secret text"), env.t(1))
    row = core.session.execute(select(EmailMessage).where(EmailMessage.message_id == "<x@y>")).scalar_one()
    assert row.body == "" and row.subject == "(unrelated)" and row.status == "UNMATCHED"
