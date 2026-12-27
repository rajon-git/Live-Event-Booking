from django.db import transaction

from ticketing.clock import server_now
from ticketing.models import Booking, BookingSeat, EventRow, SeatEventLog
from ticketing.pricing import calculate_seat_refund
from ticketing.services.holds import broadcast_seat_changes


class CancellationError(Exception):
    pass


def cancel_booking_seats(booking, seat_labels=None):
    now = server_now()
    logs_to_broadcast = []

    with transaction.atomic():
        locked = Booking.objects.select_for_update().select_related("event").get(id=booking.id)
        if locked.status != Booking.Status.PAID:
            raise CancellationError("Only paid bookings can be cancelled.")

        paid_seats = list(locked.booking_seats.select_related("seat").filter(status=BookingSeat.Status.PAID))
        if not paid_seats:
            raise CancellationError("No active seats left to cancel.")

        if seat_labels:
            requested = {lbl.strip().upper() for lbl in seat_labels}
            targets = [bs for bs in paid_seats if bs.seat.label in requested]
            missing = sorted(requested - {bs.seat.label for bs in targets})
            if missing:
                raise CancellationError(f"Seats not cancellable: {', '.join(missing)}")
        else:
            targets = paid_seats

        row_ids = sorted({bs.seat.row_id for bs in targets})
        list(EventRow.objects.select_for_update().filter(id__in=row_ids).order_by("id"))

        total_refund = 0
        tier_label = "0%"
        details = []

        for bs in targets:
            refund_p, tier_label = calculate_seat_refund(
                bs.net_price, locked.event.starts_at, now
            )
            bs.status = BookingSeat.Status.CANCELLED
            bs.refunded = refund_p
            bs.cancelled_at = now
            bs.save(update_fields=["status", "refunded", "cancelled_at"])
            total_refund += refund_p
            details.append(
                {
                    "seat": bs.seat.label,
                    "net_price": bs.net_price,
                    "refund": refund_p,
                    "tier": tier_label,
                }
            )
            logs_to_broadcast.append(
                SeatEventLog(
                    event_id=locked.event_id,
                    seat_id=bs.seat_id,
                    seat_label=bs.seat.label,
                    status="FREE",
                    created_at=now,
                )
            )

        SeatEventLog.objects.bulk_create(logs_to_broadcast)

        locked.refunded += total_refund
        if not locked.booking_seats.filter(status=BookingSeat.Status.PAID).exists():
            locked.status = Booking.Status.CANCELLED
        locked.updated_at = now
        locked.save(update_fields=["refunded", "status", "updated_at"])

        event_id = locked.event_id
        transaction.on_commit(lambda: broadcast_seat_changes(event_id, logs_to_broadcast))

    return {
        "booking_id": str(locked.id),
        "booking_status": locked.status,
        "tier": tier_label,
        "refund": total_refund,
        "seats": details,
    }
