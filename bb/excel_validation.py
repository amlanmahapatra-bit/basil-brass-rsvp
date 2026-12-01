"""Workbook parsing + whole-file validation. Nothing is persisted or sent from here.

The uploaded template is the source of truth:
  Sheet "Guests": guest_id | name | email | vip
  Sheet "Event" : event_id | event_name | venue_capacity | host_email | reminder_gap_minutes | rsvp_window_minutes
"""
from __future__ import annotations
import io
import re
import zipfile
from dataclasses import dataclass, field, asdict
from typing import Any

GUEST_COLS = ["guest_id", "name", "email", "vip"]
EVENT_COLS = ["event_id", "event_name", "venue_capacity", "host_email", "reminder_gap_minutes", "rsvp_window_minutes"]

EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")
CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
YES = {"yes", "y", "true", "1", "vip"}
NO = {"no", "n", "false", "0", ""}
MAX_UNCOMPRESSED = 30 * 1024 * 1024
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass
class Issue:
    code: str
    message: str
    sheet: str = ""
    row: int | None = None
    column: str = ""

    def to_dict(self):
        return asdict(self)


@dataclass
class ParsedGuest:
    guest_code: str
    name: str
    email: str
    is_vip: bool
    row: int


@dataclass
class ParsedEvent:
    event_code: str
    name: str
    venue_capacity: int
    host_email: str
    reminder_gap_minutes: int
    rsvp_window_minutes: int


@dataclass
class ValidationResult:
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)
    event: ParsedEvent | None = None
    guests: list[ParsedGuest] = field(default_factory=list)
    host_email_hint: str = ""     # best-effort host address (only if it is itself a valid address)
    event_code_hint: str = ""

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "errors": [e.to_dict() for e in self.errors],
            "warnings": [w.to_dict() for w in self.warnings],
            "event": asdict(self.event) if self.event else None,
            "guests": [asdict(g) for g in self.guests],
            "guest_count": len(self.guests),
            "vip_count": sum(1 for g in self.guests if g.is_vip),
        }


def _norm(s: Any) -> str:
    return re.sub(r"[\s\-]+", "_", str(s).strip().lower()) if s is not None else ""


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return CTRL_RE.sub("", str(v)).strip()


def _as_int(v: Any) -> int | None:
    """Strict positive-integer parse. Accepts 60, 60.0, "60". Rejects bool, 60.5, "sixty", "".."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return int(v) if v.is_integer() else None
    s = str(v).strip()
    if re.fullmatch(r"[+-]?\d+", s):
        return int(s)
    if re.fullmatch(r"[+-]?\d+\.0+", s):
        return int(float(s))
    return None


def is_valid_email(e: str) -> bool:
    return bool(e) and len(e) <= 254 and bool(EMAIL_RE.match(e)) and ".." not in e


def validate_workbook(data: bytes, filename: str = "", max_bytes: int = 2 * 1024 * 1024,
                      max_guests: int = 1000) -> ValidationResult:
    res = ValidationResult()

    def err(code, msg, sheet="", row=None, col=""):
        res.errors.append(Issue(code, msg, sheet, row, col))

    def warn(code, msg, sheet="", row=None, col=""):
        res.warnings.append(Issue(code, msg, sheet, row, col))

    # ---- container checks -------------------------------------------------
    if not data:
        err("EMPTY_FILE", "The uploaded file is empty.")
        return res
    if len(data) > max_bytes:
        err("FILE_TOO_LARGE", f"The file is {len(data):,} bytes; the limit is {max_bytes:,} bytes.")
        return res
    lower = (filename or "").lower()
    if lower and not lower.endswith((".xlsx", ".xlsm")):
        err("UNSUPPORTED_FORMAT", f"'{filename}' is not an Excel .xlsx workbook. Please upload the Basil & Brass template (.xlsx).")
        return res
    if not data.startswith(b"PK\x03\x04"):
        err("UNSUPPORTED_FORMAT", "The file is not a valid .xlsx workbook (it may be an older .xls, a CSV, or corrupted).")
        return res
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNCOMPRESSED:
                err("FILE_TOO_LARGE", "The workbook expands to an unreasonable size and was rejected.")
                return res
            if "xl/workbook.xml" not in z.namelist():
                err("UNSUPPORTED_FORMAT", "The file is a ZIP archive but not an Excel workbook.")
                return res
    except zipfile.BadZipFile:
        err("CORRUPTED_FILE", "The workbook is corrupted and could not be opened.")
        return res

    import openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=False)
    except Exception as exc:  # noqa: BLE001 - any parser failure means unreadable
        err("CORRUPTED_FILE", f"The workbook could not be read ({type(exc).__name__}). It may be corrupted or password-protected.")
        return res

    sheets = {_norm(ws.title): ws for ws in wb.worksheets}
    g_ws, e_ws = sheets.get("guests"), sheets.get("event")
    if g_ws is None:
        err("MISSING_SHEET", "Required sheet 'Guests' is missing.", sheet="Guests")
    if e_ws is None:
        err("MISSING_SHEET", "Required sheet 'Event' is missing.", sheet="Event")
    for ws, want in ((g_ws, "Guests"), (e_ws, "Event")):
        if ws is not None and ws.title != want:
            warn("SHEET_NAME_CASE", f"Sheet '{ws.title}' was accepted as '{want}'.", sheet=want)

    if e_ws is not None:
        _parse_event(e_ws, res, err, warn)
    if g_ws is not None:
        _parse_guests(g_ws, res, err, warn, max_guests)

    # cross-checks
    if res.event and res.guests:
        total = len(res.guests)
        if total > res.event.venue_capacity:
            warn("OVERSUBSCRIBED_LIST", f"{total} guests are invited for {res.event.venue_capacity} seats; "
                 "waitlisting will apply if enough accept.")
    return res


def _rows(ws):
    out = []
    for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
        out.append((idx, row))
    return out


def _header_map(ws, wanted, res_err, sheet):
    rows = _rows(ws)
    if not rows:
        for c in wanted:
            res_err("MISSING_COLUMN", f"Sheet '{sheet}' is empty: column '{c}' is missing.", sheet, 1, c)
        return None, []
    header = {_norm(v): i for i, v in enumerate(rows[0][1]) if v is not None and str(v).strip()}
    ok = True
    for c in wanted:
        if c not in header:
            res_err("MISSING_COLUMN", f"Sheet '{sheet}' is missing required column '{c}'.", sheet, 1, c)
            ok = False
    return (header if ok else None), rows[1:]


def _cell(row, header, col):
    i = header[col]
    return row[i] if i < len(row) else None


def _formula_check(v, err, sheet, rownum, col) -> bool:
    if isinstance(v, str) and v.lstrip().startswith("="):
        err("FORMULA_NOT_ALLOWED", f"Cell in column '{col}' contains a formula; only plain values are accepted.", sheet, rownum, col)
        return True
    return False


def _parse_event(ws, res, err, warn):
    header, rows = _header_map(ws, EVENT_COLS, err, "Event")
    if header is None:
        return
    data_rows = [(n, r) for n, r in rows if any(_text(v) for v in r)]
    if not data_rows:
        err("MISSING_EVENT_ROW", "Sheet 'Event' has headers but no event row.", "Event")
        return
    if len(data_rows) > 1:
        err("MULTIPLE_EVENT_ROWS", f"Sheet 'Event' must contain exactly one event row; found {len(data_rows)}.", "Event")
        return
    n, r = data_rows[0]
    n_err_before = len(res.errors)
    vals = {c: _cell(r, header, c) for c in EVENT_COLS}
    for c, v in vals.items():
        _formula_check(v, err, "Event", n, c)

    code = _text(vals["event_id"])
    name = _text(vals["event_name"])
    host = _text(vals["host_email"]).lower()
    if is_valid_email(host):
        res.host_email_hint = host
    if CODE_RE.match(code):
        res.event_code_hint = code
    if not code:
        err("MISSING_EVENT_ID", "Event ID is missing.", "Event", n, "event_id")
    elif not CODE_RE.match(code):
        err("INVALID_EVENT_ID", f"Event ID '{code}' is invalid: use letters, digits, '-' or '_' (max 32 characters, no spaces).", "Event", n, "event_id")
    if not name:
        err("MISSING_EVENT_NAME", "Event name is missing.", "Event", n, "event_name")
    elif len(name) > 200:
        err("EVENT_NAME_TOO_LONG", "Event name is longer than 200 characters.", "Event", n, "event_name")

    cap = None
    if _text(vals["venue_capacity"]) == "":
        err("MISSING_CAPACITY", "Venue capacity is missing.", "Event", n, "venue_capacity")
    else:
        cap = _as_int(vals["venue_capacity"])
        if cap is None or cap < 1:
            err("INVALID_CAPACITY", f"Venue capacity '{_text(vals['venue_capacity'])}' must be a whole number of at least 1.", "Event", n, "venue_capacity")
            cap = None
        elif cap > 100000:
            err("INVALID_CAPACITY", "Venue capacity is unrealistically large (max 100000).", "Event", n, "venue_capacity")
            cap = None

    if not host:
        err("MISSING_HOST_EMAIL", "Host email is missing.", "Event", n, "host_email")
    elif not is_valid_email(host):
        err("INVALID_HOST_EMAIL", f"Host email '{host}' is not a valid email address.", "Event", n, "host_email")

    gap = win = None
    if _text(vals["reminder_gap_minutes"]) == "":
        err("INVALID_REMINDER_GAP", "reminder_gap_minutes is missing; it must be a whole number of minutes (1 or more).", "Event", n, "reminder_gap_minutes")
    else:
        gap = _as_int(vals["reminder_gap_minutes"])
        if gap is None or gap < 1 or gap > 525600:
            err("INVALID_REMINDER_GAP", f"reminder_gap_minutes '{_text(vals['reminder_gap_minutes'])}' must be a whole number of minutes, 1 or more.", "Event", n, "reminder_gap_minutes")
            gap = None
    if _text(vals["rsvp_window_minutes"]) == "":
        err("INVALID_RSVP_WINDOW", "rsvp_window_minutes is missing; it must be a whole number of minutes (1 or more).", "Event", n, "rsvp_window_minutes")
    else:
        win = _as_int(vals["rsvp_window_minutes"])
        if win is None or win < 1 or win > 525600:
            err("INVALID_RSVP_WINDOW", f"rsvp_window_minutes '{_text(vals['rsvp_window_minutes'])}' must be a whole number of minutes, 1 or more.", "Event", n, "rsvp_window_minutes")
            win = None
    if gap and win:
        if gap >= win:
            warn("NO_REMINDER_POSSIBLE", f"reminder_gap_minutes ({gap}) is not shorter than rsvp_window_minutes ({win}); no reminders can be sent before the window closes.", "Event", n, "reminder_gap_minutes")
        elif win > 120:
            warn("LONG_WINDOW", f"rsvp_window_minutes is {win}; the owner expects windows to close within two hours of the upload.", "Event", n, "rsvp_window_minutes")

    if len(res.errors) == n_err_before:
        res.event = ParsedEvent(code, name, cap, host, gap, win)  # type: ignore[arg-type]


def _parse_guests(ws, res, err, warn, max_guests):
    header, rows = _header_map(ws, GUEST_COLS, err, "Guests")
    if header is None:
        return
    data_rows = [(n, r) for n, r in rows if any(_text(v) for v in r)]
    if not data_rows:
        err("EMPTY_GUEST_LIST", "The Guests sheet has no guests.", "Guests")
        return
    if len(data_rows) > max_guests:
        err("TOO_MANY_GUESTS", f"The Guests sheet has {len(data_rows)} guests; the limit is {max_guests}.", "Guests")
        return
    seen_ids: dict[str, int] = {}
    seen_emails: dict[str, int] = {}
    n_before = len(res.errors)
    parsed: list[ParsedGuest] = []
    for n, r in data_rows:
        gid = _text(_cell(r, header, "guest_id"))
        name = _text(_cell(r, header, "name"))
        email = _text(_cell(r, header, "email")).lower()
        vip_raw = _cell(r, header, "vip")
        row_bad = False
        for c in GUEST_COLS:
            if _formula_check(_cell(r, header, c), err, "Guests", n, c):
                row_bad = True
        if not gid:
            err("MISSING_GUEST_ID", "Guest ID is missing.", "Guests", n, "guest_id"); row_bad = True
        elif not CODE_RE.match(gid):
            err("INVALID_GUEST_ID", f"Guest ID '{gid}' is invalid: use letters, digits, '-' or '_' (max 32 characters).", "Guests", n, "guest_id"); row_bad = True
        else:
            key = gid.lower()
            if key in seen_ids:
                err("DUPLICATE_GUEST_ID", f"Guest ID '{gid}' is duplicated (also on row {seen_ids[key]}).", "Guests", n, "guest_id"); row_bad = True
            else:
                seen_ids[key] = n
        if not name:
            err("MISSING_GUEST_NAME", f"Guest name is missing{f' for {gid}' if gid else ''}.", "Guests", n, "name"); row_bad = True
        elif len(name) > 200:
            err("GUEST_NAME_TOO_LONG", "Guest name is longer than 200 characters.", "Guests", n, "name"); row_bad = True
        if not email:
            err("MISSING_GUEST_EMAIL", f"Guest email is missing{f' for {gid}' if gid else ''}.", "Guests", n, "email"); row_bad = True
        elif not is_valid_email(email):
            err("INVALID_GUEST_EMAIL", f"Email '{email}' is not a valid email address{f' (guest {gid})' if gid else ''}.", "Guests", n, "email"); row_bad = True
        else:
            if email in seen_emails:
                warn("DUPLICATE_GUEST_EMAIL", f"Email '{email}' is used by more than one guest (rows {seen_emails[email]} and {n}); replies will be matched using the email thread.", "Guests", n, "email")
            else:
                seen_emails[email] = n
        vip_txt = _text(vip_raw).lower()
        if vip_txt in YES:
            vip = True
        elif vip_txt in NO:
            vip = False
            if vip_txt == "":
                warn("BLANK_VIP", f"VIP value is blank for {gid or 'row ' + str(n)}; treated as 'No'.", "Guests", n, "vip")
        else:
            err("INVALID_VIP", f"VIP value '{_text(vip_raw)}' must be Yes or No.", "Guests", n, "vip"); vip = False; row_bad = True
        if not row_bad:
            parsed.append(ParsedGuest(gid, name, email, vip, n))
    if len(res.errors) == n_before:
        res.guests = parsed
