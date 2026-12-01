"""Gmail API adapter (OAuth 2.0 refresh-token flow, plain HTTPS - no Google SDK needed).

Needs: GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN (scope https://www.googleapis.com/auth/gmail.modify)
and GMAIL_SENDER (the authenticated mailbox). Sends with users.messages.send, reads replies with users.messages.list/get
(unread INBOX), marks them read only after they were stored."""
from __future__ import annotations
import base64
import email
import time
from email.message import EmailMessage as PyMsg
from email.utils import formatdate
import httpx
from .base import EmailAdapter, OutboundEmail, SendResult, TransientEmailError, PermanentEmailError, InboundEmail
from .smtp import _to_inbound, _clean_header

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailApiAdapter(EmailAdapter):
    name = "gmail"
    simulated = False

    def __init__(self, settings, transport: httpx.BaseTransport | None = None):
        if not settings.gmail_configured:
            raise RuntimeError("Gmail needs GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN and GMAIL_SENDER")
        self.s = settings
        self._http = httpx.Client(timeout=20, transport=transport)
        self._token = ""
        self._exp = 0.0

    # ---- auth --------------------------------------------------------------
    def _access_token(self, force: bool = False) -> str:
        if self._token and not force and time.time() < self._exp - 60:
            return self._token
        try:
            r = self._http.post(TOKEN_URL, data={"client_id": self.s.google_client_id, "client_secret": self.s.google_client_secret,
                                                 "refresh_token": self.s.google_refresh_token, "grant_type": "refresh_token"})
        except httpx.HTTPError as exc:
            raise TransientEmailError(f"token endpoint unreachable: {type(exc).__name__}") from exc
        if r.status_code >= 500 or r.status_code == 429:
            raise TransientEmailError(f"token endpoint {r.status_code}")
        if r.status_code != 200:
            err = r.json().get("error", "") if r.headers.get("content-type", "").startswith("application/json") else ""
            raise PermanentEmailError(f"Google rejected the OAuth credentials ({err or r.status_code}); re-create the refresh token")
        j = r.json()
        self._token, self._exp = j["access_token"], time.time() + int(j.get("expires_in", 3600))
        return self._token

    def _call(self, method: str, path: str, **kw) -> httpx.Response:
        for attempt in (1, 2):
            try:
                r = self._http.request(method, API + path, headers={"Authorization": f"Bearer {self._access_token(force=attempt == 2)}"}, **kw)
            except httpx.HTTPError as exc:
                raise TransientEmailError(f"Gmail API unreachable: {type(exc).__name__}") from exc
            if r.status_code == 401 and attempt == 1:
                continue                       # expired token: refresh once and retry
            return r
        return r

    # ---- send --------------------------------------------------------------
    def send(self, msg: OutboundEmail) -> SendResult:
        m = PyMsg()
        m["From"] = _clean_header(self.s.gmail_sender)
        m["To"] = _clean_header(msg.to)
        m["Subject"] = _clean_header(msg.subject)
        m["Message-ID"] = msg.message_id
        m["Date"] = formatdate(localtime=False)
        m["X-Basil-Brass"] = "1"            # lets the inbox poller ignore our own outbound mail
        if msg.in_reply_to:
            m["In-Reply-To"] = msg.in_reply_to
            m["References"] = msg.references or msg.in_reply_to
        m.set_content(msg.body)
        raw = base64.urlsafe_b64encode(m.as_bytes()).decode()
        r = self._call("POST", "/messages/send", json={"raw": raw})
        if r.status_code == 200:
            return SendResult(provider="gmail", simulated=False, provider_message_id=r.json().get("id", ""))
        if r.status_code in (429, 500, 502, 503, 504) or (r.status_code == 403 and "rateLimit" in r.text):
            raise TransientEmailError(f"Gmail API {r.status_code}")
        raise PermanentEmailError(f"Gmail API {r.status_code}: {_reason(r)}")

    # ---- receive -----------------------------------------------------------
    def fetch_inbound(self, codes: list[str] | None = None) -> list[InboundEmail]:
        if not codes:
            return []                       # nothing active => never touch the mailbox
        terms = " OR ".join(f'subject:"{c}"' for c in codes[:20])
        r = self._call("GET", "/messages", params={"q": f"in:inbox is:unread newer_than:14d ({terms})", "maxResults": 10})
        if r.status_code != 200:
            raise TransientEmailError(f"Gmail list {r.status_code}")
        wanted = [f"[{c}]".lower() for c in codes]
        out: list[InboundEmail] = []
        for item in r.json().get("messages", []):
            g = self._call("GET", f"/messages/{item['id']}", params={"format": "raw"})
            if g.status_code != 200:
                continue
            raw = base64.urlsafe_b64decode(g.json()["raw"] + "==")
            inbound = _to_inbound(email.message_from_bytes(raw))
            if not any(w in (inbound.subject or "").lower() for w in wanted):
                continue                    # Gmail tokenises loosely; keep only exact [EVENT-ID] subjects
            inbound.headers["_imap_num"] = item["id"]       # reuse the poller's 'mark seen' hook
            out.append(inbound)
        return out

    def mark_seen(self, msg_id: str) -> None:
        try:
            self._call("POST", f"/messages/{msg_id}/modify", json={"removeLabelIds": ["UNREAD"]})
        except Exception:      # noqa: BLE001
            pass

    def close(self):
        pass


def _reason(r: httpx.Response) -> str:
    try:
        return r.json()["error"]["message"][:200]
    except Exception:          # noqa: BLE001
        return r.text[:200]
