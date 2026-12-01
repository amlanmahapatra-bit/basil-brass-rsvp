"""Sends through the REAL SmtpAdapter to a real SMTP server (aiosmtpd on localhost), end to end:
invitation -> reminder -> final report all travel over the SMTP wire. No third-party network involved."""
import os
import socket
import pytest

aiosmtpd = pytest.importorskip("aiosmtpd")
from aiosmtpd.controller import Controller      # noqa: E402
from aiosmtpd.smtp import AuthResult, LoginPassword   # noqa: E402
from email import message_from_bytes             # noqa: E402
from bb.config import Settings                   # noqa: E402
from bb.mail.smtp import SmtpAdapter             # noqa: E402
from bb.mail.base import OutboundEmail, TransientEmailError   # noqa: E402
from conftest import Env, guests_n               # noqa: E402


class Box:
    def __init__(self):
        self.msgs = []

    async def handle_DATA(self, server, session, envelope):
        self.msgs.append((envelope.mail_from, list(envelope.rcpt_tos), message_from_bytes(envelope.content)))
        return "250 OK"


def _auth(server, session, envelope, mechanism, auth_data):
    ok = isinstance(auth_data, LoginPassword) and auth_data.login == b"user" and auth_data.password == b"pw"
    return AuthResult(success=ok, handled=True)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def smtp_server():
    box, port = Box(), free_port()
    ctl = Controller(box, hostname="127.0.0.1", port=port, authenticator=_auth, auth_required=True, auth_require_tls=False)
    ctl.start()
    yield box, port
    ctl.stop()


def settings(port, password="pw"):
    return Settings.from_env().__class__(**{**Settings.from_env().__dict__, "email_provider": "smtp", "live_email_enabled": True,
                                            "smtp_host": "127.0.0.1", "smtp_port": port, "smtp_username": "user",
                                            "smtp_password": password, "smtp_from": "rsvp@basilbrass.test", "smtp_starttls": False})


def test_adapter_delivers_a_real_message_over_smtp(smtp_server):
    box, port = smtp_server
    a = SmtpAdapter(settings(port))
    res = a.send(OutboundEmail(to="guest@example.com", subject="[EV-01] Invitation to Dinner", body="Hello", message_id="<m1@basilbrass.test>"))
    assert res.simulated is False and res.provider == "smtp"
    assert len(box.msgs) == 1
    sender, rcpts, m = box.msgs[0]
    assert rcpts == ["guest@example.com"] and m["Subject"] == "[EV-01] Invitation to Dinner" and m["Message-ID"] == "<m1@basilbrass.test>"
    assert m["From"] == "rsvp@basilbrass.test"


def test_wrong_password_and_dead_server_are_classified(smtp_server):
    box, port = smtp_server
    with pytest.raises(Exception):
        SmtpAdapter(settings(port, password="nope")).send(OutboundEmail(to="g@example.com", subject="s", body="b", message_id="<x@y>"))
    with pytest.raises(TransientEmailError):
        SmtpAdapter(settings(free_port())).send(OutboundEmail(to="g@example.com", subject="s", body="b", message_id="<x@y>"))


def test_header_injection_is_neutralised(smtp_server):
    box, port = smtp_server
    SmtpAdapter(settings(port)).send(OutboundEmail(to="g@example.com", subject="Hi\r\nBcc: attacker@evil.com", body="b", message_id="<h@y>"))
    _, rcpts, m = box.msgs[0]
    assert rcpts == ["g@example.com"] and m["Bcc"] is None


def test_whole_workflow_over_real_smtp(smtp_server):
    """Same business flow as the mock tests, but every email physically crosses an SMTP connection."""
    box, port = smtp_server
    env = Env(adapter=SmtpAdapter(settings(port)))
    core = env.launch(guests_n(2, vip=(2,)), event=["EV-SM", "SMTP Dinner", 5, "host@example.com", 15, 45])
    env.event_id = env.event_id
    assert len(box.msgs) == 2 and all(m["Subject"].startswith("[EV-SM] Invitation") for _, _, m in box.msgs)
    env.reply(core, "G001", "Yes, bringing my wife", 3)
    env.run_to(core, 4, 46)
    subjects = [m["Subject"] for _, _, m in box.msgs]
    assert any(s.startswith("[EV-SM] Reminder") for s in subjects)
    assert "[EV-SM] ESCALATION [G002]" in subjects and subjects[-1] == "[EV-SM] Final headcount"
    final = [m for _, _, m in box.msgs if m["Subject"] == "[EV-SM] Final headcount"][0]
    assert final["To"] == "host@example.com" and "G001 | ATTENDING | 2" in final.get_payload(decode=True).decode()
    # real provider => status SENT, not SIMULATED
    from bb.models import EmailMessage
    from sqlalchemy import select
    st = {r.status for r in core.session.execute(select(EmailMessage).where(EmailMessage.direction == "OUT")).scalars()}
    assert st == {"SENT"}
    assert "caterer" not in {r for rc in (x[1] for x in box.msgs) for r in rc}
