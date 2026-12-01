"""Inbound email parsing helpers: strip quoted text, detect auto-replies, extract event code."""
from __future__ import annotations
import re

QUOTE_MARKERS = [
    re.compile(r"^\s*On .{5,200}wrote:\s*$", re.I),
    re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}", re.I),
    re.compile(r"^\s*From:\s.+", re.I),
    re.compile(r"^\s*_{5,}\s*$"),
    re.compile(r"^\s*Sent from my ", re.I),
]
SUBJECT_CODE = re.compile(r"\[([A-Za-z0-9][A-Za-z0-9_-]{0,31})\]")
AUTO_SUBJECT = re.compile(r"^\s*(?:automatic reply|auto[- ]?reply|out of office|undeliverable|delivery status notification|mail delivery failed)", re.I)


def clean_reply_body(body: str) -> str:
    """Keep only what the guest wrote: drop quoted lines (>) and everything after a reply marker."""
    out: list[str] = []
    lines = (body or "").replace("\r\n", "\n").split("\n")
    for i, line in enumerate(lines):
        if any(m.match(line) for m in QUOTE_MARKERS[:3]):
            break
        # "On Mon, ... <x@y> wrote:" wrapped across two lines
        if re.match(r"^\s*On .{3,200}$", line) and i + 1 < len(lines) and re.match(r"^\s*.{0,200}wrote:\s*$", lines[i + 1], re.I):
            break
        if line.lstrip().startswith(">"):
            continue
        out.append(line)
    text = "\n".join(out).strip()
    return text


def event_code_from_subject(subject: str) -> str | None:
    m = SUBJECT_CODE.search(subject or "")
    return m.group(1) if m else None


def is_auto_reply(subject: str, headers: dict | None) -> bool:
    h = {str(k).lower(): str(v).lower() for k, v in (headers or {}).items()}
    if h.get("auto-submitted", "no") not in ("no", ""):
        return True
    if h.get("precedence") in ("bulk", "junk", "list"):
        return True
    if "x-basil-brass" in h:                 # our own outbound message (e.g. host == guest mailbox)
        return True
    if "x-autoreply" in h or "x-autorespond" in h:
        return True
    return bool(AUTO_SUBJECT.match(subject or ""))
