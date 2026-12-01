import io
import zipfile
import openpyxl
from bb.excel_validation import validate_workbook
from conftest import make_xlsx

SAMPLE = "samples/BasilBrass_Input_Template.xlsx"


def codes(r):
    return [e.code for e in r.errors]


def test_01_valid_template_from_assignment():
    r = validate_workbook(open(SAMPLE, "rb").read(), "BasilBrass_Input_Template.xlsx")
    assert r.ok, r.errors
    assert r.event.event_code == "EV-01" and r.event.venue_capacity == 60
    assert (r.event.reminder_gap_minutes, r.event.rsvp_window_minutes) == (15, 45)
    assert r.guests[0].guest_code == "G001" and r.guests[0].is_vip is True


def test_02_missing_guests_sheet():
    assert "MISSING_SHEET" in codes(validate_workbook(make_xlsx(drop=("Guests",))))


def test_03_missing_event_sheet():
    r = validate_workbook(make_xlsx(drop=("Event",)))
    assert "MISSING_SHEET" in codes(r) and "Event" in r.errors[0].message


def test_04_empty_guest_list():
    assert "EMPTY_GUEST_LIST" in codes(validate_workbook(make_xlsx(guests=[])))


def test_05_missing_guest_email_name_id():
    r = validate_workbook(make_xlsx(guests=[("G001", "A", "", "No"), ("G002", "", "b@x.com", "No"), ("", "C", "c@x.com", "No")]))
    assert {"MISSING_GUEST_EMAIL", "MISSING_GUEST_NAME", "MISSING_GUEST_ID"} <= set(codes(r))
    assert r.errors[0].row == 2          # exact location reported


def test_06_missing_host_email():
    r = validate_workbook(make_xlsx(event=["EV-01", "Dinner", 60, "", 15, 45]))
    assert "MISSING_HOST_EMAIL" in codes(r)


def test_07_duplicate_guest_id_case_insensitive():
    r = validate_workbook(make_xlsx(guests=[("G001", "A", "a@x.com", "No"), ("g001", "B", "b@x.com", "No")]))
    assert "DUPLICATE_GUEST_ID" in codes(r)


def test_08_invalid_capacity_variants():
    for bad in (0, -5, "sixty", 12.5, "", None, True):
        r = validate_workbook(make_xlsx(event=["EV-01", "D", bad, "h@x.com", 15, 45]))
        assert not r.ok, bad
        assert any(c in codes(r) for c in ("INVALID_CAPACITY", "MISSING_CAPACITY")), (bad, codes(r))


def test_invalid_reminder_and_window():
    for gap in (0, -1, "x", 2.5, ""):
        assert "INVALID_REMINDER_GAP" in codes(validate_workbook(make_xlsx(event=["EV-01", "D", 60, "h@x.com", gap, 45])))
    for win in (0, "abc", ""):
        assert "INVALID_RSVP_WINDOW" in codes(validate_workbook(make_xlsx(event=["EV-01", "D", 60, "h@x.com", 15, win])))


def test_malformed_emails():
    bad = ["plain", "a@", "@b.com", "a b@c.com", "a@b", "a@@b.com", "a..b@c.com", "a@b..com"]
    r = validate_workbook(make_xlsx(guests=[(f"G{i:03d}", "N", e, "No") for i, e in enumerate(bad, 1)]))
    assert codes(r).count("INVALID_GUEST_EMAIL") == len(bad)
    assert "INVALID_HOST_EMAIL" in codes(validate_workbook(make_xlsx(event=["EV-01", "D", 60, "nope", 15, 45])))


def test_missing_event_id_and_name():
    r = validate_workbook(make_xlsx(event=["", "", 60, "h@x.com", 15, 45]))
    assert {"MISSING_EVENT_ID", "MISSING_EVENT_NAME"} <= set(codes(r))


def test_event_id_must_be_subject_safe():
    assert "INVALID_EVENT_ID" in codes(validate_workbook(make_xlsx(event=["EV 01]\r\nBcc: x", "D", 60, "h@x.com", 15, 45])))


def test_missing_columns_reported():
    r = validate_workbook(make_xlsx(guest_header=["guest_id", "name", "email"]))
    assert "MISSING_COLUMN" in codes(r)
    r = validate_workbook(make_xlsx(event_header=["event_id", "event_name", "venue_capacity", "host_email", "rsvp_window_minutes", "x"]))
    assert "MISSING_COLUMN" in codes(r)


def test_invalid_vip_and_blank_vip_warning():
    assert "INVALID_VIP" in codes(validate_workbook(make_xlsx(guests=[("G001", "A", "a@x.com", "maybe")])))
    r = validate_workbook(make_xlsx(guests=[("G001", "A", "a@x.com", None)]))
    assert r.ok and any(w.code == "BLANK_VIP" for w in r.warnings)


def test_multiple_event_rows_rejected():
    wb = openpyxl.load_workbook(io.BytesIO(make_xlsx()))
    wb["Event"].append(["EV-02", "Other", 10, "h@x.com", 5, 20])
    b = io.BytesIO(); wb.save(b)
    assert "MULTIPLE_EVENT_ROWS" in codes(validate_workbook(b.getvalue()))


def test_corrupted_and_unsupported_files():
    assert "CORRUPTED_FILE" in codes(validate_workbook(b"PK\x03\x04garbage-not-a-zip"))
    assert "UNSUPPORTED_FORMAT" in codes(validate_workbook(b"a,b,c\n1,2,3", "guests.csv"))
    assert "UNSUPPORTED_FORMAT" in codes(validate_workbook(b"just text", "x.xlsx"))
    assert "EMPTY_FILE" in codes(validate_workbook(b"", "x.xlsx"))
    assert "FILE_TOO_LARGE" in codes(validate_workbook(b"PK\x03\x04" + b"0" * 5000, "x.xlsx", max_bytes=1000))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("hello.txt", "hi")
    assert "UNSUPPORTED_FORMAT" in codes(validate_workbook(buf.getvalue(), "x.xlsx"))


def test_formula_cells_rejected():
    r = validate_workbook(make_xlsx(guests=[("G001", "=HYPERLINK(\"http://evil\")", "a@x.com", "No")]))
    assert "FORMULA_NOT_ALLOWED" in codes(r)


def test_blank_rows_ignored_and_whitespace_trimmed():
    r = validate_workbook(make_xlsx(guests=[("  G001 ", " Neha ", " NEHA@Example.com ", " yes "), (None, None, None, None)]))
    assert r.ok and len(r.guests) == 1
    assert r.guests[0].email == "neha@example.com" and r.guests[0].is_vip


def test_duplicate_email_is_warning_not_error():
    r = validate_workbook(make_xlsx(guests=[("G001", "A", "a@x.com", "No"), ("G002", "B", "a@x.com", "No")]))
    assert r.ok and any(w.code == "DUPLICATE_GUEST_EMAIL" for w in r.warnings)


def test_all_errors_reported_together():
    r = validate_workbook(make_xlsx(guests=[("G001", "", "bad", "No")], event=["", "D", 0, "", 0, 0]))
    assert len(r.errors) >= 7          # whole workbook validated, not first-error-only
