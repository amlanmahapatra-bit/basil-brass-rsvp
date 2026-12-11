import io
import json
import os
import tempfile
import importlib
import pytest
from fastapi.testclient import TestClient
from conftest import make_xlsx, guests_n

SAMPLE = os.path.join(os.path.dirname(__file__), "..", "samples", "BasilBrass_Input_Template.xlsx")


@pytest.fixture
def client(monkeypatch):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{d}/api.db")
    monkeypatch.setenv("EMAIL_PROVIDER", "mock")
    monkeypatch.delenv("AUTH_MODE", raising=False)
    import bb.db, bb.api
    bb.db._engine = bb.db._factory = None
    bb.api._interp = None
    return TestClient(bb.api.app)


def upload(c, data=None, name="t.xlsx", **form):
    data = data if data is not None else open(SAMPLE, "rb").read()
    return c.post("/api/events", files={"file": (name, data)}, data=form)


def test_health_config_open_without_login(client):
    assert client.get("/api/health").json()["status"] == "ok"
    cfg = client.get("/api/config").json()
    assert cfg["simulation_mode"] is True and cfg["live_email_enabled"] is False
    assert client.get("/api/dashboard").status_code == 200           # no login wall (assessment requirement)
    assert client.get("/").status_code in (200, 404)


def test_upload_creates_and_launches_in_mock_mode(client):
    r = upload(client)
    assert r.status_code == 201 and r.json()["event_code"] == "EV-01" and r.json()["launched"] is True
    ev = client.get("/api/events/EV-01").json()
    assert ev["status"] == "ACTIVE" and ev["venue_capacity"] == 60 and ev["counts"]["invited"] == 1
    em = client.get("/api/events/EV-01/emails").json()["emails"]
    assert len(em) == 1 and em[0]["subject"] == "[EV-01] Invitation to Annual Client Dinner" and em[0]["status"] == "SIMULATED"


def test_validate_endpoint_is_side_effect_free(client):
    r = client.post("/api/uploads/validate", files={"file": ("t.xlsx", open(SAMPLE, "rb").read())})
    assert r.json()["ok"] is True and client.get("/api/events").json() == []


def test_invalid_uploads_return_exact_errors_and_keep_running(client):
    r = upload(client, make_xlsx(guests=[("G001", "A", "", "No"), ("G001", "B", "b@x.com", "No")], event=["EV-01", "D", 0, "", 15, 45]))
    assert r.status_code == 422 and r.json()["created"] is False
    errs = r.json()["validation"]["errors"]
    assert {e["code"] for e in errs} >= {"MISSING_GUEST_EMAIL", "DUPLICATE_GUEST_ID", "INVALID_CAPACITY", "MISSING_HOST_EMAIL"}
    assert all("message" in e and "sheet" in e for e in errs)
    assert client.get("/api/events").json() == []
    for bad in (b"", b"garbage", b"PK\x03\x04junk"):
        assert upload(client, bad).status_code == 422
    assert client.post("/api/events").status_code == 400
    assert client.get("/api/health").status_code == 200


def test_reuploading_same_event_replaces_it(client):
    assert upload(client).status_code == 201
    client.post("/api/events/EV-01/simulate-reply", json={"guest_code": "G001", "body": "Yes, bringing my wife"})
    assert client.get("/api/events/EV-01").json()["counts"]["headcount"] == 2
    v = client.post("/api/uploads/validate", files={"file": ("t.xlsx", open(SAMPLE, "rb").read())}).json()
    assert v["ok"] is True and any(w["code"] == "WILL_REPLACE_EVENT" for w in v["warnings"])
    for _ in range(3):
        r = upload(client)
        assert r.status_code == 201 and r.json()["replaced_existing"] is True
    assert len(client.get("/api/events").json()) == 1
    assert client.get("/api/events/EV-01").json()["counts"]["headcount"] == 0       # fresh start
    assert len(client.get("/api/events/EV-01/emails").json()["emails"]) == 1        # only the new invitation


def test_oversized_upload_rejected(client, monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "500")
    assert upload(client, b"PK\x03\x04" + b"0" * 2000).status_code == 422


def test_full_flow_through_api(client):
    upload(client, make_xlsx(guests=guests_n(4, vip=(4,)), event=["EV-09", "Offsite", 3, "host@x.com", 15, 45]))
    r = client.post("/api/events/EV-09/simulate-reply", json={"guest_code": "G001", "body": "Yes, bringing my wife, we are vegetarian"})
    assert r.json()["decision"] == "ATTEND"
    client.post("/api/events/EV-09/simulate-reply", json={"guest_code": "G002", "body": "Yes"})
    client.post("/api/events/EV-09/simulate-reply", json={"guest_code": "G003", "body": "Maybe"})
    g = {x["guest_code"]: x for x in client.get("/api/events/EV-09/guests").json()["guests"]}
    assert g["G001"]["status"] == "ATTENDING" and g["G001"]["party_size"] == 2 and g["G003"]["status"] == "CLARIFICATION_PENDING"
    assert client.get("/api/events/EV-09/guests?q=guest 2").json()["guests"][0]["guest_code"] == "G002"
    assert client.get("/api/events/EV-09/guests?status=ATTENDING").json()["guests"].__len__() == 2
    prov = client.get("/api/events/EV-09/report").json()
    assert prov["final"] is False and prov["report"]["provisional"] is True
    res = client.post("/api/events/EV-09/advance-clock", json={"minutes": 46}).json()
    assert res["event"]["status"] == "COMPLETED"
    rep = client.get("/api/events/EV-09/report").json()
    assert rep["final"] and "G001 | ATTENDING | 2" in rep["emailed_text"] and "G004 | NO_REPLY | 0" in rep["emailed_text"]
    assert rep["report"]["capacity"]["used"] == 3 and rep["report"]["vip_escalations"][0]["guest_code"] == "G004"
    kinds = {e["kind"] for e in client.get("/api/events/EV-09/emails").json()["emails"]}
    assert {"INVITATION", "REMINDER", "CLARIFICATION", "ESCALATION", "FINAL_REPORT", "REPLY"} <= kinds
    csv = client.get("/api/events/EV-09/report.csv")
    assert csv.headers["content-type"].startswith("text/csv") and "G001,Guest 1" in csv.text
    assert "G001 | ATTENDING | 2" in client.get("/api/events/EV-09/report.txt").text
    d = client.get("/api/dashboard").json()
    assert d["completed_events"] == 1 and d["confirmed_attendance"] == 3 and d["attention"]
    assert client.get("/api/events/EV-09/audit").json()["entries"]
    det = client.get("/api/events/EV-09/guests/G001").json()
    assert det["responses"][0]["extraction"]["plus_ones"] == 1 and det["emails"]


def test_unknown_event_and_guest_are_404_not_crashes(client):
    assert client.get("/api/events/NOPE").status_code == 404
    upload(client)
    assert client.get("/api/events/EV-01/guests/G999").status_code == 404
    assert client.post("/api/events/EV-01/simulate-reply", json={"guest_code": "G999", "body": "x"}).status_code == 404
    assert client.post("/api/events/EV-01/simulate-reply", json={"guest_code": "G001"}).status_code == 422
    assert client.post("/api/events/EV-01/advance-clock", json={"minutes": 0}).status_code == 422


def test_simulate_endpoint_full_run_without_side_effects(client):
    replies = [{"guest_id": "G001", "body": "Yes, with my wife. We are both vegan.", "at_minute": 2},
               {"guest_id": "G404", "body": "x"}]
    r = client.post("/api/simulate", files={"file": ("t.xlsx", open(SAMPLE, "rb").read())}, data={"replies": json.dumps(replies)})
    j = r.json()
    assert j["ok"] and j["simulated"] and "G001 | ATTENDING | 2" in j["final_email"] and "Vegan: 2" in j["final_email"]
    assert j["ignored_replies"][0]["reason"] == "unknown guest_id"
    assert any(e["kind"] == "FINAL_REPORT" and e["subject"] == "[EV-01] Final headcount" for e in j["emails"])
    assert client.get("/api/events").json() == []                     # nothing persisted
    bad = client.post("/api/simulate", files={"file": ("t.xlsx", b"nope")}).json()
    assert bad["ok"] is False and bad["validation"]["errors"]
    assert client.post("/api/simulate", files={"file": ("t.xlsx", open(SAMPLE, "rb").read())}, data={"replies": "{bad"}).status_code == 400


def test_webhook_requires_secret_and_dedupes(client, monkeypatch):
    upload(client)
    payload = {"message_id": "<w1@p>", "from": "neha.joshi@example.com", "subject": "Re: [EV-01] Invitation to Annual Client Dinner",
               "body": "Yes, I'll be there"}
    assert client.post("/api/webhooks/inbound-email", json=payload).status_code == 503       # disabled until configured
    monkeypatch.setenv("INBOUND_WEBHOOK_SECRET", "s3cret")
    assert client.post("/api/webhooks/inbound-email", json=payload, headers={"X-Webhook-Secret": "wrong"}).status_code == 401
    ok = client.post("/api/webhooks/inbound-email", json=payload, headers={"X-Webhook-Secret": "s3cret"})
    assert ok.json()["decision"] == "ATTEND"
    dup = client.post("/api/webhooks/inbound-email", json=payload, headers={"X-Webhook-Secret": "s3cret"})
    assert dup.json()["status"] == "DUPLICATE"
    spoof = dict(payload, message_id="<w2@p>", **{"from": "attacker@evil.com"})
    assert client.post("/api/webhooks/inbound-email", json=spoof, headers={"X-Webhook-Secret": "s3cret"}).json()["status"] == "UNMATCHED"
    assert client.get("/api/events/EV-01/guests").json()["guests"][0]["status"] == "ATTENDING"


def test_token_auth_mode_protects_data_but_not_health_or_webhook_secret_path(client, monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "token")
    monkeypatch.setenv("APP_ACCESS_TOKEN", "tok123")
    assert client.get("/api/dashboard").status_code == 401
    assert client.get("/api/dashboard", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/dashboard", headers={"Authorization": "Bearer tok123"}).status_code == 200
    assert client.get("/api/dashboard", headers={"X-API-Key": "tok123"}).status_code == 200
    assert client.get("/api/health").status_code == 200


def test_live_mode_refuses_without_activation(monkeypatch):
    monkeypatch.setenv("LIVE_PROVIDER", "smtp")
    monkeypatch.setenv("LIVE_EMAIL_ENABLED", "false")
    from bb.config import get_settings
    from bb.mail import build_live_adapter
    with pytest.raises(RuntimeError, match="LIVE_EMAIL_ENABLED"):
        build_live_adapter(get_settings())
    monkeypatch.setenv("LIVE_EMAIL_ENABLED", "true")
    with pytest.raises(RuntimeError, match="SMTP_HOST"):
        build_live_adapter(get_settings())
    assert get_settings().live_available is False


def test_cron_requires_secret_when_configured(client, monkeypatch):
    assert client.get("/api/cron/tick").status_code == 200
    monkeypatch.setenv("CRON_SECRET", "abc")
    assert client.get("/api/cron/tick").status_code == 401
    assert client.get("/api/cron/tick", headers={"Authorization": "Bearer abc"}).status_code == 200


def test_csv_export_neutralises_formula_injection(client):
    upload(client, make_xlsx(guests=[("G001", "Eve", "e@x.com", "No")], event=["EV-05", "D", 5, "h@x.com", 5, 20]))
    from bb.services.reports import _safe
    assert _safe("=cmd|' /C calc'!A0").startswith("'") and _safe("@x").startswith("'") and _safe("ok") == "ok"


def test_error_responses_never_leak_internals(client):
    r = client.get("/api/events/EV-01%27%3B--")
    assert r.status_code == 404 and "Traceback" not in r.text and "sqlalchemy" not in r.text.lower()


def test_email_test_endpoint_is_safe_and_honest_in_mock_mode(client, monkeypatch):
    r = client.post("/api/email/test")
    assert r.status_code == 400 and r.json()["error"]["code"] == "NOT_CONFIGURED"        # no recipient => refuses
    monkeypatch.setenv("EMAIL_TEST_RECIPIENT", "me@example.com")
    r = client.post("/api/email/test")
    assert r.status_code == 200 and r.json()["simulated"] is True and r.json()["sent"] is False   # never claims delivery
    assert client.post("/api/email/test", json={"to": "victim@x.com"}).json()["to"] == "me@example.com"   # recipient cannot be chosen by caller
    cfg = client.get("/api/config").json()
    assert cfg["smtp_configured"] is False and cfg["email_test_available"] is True


def test_lazy_tick_is_throttled_across_requests(client, monkeypatch):
    calls = []
    assert upload(client).status_code == 201                 # an ACTIVE event, so there is something that may be due
    import bb.services.runner as runner
    import bb.api as api
    real = runner.run_cycle
    monkeypatch.setattr(runner, "run_cycle", lambda core, *a, **k: (calls.append(1), real(core, *a, **k))[1])
    monkeypatch.setattr(api, "_last_lazy", 0.0)
    for _ in range(4):
        monkeypatch.setattr(api, "_last_lazy", 0.0)          # bypass the per-process 3s guard; the DB throttle must still hold
        assert client.get("/api/events").status_code == 200
    assert len(calls) == 1                                   # one tick for four page views within 20s


def test_idle_system_skips_the_scheduler_cycle_entirely(client, monkeypatch):
    import bb.services.runner as runner
    import bb.api as api
    calls = []
    monkeypatch.setattr(runner, "run_cycle", lambda core, *a, **k: calls.append(1))
    monkeypatch.setattr(api, "_last_lazy", 0.0)
    assert client.get("/api/events").status_code == 200
    assert calls == []                                        # no active events, no pending jobs -> no work, no queries wasted


def test_summaries_use_a_fixed_number_of_queries(client):
    from sqlalchemy import event as sa_event
    import bb.db
    for i in range(1, 7):
        up = make_xlsx(guests=guests_n(5, vip=(1,)), event=[f"EV-{i:02d}", f"Event {i}", 20, "h@x.com", 15, 45])
        assert upload(client, up).status_code == 201
        client.post(f"/api/events/EV-{i:02d}/simulate-reply", json={"guest_code": "G002", "body": "Yes, bringing my wife"})
    n = {"q": 0}
    sa_event.listen(bb.db._engine, "before_cursor_execute", lambda *a, **k: n.__setitem__("q", n["q"] + 1))
    import bb.api as api
    api._last_lazy = time_now = __import__("time").time()     # keep the lazy tick out of the measurement
    r = client.get("/api/dashboard")
    assert r.status_code == 200 and r.json()["total_events"] == 6 and r.json()["confirmed_attendance"] == 12
    assert n["q"] <= 12, n["q"]                               # 6 events used to need ~90 queries


# ---- the upload must be accepted however an automated client sends it -------------------------------------------
import base64 as _b64


@pytest.mark.parametrize("field", ["file", "upload", "workbook", "excel", "xlsx", "template", "guest_list", "anything"])
def test_multipart_under_any_field_name(client, field):
    data = open(SAMPLE, "rb").read()
    r = client.post("/api/simulate", files={field: ("whatever.xlsx", data)})
    assert r.status_code == 200 and r.json()["ok"] is True
    r = client.post("/api/events", files={field: ("t.xlsx", data)})
    assert r.status_code == 201 and r.json()["event_code"] == "EV-01"


@pytest.mark.parametrize("ctype", ["application/octet-stream", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                   "application/zip", "application/x-www-form-urlencoded", "text/plain"])
def test_raw_xlsx_body_with_any_content_type(client, ctype):
    data = open(SAMPLE, "rb").read()
    r = client.post("/api/events", content=data, headers={"Content-Type": ctype})
    assert r.status_code == 201, (ctype, r.text[:200])
    r = client.post("/api/uploads/validate", content=data, headers={"Content-Type": ctype})
    assert r.status_code == 200 and r.json()["ok"] is True


def test_json_base64_body_and_query_options(client):
    data = open(SAMPLE, "rb").read()
    b64 = _b64.b64encode(data).decode()
    r = client.post("/api/simulate", json={"file": b64, "filename": "t.xlsx", "replies": [{"guest_id": "G001", "body": "Sorry, can't attend", "at_minute": 2}]})
    assert r.status_code == 200 and "G001 | DECLINED | 0" in r.json()["final_email"]
    r = client.post("/api/events", json={"workbook": "data:application/octet-stream;base64," + b64, "launch": "false"})
    assert r.status_code == 201 and r.json()["launched"] is False
    r = client.post("/api/events?launch=true", json={"file_base64": b64})
    assert r.status_code == 201 and r.json()["replaced_existing"] is True


def test_missing_or_garbage_upload_is_a_clean_error_not_a_crash(client):
    for kw in ({}, {"content": b""}, {"json": {"nothing": 1}}, {"data": {"launch": "true"}}, {"content": b"not an excel file"},
               {"files": {"f": ("x.xlsx", b"PK\x03\x04garbage")}}, {"content": b"{broken", "headers": {"Content-Type": "application/json"}}):
        r = client.post("/api/events", **kw)
        assert r.status_code in (400, 422), (kw, r.status_code)
        assert "error" in r.json() or "validation" in r.json()
        assert client.get("/api/health").status_code == 200
