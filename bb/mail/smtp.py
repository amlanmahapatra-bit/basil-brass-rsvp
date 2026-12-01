"""Real SMTP sender + IMAP poller (works with Gmail/Workspace app passwords, Outlook SMTP, SES SMTP, etc.).
Only constructed when EMAIL_PROVIDER=smtp. Real sending additionally needs LIVE_EMAIL_ENABLED=true."""
from __future__ import annotations
import email
import imaplib
import smtplib
import ssl
from email.message import EmailMessage as PyMsg
from email.utils import parsedate_to_datetime, parseaddr, formatdate
from datetime import timezone
from .base import EmailAdapter, OutboundEmail, SendResult, TransientEmailError, PermanentEmailError, InboundEmail


def _clean_header(v: str) -> str:
    return v.replace("\r", " ").replace("\n", " ").strip()


class SmtpAdapter(EmailAdapter):
    name = "smtp"
    simulated = False

    def __init__(self, s):
        missing = [k for k, v in (("SMTP_HOST", s.smtp_host), ("SMTP_USERNAME", s.smtp_username),
                                  ("SMTP_PASSWORD", s.smtp_password), ("SMTP_FROM", s.smtp_from)) if not v]
        if missing:
            raise RuntimeError("EMAIL_PROVIDER=smtp requires: " + ", ".join(missing))
        self.s = s

    def send(self, msg: OutboundEmail) -> SendResult:
        m = PyMsg()
        m["From"] = _clean_header(msg.from_addr or self.s.smtp_from)
        m["To"] = _clean_header(msg.to)
        m["Subject"] = _clean_header(msg.subject)
        m["Message-ID"] = msg.message_id
        m["Date"] = formatdate(localtime=False)
        m["Auto-Submitted"] = "no"
        m["X-Basil-Brass"] = "1"            # lets the inbox poller ignore our own outbound mail
        if msg.in_reply_to:
            m["In-Reply-To"] = msg.in_reply_to
            m["References"] = msg.references or msg.in_reply_to
        m.set_content(msg.body)
        try:
            ctx = ssl.create_default_context()
            if self.s.smtp_use_ssl:
                srv = smtplib.SMTP_SSL(self.s.smtp_host, self.s.smtp_port, timeout=30, context=ctx)
            else:
                srv = smtplib.SMTP(self.s.smtp_host, self.s.smtp_port, timeout=30)
                if self.s.smtp_starttls:
                    srv.starttls(context=ctx)
            with srv:
                srv.login(self.s.smtp_username, self.s.smtp_password)
                srv.send_message(m)
        except smtplib.SMTPRecipientsRefused as exc:
            raise PermanentEmailError(f"recipient refused: {exc}") from exc
        except smtplib.SMTPResponseException as exc:
            if 500 <= exc.smtp_code < 600:
                raise PermanentEmailError(f"SMTP {exc.smtp_code}") from exc
            raise TransientEmailError(f"SMTP {exc.smtp_code}") from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise TransientEmailError(type(exc).__name__) from exc
        return SendResult(provider="smtp", simulated=False, provider_message_id=msg.message_id)

    def fetch_inbound(self, codes: list[str] | None = None, known: set | None = None) -> list[InboundEmail]:
        s = self.s
        if not codes or not (s.imap_host and s.imap_username and s.imap_password):
            return []                       # nothing active => never touch the mailbox
        out: list[InboundEmail] = []
        try:
            box = imaplib.IMAP4_SSL(s.imap_host, s.imap_port, timeout=30)
            box.login(s.imap_username, s.imap_password)
            box.select(s.imap_folder)
            for code in codes[:20]:
                typ, data = box.search(None, "UNSEEN", "SUBJECT", f'"[{code}]"')
                for num in (data[0].split() if typ == "OK" and data and data[0] else [])[:10]:
                    typ, msgdata = box.fetch(num, "(BODY.PEEK[])")
                    if typ != "OK" or not msgdata or not msgdata[0]:
                        continue
                    inbound = _to_inbound(email.message_from_bytes(msgdata[0][1]))
                    if f"[{code}]".lower() not in (inbound.subject or "").lower():
                        continue
                    inbound.headers["_imap_num"] = num.decode()
                    out.append(inbound)
            self._box = box
        except (imaplib.IMAP4.error, OSError) as exc:
            raise TransientEmailError(f"IMAP error: {type(exc).__name__}") from exc
        return out

    def mark_seen(self, imap_num: str) -> None:
        try:
            self._box.store(imap_num, "+FLAGS", "\\Seen")
        except Exception:  # noqa: BLE001
            pass

    def close(self):
        try:
            self._box.logout()
        except Exception:  # noqa: BLE001
            pass


def _to_inbound(m: email.message.Message) -> InboundEmail:
    body = ""
    if m.is_multipart():
        for part in m.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition", "")):
                body = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
                break
    else:
        payload = m.get_payload(decode=True)
        body = payload.decode(m.get_content_charset() or "utf-8", "replace") if payload else ""
    date = None
    try:
        d = parsedate_to_datetime(m["Date"]) if m["Date"] else None
        date = d.astimezone(timezone.utc).replace(tzinfo=None) if d and d.tzinfo else d
    except (TypeError, ValueError):
        date = None
    return InboundEmail(
        message_id=(m["Message-ID"] or "").strip(), from_addr=parseaddr(m["From"] or "")[1].lower(),
        to_addr=parseaddr(m["To"] or "")[1].lower(), subject=str(m["Subject"] or ""), body=body,
        in_reply_to=(m["In-Reply-To"] or "").strip(), references=(m["References"] or "").strip(), date=date,
        headers={k: str(v) for k, v in m.items() if k.lower() in ("auto-submitted", "precedence", "x-autoreply", "x-autorespond", "x-basil-brass")})
