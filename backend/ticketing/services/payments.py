import hashlib
import hmac
import json
import uuid
from django.conf import settings
from django.db import transaction

from ticketing.clock import server_now
from ticketing.models import Booking, BookingSeat, EventRow, PaymentEvent, SeatEventLog, Ticket
from ticketing.services.holds import broadcast_seat_changes, expire_stale_holds

WEBHOOK_MAX_SKEW_SECONDS = 300

ALLOWED_TRANSITIONS = {
    Booking.Status.HELD: {
        Booking.Status.PAID,
        Booking.Status.EXPIRED,
        Booking.Status.PAYMENT_FAILED,
        Booking.Status.AMOUNT_MISMATCH,
        Booking.Status.REFUND_REQUIRED,
    },
    Booking.Status.EXPIRED: {
        Booking.Status.PAID,
        Booking.Status.REFUND_REQUIRED,
        Booking.Status.AMOUNT_MISMATCH,
    },
    Booking.Status.PAYMENT_FAILED: {
        Booking.Status.PAID,
        Booking.Status.REFUND_REQUIRED,
        Booking.Status.AMOUNT_MISMATCH,
    },
    Booking.Status.PAID: {Booking.Status.CANCELLED},
    Booking.Status.CANCELLED: set(),
    Booking.Status.REFUND_REQUIRED: set(),
    Booking.Status.AMOUNT_MISMATCH: set(),
}


def compute_webhook_signature(timestamp, raw_body, secret=None):
    key = (secret if secret is not None else settings.WEBHOOK_SECRET).encode("utf-8")
    body_bytes = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
    message = f"{timestamp}.".encode("utf-8") + body_bytes
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def verify_webhook_request(timestamp_header, signature_header, raw_body):
    if not timestamp_header or not signature_header:
        return False, "missing_headers"
    try:
        ts_int = int(timestamp_header)
    except ValueError:
        return False, "invalid_timestamp"

    now_ts = int(server_now().timestamp())
    if abs(now_ts - ts_int) > WEBHOOK_MAX_SKEW_SECONDS:
        return False, "timestamp_out_of_window"

    expected = compute_webhook_signature(timestamp_header, raw_body)
    if not hmac.compare_digest(expected, signature_header.strip()):
        return False, "invalid_signature"
    return True, "ok"


def transition_booking(booking, new_status):
    if booking.status == new_status:
        return
    if new_status not in ALLOWED_TRANSITIONS.get(booking.status, set()):
        raise ValueError(f"Illegal booking transition: {booking.status} -> {new_status}")
    booking.status = new_status


def process_payment_webhook(timestamp_header, signature_header, raw_body):
    from ticketing.tasks import issue_tickets_for_booking

    now = server_now()
    raw_text = raw_body.decode("utf-8", errors="replace")

    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError:
        PaymentEvent.objects.create(
            event_id="malformed",
            payment_ref="",
            event_type="malformed",
            timestamp_header=timestamp_header or "",
            signature_header=signature_header or "",
            raw_body=raw_text,
            signature_valid=False,
            processed=False,
            outcome="invalid_json",
            received_at=now,
        )
        return 400, {"error": "Invalid JSON body"}

    event_id = str(payload.get("event_id", ""))
    event_type = str(payload.get("type", ""))
    payment_ref = str(payload.get("payment_ref", ""))
    amount = payload.get("amount")

    sig_valid, reason = verify_webhook_request(timestamp_header, signature_header, raw_body)
    if not sig_valid:
        PaymentEvent.objects.create(
            event_id=event_id or "unknown",
            payment_ref=payment_ref,
            event_type=event_type or "unknown",
            amount=amount if isinstance(amount, int) else None,
            timestamp_header=timestamp_header or "",
            signature_header=signature_header or "",
            raw_body=raw_text,
            signature_valid=False,
            processed=False,
            outcome=f"rejected:{reason}",
            received_at=now,
        )
        return 400, {"error": reason}

    logs_to_broadcast = []
    should_queue_tickets = False
    booking_id_str = ""

    with transaction.atomic():
        booking = Booking.objects.select_for_update().filter(payment_ref=payment_ref).first()
        event_record = PaymentEvent.objects.create(
            event_id=event_id,
            payment_ref=payment_ref,
            booking=booking,
            event_type=event_type,
            amount=amount if isinstance(amount, int) else None,
            timestamp_header=timestamp_header,
            signature_header=signature_header,
            raw_body=raw_text,
            signature_valid=True,
            processed=False,
            outcome="received",
            received_at=now,
        )

        if booking is None:
            event_record.outcome = "booking_not_found"
            event_record.save(update_fields=["outcome"])
            return 404, {"error": "Booking not found"}

        booking_id_str = str(booking.id)

        if booking.status == Booking.Status.PAID:
            event_record.processed = True
            event_record.outcome = "ignored_already_paid"
            event_record.save(update_fields=["processed", "outcome"])
            paid_cnt = booking.booking_seats.filter(status=BookingSeat.Status.PAID).count()
            if booking.tickets.count() < paid_cnt:
                should_queue_tickets = True
            if should_queue_tickets:
                transaction.on_commit(lambda: issue_tickets_for_booking.delay(booking_id_str))
            return 200, {"status": "ok", "outcome": event_record.outcome}

        if event_type == "payment.failed":
            if booking.status == Booking.Status.HELD:
                bseats = list(booking.booking_seats.select_related("seat").all())
                row_ids = sorted({bs.seat.row_id for bs in bseats})
                list(EventRow.objects.select_for_update().filter(id__in=row_ids).order_by("id"))

                transition_booking(booking, Booking.Status.PAYMENT_FAILED)
                booking.updated_at = now
                booking.save(update_fields=["status", "updated_at"])
                booking.booking_seats.filter(status=BookingSeat.Status.HELD).update(
                    status=BookingSeat.Status.EXPIRED
                )
                logs_to_broadcast.extend(
                    SeatEventLog.objects.bulk_create(
                        [
                            SeatEventLog(
                                event_id=booking.event_id,
                                seat_id=bs.seat_id,
                                seat_label=bs.seat.label,
                                status="FREE",
                                created_at=now,
                            )
                            for bs in bseats
                        ]
                    )
                )
                event_record.outcome = "marked_failed"
            else:
                event_record.outcome = f"ignored_failed_in_{booking.status.lower()}"
            event_record.processed = True
            event_record.save(update_fields=["processed", "outcome"])

        elif event_type == "payment.succeeded":
            if amount != booking.payable:
                transition_booking(booking, Booking.Status.AMOUNT_MISMATCH)
                booking.mismatch_note = (
                    f"Webhook amount {amount} BDT != expected {booking.payable} BDT ({event_id})."
                )
                booking.updated_at = now
                booking.save(update_fields=["status", "mismatch_note", "updated_at"])
                event_record.processed = True
                event_record.outcome = "amount_mismatch"
                event_record.save(update_fields=["processed", "outcome"])
                return 200, {"status": "mismatch_recorded"}

            bseats = list(booking.booking_seats.select_related("seat").all())
            seat_ids = [bs.seat_id for bs in bseats]
            row_ids = sorted({bs.seat.row_id for bs in bseats})

            list(EventRow.objects.select_for_update().filter(id__in=row_ids).order_by("id"))
            logs_to_broadcast.extend(expire_stale_holds(booking.event_id, row_ids))
            booking.refresh_from_db()

            conflicting = BookingSeat.objects.filter(
                event_id=booking.event_id,
                seat_id__in=seat_ids,
                status__in=[BookingSeat.Status.HELD, BookingSeat.Status.PAID],
            ).exclude(booking_id=booking.id).exists()

            if conflicting:
                transition_booking(booking, Booking.Status.REFUND_REQUIRED)
                booking.mismatch_note = (
                    "Payment arrived after hold expiry and seats were claimed by another booking."
                )
                booking.updated_at = now
                booking.save(update_fields=["status", "mismatch_note", "updated_at"])
                event_record.processed = True
                event_record.outcome = "late_payment_refund_required"
                event_record.save(update_fields=["processed", "outcome"])
            else:
                transition_booking(booking, Booking.Status.PAID)
                booking.paid_at = now
                booking.updated_at = now
                booking.save(update_fields=["status", "paid_at", "updated_at"])
                booking.booking_seats.update(status=BookingSeat.Status.PAID)
                logs_to_broadcast.extend(
                    SeatEventLog.objects.bulk_create(
                        [
                            SeatEventLog(
                                event_id=booking.event_id,
                                seat_id=bs.seat_id,
                                seat_label=bs.seat.label,
                                status="PAID",
                                created_at=now,
                            )
                            for bs in bseats
                        ]
                    )
                )
                event_record.processed = True
                event_record.outcome = "confirmed_paid"
                event_record.save(update_fields=["processed", "outcome"])
                should_queue_tickets = True
        else:
            event_record.outcome = "ignored_unknown_type"
            event_record.save(update_fields=["outcome"])

        event_id_num = booking.event_id
        transaction.on_commit(lambda: broadcast_seat_changes(event_id_num, logs_to_broadcast))
        if should_queue_tickets:
            transaction.on_commit(lambda: issue_tickets_for_booking.delay(booking_id_str))

    return 200, {"status": "ok", "outcome": event_record.outcome}


def issue_tickets_sync(booking_id):
    now = server_now()
    created_count = 0
    with transaction.atomic():
        booking = Booking.objects.select_for_update().filter(id=booking_id).first()
        if not booking or booking.status != Booking.Status.PAID:
            return 0
        for bs in booking.booking_seats.filter(status=BookingSeat.Status.PAID):
            _, created = Ticket.objects.get_or_create(
                booking_seat=bs,
                defaults={
                    "booking": booking,
                    "ticket_code": f"TKT-{uuid.uuid4().hex[:10].upper()}",
                    "issued_at": now,
                },
            )
            if created:
                created_count += 1
    return created_count
