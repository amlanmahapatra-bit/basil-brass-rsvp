import io
import os
import sys
from datetime import datetime, timedelta
import openpyxl
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("EMAIL_PROVIDER", "mock")
os.environ.setdefault("LLM_PROVIDER", "rules")

from bb.config import get_settings            # noqa: E402
from bb.db import make_engine                 # noqa: E402
from bb.models import Base                    # noqa: E402
from bb.interpreter import Interpreter        # noqa: E402
from bb.mail.mock import MockAdapter          # noqa: E402
from bb.services.core import Core             # noqa: E402
from sqlalchemy.orm import sessionmaker       # noqa: E402


def make_xlsx(guests=None, event=None, drop=(), guest_header=None, event_header=None) -> bytes:
    from bb.excel_validation import GUEST_COLS, EVENT_COLS
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    if "Guests" not in drop:
        ws = wb.create_sheet("Guests")
        ws.append(guest_header or GUEST_COLS)
        for g in (guests if guests is not None else [("G001", "Neha Joshi", "neha.joshi@example.com", "Yes")]):
            ws.append(list(g))
    if "Event" not in drop:
        ws = wb.create_sheet("Event")
        ws.append(event_header or EVENT_COLS)
        ev = event if event is not None else ["EV-01", "Annual Client Dinner", 60, "host@example.com", 15, 45]
        if ev:
            ws.append(list(ev))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class Env:
    """A fully isolated in-memory system: DB + mock mail + rules interpreter, with a controllable clock."""

    def __init__(self, tmp_path=None, interpreter=None, adapter=None):
        import tempfile
        self._dir = tempfile.mkdtemp(prefix="bbtest")
        pg = os.environ.get("TEST_DATABASE_URL")
        if pg:                                   # run the whole suite against PostgreSQL
            self.engine = make_engine(pg)
            Base.metadata.drop_all(self.engine)
            Base.metadata.create_all(self.engine)
            self.factory = sessionmaker(self.engine, expire_on_commit=False)
            self.reader = self.factory
        else:
            self.engine = make_engine(f"sqlite:///{tmp_path or self._dir}/t.db")
            Base.metadata.create_all(self.engine)
            self.factory = sessionmaker(self.engine, expire_on_commit=False)
            # plain deferred-transaction engine: WAL readers never block on (or hold) the writer lock
            from sqlalchemy import create_engine
            self.reader_engine = create_engine(f"sqlite:///{tmp_path or self._dir}/t.db", connect_args={"timeout": 5})
            self.reader = sessionmaker(self.reader_engine, expire_on_commit=False)
        self.adapter = adapter or MockAdapter()
        self.interpreter = interpreter or Interpreter(None)
        self.t0 = datetime(2026, 12, 1, 10, 0, 0)

    def core(self) -> Core:
        sess = self.factory()
        self._sessions = getattr(self, "_sessions", [])
        self._sessions.append(sess)
        return Core(sess, self.adapter, self.interpreter, get_settings())

    def close(self):
        for s_ in getattr(self, "_sessions", []):
            try:
                s_.rollback(); s_.close()
            except Exception:       # noqa: BLE001
                pass
        self.engine.dispose()

    def t(self, minutes: float) -> datetime:
        return self.t0 + timedelta(minutes=minutes)


    # ---- scenario helpers -------------------------------------------------
    def launch(self, guests, event=None, minute=0):
        from bb.services.runner import submit_upload
        core = self.core()
        ev_row = event or ["EV-01", "Annual Client Dinner", 60, "host@example.com", 15, 45]
        out = submit_upload(core, make_xlsx(guests=guests, event=ev_row), "t.xlsx", True, self.t(minute))
        assert out["created"], out
        from bb.models import Event
        from sqlalchemy import select
        self.event_id = core.session.execute(select(Event)).scalar_one().id
        core.session.commit()          # never hold SQLite's write lock between test steps
        return core

    def reply(self, core, code, body, minute, message_id=None, **kw):
        from bb.models import Guest
        from bb.services.inbound import process_inbound
        from bb.services.runner import inbound_from_guest
        from sqlalchemy import select
        g = core.session.execute(select(Guest).where(Guest.guest_code == code)).scalar_one()
        m = inbound_from_guest(core, self.event_id, g.id, body, self.t(minute), message_id)
        core.session.commit()
        for k, v in kw.items():
            setattr(m, k, v)
        return process_inbound(core, m, self.t(minute))

    def tick(self, core, minute):
        from bb.services.scheduler import tick
        return tick(core, self.t(minute))

    def run_to(self, core, start, end):
        for m in range(start, end + 1):
            self.tick(core, m)

    def guest(self, core, code):
        from bb.models import Guest
        from sqlalchemy import select
        core.session.commit()
        core.session.expire_all()
        g = core.session.execute(select(Guest).where(Guest.guest_code == code)).scalar_one()
        _ = list(g.dietary)
        core.session.commit()
        return g

    def sent(self, kind=None, to=None):
        from bb.models import EmailMessage
        from sqlalchemy import select
        sess = self.reader()
        q = select(EmailMessage).where(EmailMessage.direction == "OUT", EmailMessage.status.in_(("SENT", "SIMULATED")))
        if kind:
            q = q.where(EmailMessage.kind == kind)
        rows = sess.execute(q.order_by(EmailMessage.id)).scalars().all()
        sess.close()
        return [r for r in rows if not to or r.to_addr == to]

    def event_status(self):
        sess = self.reader()
        st = sess.execute(__import__("sqlalchemy").text("select status from events where id=:i"), {"i": self.event_id}).scalar()
        sess.close()
        return st

    def report(self, core):
        from bb.models import Event
        from bb.services.reports import build_report
        core.session.commit()
        core.session.expire_all()
        r = build_report(core, core.session.get(Event, self.event_id))
        core.session.commit()
        return r


def guests_n(n, vip=(), prefix="G"):
    return [(f"{prefix}{i:03d}", f"Guest {i}", f"g{i}@example.com", "Yes" if i in vip else "No") for i in range(1, n + 1)]


@pytest.fixture
def env():
    e = Env()
    yield e
    e.close()
