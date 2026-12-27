from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import json
import pytest
from django.core.management import call_command
from django.db import close_old_connections, connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from ticketing.clock import freeze_clock
from ticketing.models import Booking, BookingSeat, Event, Seat, Ticket, User
from ticketing.pricing import price_booking
from ticketing.services.cancellations import cancel_booking_seats
from ticketing.services.holds import (
    HoldValidationError,
    SeatConflictError,
    create_seat_hold,
    load_event_promotions,
)
from ticketing.services.payments import (
    compute_webhook_signature,
    issue_tickets_sync,
    process_payment_webhook,
)

DHAKA = ZoneInfo("Asia/Dhaka")


@pytest.fixture
def empty_event(transactional_db):
    call_command("seed_initial_data")
    event = Event.objects.get(slug="dhaka-winter-concert")
    Ticket.objects.all().delete()
    BookingSeat.objects.all().delete()
    Booking.objects.all().delete()
    return event


def make_customer(idx):
    user, _ = User.objects.get_or_create(
        email=f"cust_{idx}@test.com",
        defaults={"username": f"cust_{idx}", "role": User.Role.CUSTOMER},
    )
    user.set_password("pass1234!")
    user.save()
    return user


def mark_paid(event, user, labels, at):
    with freeze_clock(at):
        b, _ = create_seat_hold(user=user, event=event, seat_labels=labels)
        b.status = Booking.Status.PAID
        b.paid_at = at
        b.save(update_fields=["status", "paid_at"])
        b.booking_seats.update(status=BookingSeat.Status.PAID)
        return b


def test_tc01_hold_7_seats_blocked(empty_event):
    user = make_customer(1)
    with pytest.raises(HoldValidationError) as exc:
        create_seat_hold(user, empty_event, ["C-1", "C-2", "C-3", "C-4", "C-5", "C-6", "C-7"])
    assert any(v["rule_id"] == "MAX_SEATS_EXCEEDED" for v in exc.value.violations)


def test_tc02_lonely_seat_blocked_then_allowed(empty_event):
    u1, u2 = make_customer(1), make_customer(2)
    t = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    mark_paid(empty_event, u1, ["C-1", "C-2", "C-3", "C-4"], t)

    with pytest.raises(HoldValidationError) as exc:
        create_seat_hold(u2, empty_event, ["C-6", "C-7"])
    assert any(v["rule_id"] == "NO_LONELY_SEAT" and "C-5" in v["seats"] for v in exc.value.violations)

    booking, created = create_seat_hold(u2, empty_event, ["C-5", "C-6"])
    assert created and booking.status == Booking.Status.HELD


def test_tc03_multiple_lonely_violations(empty_event):
    user = make_customer(1)
    with pytest.raises(HoldValidationError) as exc:
        create_seat_hold(user, empty_event, ["D-2", "D-3", "D-5"])
    lonely = {s for v in exc.value.violations if v["rule_id"] == "NO_LONELY_SEAT" for s in v["seats"]}
    assert lonely == {"D-1", "D-4"}


def test_tc04_already_lonely_seat_allowed(empty_event):
    u1, u2 = make_customer(1), make_customer(2)
    t = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    b = Booking.objects.create(
        event=empty_event,
        user=u1,
        status=Booking.Status.PAID,
        payment_ref="PRE-F13",
        hold_created_at=t,
        expires_at=t + timedelta(minutes=8),
        paid_at=t,
        gross=450000,
        subtotal=450000,
        payable=4500,
    )
    for lbl in ["F-1", "F-3"]:
        s = Seat.objects.get(event=empty_event, label=lbl)
        BookingSeat.objects.create(
            booking=b,
            event=empty_event,
            seat=s,
            status=BookingSeat.Status.PAID,
            base_price=225000,
            net_price=225000,
        )

    booking, created = create_seat_hold(u2, empty_event, ["F-2"])
    assert created and booking.status == Booking.Status.HELD


def test_tc05_50_parallel_holds(empty_event):
    users = [make_customer(i) for i in range(50)]

    def attempt(u):
        close_old_connections()
        try:
            create_seat_hold(u, empty_event, ["C-1", "C-2"])
            return "OK", []
        except SeatConflictError as e:
            return "409", e.taken_seats
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(attempt, users))

    wins = [r for r in results if r[0] == "OK"]
    conflicts = [r for r in results if r[0] == "409"]
    assert len(wins) == 1
    assert len(conflicts) == 49
    assert all(set(taken) == {"C-1", "C-2"} for _, taken in conflicts)


def test_tc06_parallel_lonely_seat_race(empty_event):
    u1, u2 = make_customer(101), make_customer(102)
    for _ in range(20):
        BookingSeat.objects.filter(event=empty_event).delete()
        Booking.objects.filter(event=empty_event).delete()

        def run_req(args):
            u, labels = args
            close_old_connections()
            try:
                create_seat_hold(u, empty_event, labels)
                return "OK"
            except (HoldValidationError, SeatConflictError):
                return "BLOCKED"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            res = list(pool.map(run_req, [(u1, ["E-1", "E-2"]), (u2, ["E-4", "E-5"])]))

        assert res.count("OK") == 1
        assert res.count("BLOCKED") == 1


def test_tc07_parallel_opposite_order_no_deadlock(empty_event):
    u1, u2 = make_customer(201), make_customer(202)
    for _ in range(20):
        BookingSeat.objects.filter(event=empty_event).delete()
        Booking.objects.filter(event=empty_event).delete()

        def run_req(args):
            u, labels = args
            close_old_connections()
            try:
                create_seat_hold(u, empty_event, labels)
                return "OK"
            except SeatConflictError:
                return "409"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            res = list(pool.map(run_req, [(u1, ["C-1", "C-2", "C-3"]), (u2, ["C-3", "C-2", "C-1"])]))

        assert sorted(res) == ["409", "OK"]


def price_labels(event, labels, at_dhaka, coupon):
    seats = list(Seat.objects.select_related("section", "row").filter(event=event, label__in=labels))
    inputs = [
        {
            "seat_id": s.id,
            "label": s.label,
            "section_code": s.section.code,
            "row_order": s.row.row_order,
            "seat_number": s.number,
            "price": s.section.price,
        }
        for s in seats
    ]
    return price_booking(inputs, load_event_promotions(event), coupon, at_dhaka.astimezone(timezone.utc))


def test_tc08_to_tc12_pricing_and_net_seats(empty_event):
    x_seats = ["C-1", "C-2", "G-1", "G-2", "G-3"]
    y_seats = ["A-1", "A-2", "A-3", "A-4", "A-5", "A-6"]
    z_seats = ["H-1", "H-2", "H-3", "H-4"]

    r8 = price_labels(empty_event, x_seats, datetime(2026, 12, 31, 23, 59, 59, tzinfo=DHAKA), "STAGE15")
    assert r8["early_bird"] == 99900
    assert r8["subtotal"] == 732600
    assert r8["discount"] == 60000
    assert r8["service_fee"] == 15000
    assert r8["vat"] == 34380
    assert r8["payable"] == 7220

    nets = {b["label"]: b["net_price"] for b in r8["seat_breakdowns"]}
    assert nets == {
        "C-1": 181783,
        "C-2": 181784,
        "G-1": 103011,
        "G-2": 103011,
        "G-3": 103011,
    }

    r9 = price_labels(empty_event, x_seats, datetime(2027, 1, 1, 0, 0, 0, tzinfo=DHAKA), "STAGE15")
    assert r9["early_bird"] == 0
    assert r9["subtotal"] == 832500
    assert r9["discount"] == 66600
    assert r9["vat"] == 39045
    assert r9["payable"] == 8199

    r10 = price_labels(empty_event, y_seats, datetime(2027, 1, 1, 0, 0, 0, tzinfo=DHAKA), "STAGE15")
    assert r10["discount"] == 168000
    assert r10["vat"] == 97350
    assert r10["payable"] == 20444

    r11 = price_labels(empty_event, z_seats, datetime(2026, 12, 31, 23, 59, 59, tzinfo=DHAKA), "STAGE15")
    assert r11["subtotal"] == 448800
    assert r11["discount"] == 35904
    assert r11["service_fee"] == 10322
    assert r11["vat"] == 21161
    assert r11["payable"] == 4444


def test_tc13_refund_tiers(empty_event):
    u1 = make_customer(1)
    t_hold = datetime(2026, 12, 31, 23, 59, 59, tzinfo=DHAKA).astimezone(timezone.utc)
    x_seats = ["C-1", "C-2", "G-1", "G-2", "G-3"]

    with freeze_clock(t_hold):
        b1, _ = create_seat_hold(u1, empty_event, x_seats, coupon_code="STAGE15")
        b1.status = Booking.Status.PAID
        b1.paid_at = t_hold
        b1.save()
        b1.booking_seats.update(status=BookingSeat.Status.PAID)

    with freeze_clock(datetime(2027, 1, 12, 19, 0, 0, tzinfo=DHAKA).astimezone(timezone.utc)):
        res_90 = cancel_booking_seats(b1, ["C-1", "G-3"])
        assert res_90["refund"] == 256315

    BookingSeat.objects.all().delete()
    Booking.objects.all().delete()
    with freeze_clock(t_hold):
        b2, _ = create_seat_hold(u1, empty_event, x_seats, coupon_code="STAGE15")
        b2.status = Booking.Status.PAID
        b2.paid_at = t_hold
        b2.save()
        b2.booking_seats.update(status=BookingSeat.Status.PAID)

    with freeze_clock(datetime(2027, 1, 12, 19, 0, 1, tzinfo=DHAKA).astimezone(timezone.utc)):
        res_50 = cancel_booking_seats(b2, ["C-1", "G-3"])
        assert res_50["refund"] == 142398


def test_tc14_expired_hold_freed_without_worker(empty_event):
    u1, u2 = make_customer(1), make_customer(2)
    t0 = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
    with freeze_clock(t0):
        b1, _ = create_seat_hold(u1, empty_event, ["C-1", "C-2"])

    with freeze_clock(t0 + timedelta(minutes=8, seconds=1)):
        b2, created = create_seat_hold(u2, empty_event, ["C-1", "C-2"])
        assert created and b2.id != b1.id
        b1.refresh_from_db()
        assert b1.status == Booking.Status.EXPIRED


def test_tc15_idempotency_key(empty_event):
    u1 = make_customer(1)
    b1, c1 = create_seat_hold(u1, empty_event, ["C-1", "C-2"], idempotency_key="idem-1")
    b2, c2 = create_seat_hold(u1, empty_event, ["C-1", "C-2"], idempotency_key="idem-1")
    assert c1 is True and c2 is False and b1.id == b2.id


def signed_webhook(payload, ts_dt):
    ts = str(int(ts_dt.timestamp()))
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sig = compute_webhook_signature(ts, raw)
    return ts, sig, raw


def test_tc16_parallel_payment_succeeded(empty_event, monkeypatch):
    monkeypatch.setattr("ticketing.tasks.issue_tickets_for_booking.delay", lambda bid: issue_tickets_sync(bid))
    u1 = make_customer(1)
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    with freeze_clock(now):
        booking, _ = create_seat_hold(u1, empty_event, ["C-1", "C-2"])

    payload = {
        "event_id": "evt_dup_1",
        "type": "payment.succeeded",
        "payment_ref": booking.payment_ref,
        "amount": booking.payable,
    }
    ts, sig, raw = signed_webhook(payload, now)

    def deliver(_):
        close_old_connections()
        try:
            with freeze_clock(now):
                return process_payment_webhook(ts, sig, raw)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=3) as pool:
        responses = list(pool.map(deliver, range(3)))

    assert all(code == 200 for code, _ in responses)
    booking.refresh_from_db()
    assert booking.status == Booking.Status.PAID
    assert Ticket.objects.filter(booking=booking).count() == 2


def test_tc17_failed_after_succeeded_stays_paid(empty_event, monkeypatch):
    monkeypatch.setattr("ticketing.tasks.issue_tickets_for_booking.delay", lambda bid: issue_tickets_sync(bid))
    u1 = make_customer(1)
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    with freeze_clock(now):
        b, _ = create_seat_hold(u1, empty_event, ["C-1", "C-2"])
        ts1, sig1, raw1 = signed_webhook(
            {"event_id": "e1", "type": "payment.succeeded", "payment_ref": b.payment_ref, "amount": b.payable},
            now,
        )
        process_payment_webhook(ts1, sig1, raw1)
        ts2, sig2, raw2 = signed_webhook(
            {"event_id": "e2", "type": "payment.failed", "payment_ref": b.payment_ref, "amount": b.payable},
            now,
        )
        process_payment_webhook(ts2, sig2, raw2)

    b.refresh_from_db()
    assert b.status == Booking.Status.PAID


def test_tc18_late_payment_marks_refund(empty_event, monkeypatch):
    monkeypatch.setattr("ticketing.tasks.issue_tickets_for_booking.delay", lambda bid: issue_tickets_sync(bid))
    u1, u2 = make_customer(1), make_customer(2)
    t0 = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    with freeze_clock(t0):
        b1, _ = create_seat_hold(u1, empty_event, ["C-1", "C-2"])

    t_late = t0 + timedelta(minutes=9)
    with freeze_clock(t_late):
        b2 = mark_paid(empty_event, u2, ["C-1", "C-2"], t_late)
        ts, sig, raw = signed_webhook(
            {"event_id": "e_late", "type": "payment.succeeded", "payment_ref": b1.payment_ref, "amount": b1.payable},
            t_late,
        )
        code, _ = process_payment_webhook(ts, sig, raw)

    assert code == 200
    b1.refresh_from_db()
    b2.refresh_from_db()
    assert b2.status == Booking.Status.PAID
    assert b1.status == Booking.Status.REFUND_REQUIRED


def test_tc19_bad_signature_and_stale_timestamp(empty_event):
    u1 = make_customer(1)
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    with freeze_clock(now):
        b, _ = create_seat_hold(u1, empty_event, ["C-1", "C-2"])
        ts, sig, raw = signed_webhook(
            {"event_id": "e_bad", "type": "payment.succeeded", "payment_ref": b.payment_ref, "amount": b.payable},
            now,
        )
        c1, _ = process_payment_webhook(ts, sig, raw.replace(b"e_bad", b"e_baX"))
        assert c1 == 400

        old_ts, old_sig, old_raw = signed_webhook(
            {"event_id": "e_old", "type": "payment.succeeded", "payment_ref": b.payment_ref, "amount": b.payable},
            now - timedelta(minutes=6),
        )
        c2, _ = process_payment_webhook(old_ts, old_sig, old_raw)
        assert c2 == 400

    b.refresh_from_db()
    assert b.status == Booking.Status.HELD


def test_tc20_idor_404_and_report_403(empty_event):
    u_a, u_b = make_customer(1), make_customer(2)
    b_a, _ = create_seat_hold(u_a, empty_event, ["C-1", "C-2"])

    client = APIClient()
    client.force_authenticate(user=u_b)

    assert client.get(f"/api/bookings/{b_a.id}").status_code == 404
    assert client.get(f"/api/organizer/events/{empty_event.slug}/reports/daily").status_code == 403


def test_tc22_constant_sql_queries(empty_event):
    organizer = User.objects.get(email="organizer@example.com")
    client = APIClient()
    client.force_authenticate(user=organizer)

    with CaptureQueriesContext(connection) as q10:
        r10 = client.get(f"/api/organizer/events/{empty_event.slug}/reports/bookings?limit=10")
    with CaptureQueriesContext(connection) as q100:
        r100 = client.get(f"/api/organizer/events/{empty_event.slug}/reports/bookings?limit=100")

    assert r10.status_code == 200 and r100.status_code == 200
    assert len(q10) == len(q100)
