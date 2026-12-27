from datetime import timedelta
import uuid
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction

from ticketing.clock import server_now
from ticketing.models import Booking, BookingSeat, EventRow, Promotion, Seat, SeatEventLog
from ticketing.pricing import price_booking
from ticketing.validation import find_new_lonely_seats


class HoldValidationError(Exception):
    def __init__(self, violations, status_code=400):
        self.violations = violations
        self.status_code = status_code
        super().__init__("Hold validation failed")


class SeatConflictError(Exception):
    def __init__(self, taken_seats):
        self.taken_seats = taken_seats
        super().__init__("Seats already taken")


def load_event_promotions(event):
    promos = Promotion.objects.filter(event=event, is_active=True)
    return [
        {
            "code": p.code,
            "promo_type": p.promo_type,
            "discount_bps": p.discount_bps,
            "eligible_section_codes": list(p.eligible_section_codes or []),
            "min_seats": p.min_seats,
            "min_subtotal": p.min_subtotal,
            "max_discount": p.max_discount,
            "valid_until": p.valid_until,
            "priority": p.priority,
        }
        for p in promos
    ]


def broadcast_seat_changes(event_id, logs):
    if not logs:
        return
    channel_layer = get_channel_layer()
    if channel_layer is None:
        return
    payload = {
        "type": "seat_update",
        "events": [
            {
                "seq": log.id,
                "seat_id": log.seat_id,
                "label": log.seat_label,
                "status": log.status,
            }
            for log in logs
        ],
    }
    async_to_sync(channel_layer.group_send)(f"event_{event_id}", payload)


def expire_stale_holds(event_id, row_ids=None):
    now = server_now()
    stale_qs = Booking.objects.filter(
        event_id=event_id,
        status=Booking.Status.HELD,
        expires_at__lte=now,
    )
    if row_ids is not None:
        stale_qs = stale_qs.filter(booking_seats__seat__row_id__in=row_ids).distinct()

    stale_ids = list(stale_qs.values_list("id", flat=True))
    if not stale_ids:
        return []

    Booking.objects.filter(id__in=stale_ids, status=Booking.Status.HELD).update(
        status=Booking.Status.EXPIRED,
        updated_at=now,
    )
    expired_seats = list(
        BookingSeat.objects.select_related("seat").filter(
            booking_id__in=stale_ids, status=BookingSeat.Status.HELD
        )
    )
    BookingSeat.objects.filter(booking_id__in=stale_ids, status=BookingSeat.Status.HELD).update(
        status=BookingSeat.Status.EXPIRED
    )
    return SeatEventLog.objects.bulk_create(
        [
            SeatEventLog(
                event_id=event_id,
                seat_id=bs.seat_id,
                seat_label=bs.seat.label,
                status="FREE",
                created_at=now,
            )
            for bs in expired_seats
        ]
    )


def create_seat_hold(user, event, seat_labels, coupon_code="", idempotency_key=None):
    unique_labels = list(dict.fromkeys(lbl.strip().upper() for lbl in seat_labels if lbl.strip()))
    violations = []

    if not unique_labels:
        raise HoldValidationError(
            [{"rule_id": "EMPTY_SELECTION", "seats": [], "message": "Select at least one seat."}]
        )

    if len(unique_labels) > event.max_seats_per_booking:
        violations.append(
            {
                "rule_id": "MAX_SEATS_EXCEEDED",
                "seats": unique_labels,
                "message": f"A booking can have at most {event.max_seats_per_booking} seats.",
            }
        )

    requested_seats = list(
        Seat.objects.select_related("section", "row").filter(event=event, label__in=unique_labels)
    )
    found_labels = {s.label for s in requested_seats}
    missing = [lbl for lbl in unique_labels if lbl not in found_labels]
    if missing:
        violations.append(
            {
                "rule_id": "INVALID_SEATS",
                "seats": missing,
                "message": f"Seats not found in this event: {', '.join(missing)}.",
            }
        )
        raise HoldValidationError(violations)

    affected_row_ids = sorted({s.row_id for s in requested_seats})
    logs_to_broadcast = []

    with transaction.atomic():
        if idempotency_key:
            existing = (
                Booking.objects.select_for_update()
                .filter(user=user, event=event, idempotency_key=idempotency_key)
                .first()
            )
            if existing is not None:
                return existing, False

        list(EventRow.objects.select_for_update().filter(id__in=affected_row_ids).order_by("id"))

        logs_to_broadcast.extend(expire_stale_holds(event.id, affected_row_ids))
        now = server_now()

        active_bseats = list(
            BookingSeat.objects.select_related("seat").filter(
                event=event,
                seat__row_id__in=affected_row_ids,
                status__in=[BookingSeat.Status.HELD, BookingSeat.Status.PAID],
            )
        )
        active_seat_ids = {bs.seat_id for bs in active_bseats}
        sorted_requested = sorted(requested_seats, key=lambda x: (x.row.row_order, x.number))
        taken = [s.label for s in sorted_requested if s.id in active_seat_ids]
        if taken:
            raise SeatConflictError(taken)

        total_free = None
        if event.allow_last_pair_split and len(requested_seats) == 1:
            total_seats = Seat.objects.filter(event=event).count()
            total_active = BookingSeat.objects.filter(
                event=event,
                status__in=[BookingSeat.Status.HELD, BookingSeat.Status.PAID],
            ).exclude(
                status=BookingSeat.Status.HELD,
                booking__expires_at__lte=now,
            ).count()
            total_free = total_seats - total_active

        row_seats_map = {rid: [] for rid in affected_row_ids}
        for seat in Seat.objects.filter(row_id__in=affected_row_ids).only("row_id", "number", "label"):
            row_seats_map[seat.row_id].append((seat.number, seat.label))

        occupied_by_row = {rid: set() for rid in affected_row_ids}
        for bs in active_bseats:
            occupied_by_row[bs.seat.row_id].add(bs.seat.number)

        selected_by_row = {rid: set() for rid in affected_row_ids}
        for seat in requested_seats:
            selected_by_row[seat.row_id].add(seat.number)

        for rid in affected_row_ids:
            lonely_labels = find_new_lonely_seats(
                row_seats=row_seats_map[rid],
                occupied_before=occupied_by_row[rid],
                selected_numbers=selected_by_row[rid],
                allow_last_pair_split=event.allow_last_pair_split,
                total_free_in_event=total_free,
            )
            for lbl in lonely_labels:
                violations.append(
                    {
                        "rule_id": "NO_LONELY_SEAT",
                        "seats": [lbl],
                        "message": f"Selection leaves seat {lbl} alone.",
                    }
                )

        if violations:
            raise HoldValidationError(violations)

        seat_inputs = [
            {
                "seat_id": s.id,
                "label": s.label,
                "section_code": s.section.code,
                "row_order": s.row.row_order,
                "seat_number": s.number,
                "price": s.section.price,
            }
            for s in requested_seats
        ]
        fee_cfg = {
            "service_fee_bps": event.service_fee_bps,
            "service_fee_min": event.service_fee_min,
            "service_fee_max": event.service_fee_max,
            "vat_bps": event.vat_bps,
        }
        priced = price_booking(seat_inputs, load_event_promotions(event), coupon_code, now, fee_cfg)

        booking = Booking.objects.create(
            event=event,
            user=user,
            status=Booking.Status.HELD,
            idempotency_key=idempotency_key or None,
            payment_ref=f"PAY-{uuid.uuid4().hex[:12].upper()}",
            coupon_code=(coupon_code or "").strip().upper(),
            hold_created_at=now,
            expires_at=now + timedelta(seconds=event.hold_duration_seconds),
            gross=priced["gross"],
            early_bird=priced["early_bird"],
            subtotal=priced["subtotal"],
            discount=priced["discount"],
            applied_discount_code=priced["applied_discount_code"],
            service_fee=priced["service_fee"],
            vat=priced["vat"],
            payable=priced["payable"],
        )

        BookingSeat.objects.bulk_create(
            [
                BookingSeat(
                    booking=booking,
                    event=event,
                    seat_id=b["seat_id"],
                    status=BookingSeat.Status.HELD,
                    base_price=b["base_price"],
                    early_bird=b["early_bird"],
                    discount_share=b["discount_share"],
                    net_price=b["net_price"],
                )
                for b in priced["seat_breakdowns"]
            ]
        )

        new_logs = SeatEventLog.objects.bulk_create(
            [
                SeatEventLog(
                    event=event,
                    seat_id=b["seat_id"],
                    seat_label=b["label"],
                    status="HELD",
                    created_at=now,
                )
                for b in priced["seat_breakdowns"]
            ]
        )
        logs_to_broadcast.extend(new_logs)
        transaction.on_commit(lambda: broadcast_seat_changes(event.id, logs_to_broadcast))

    return booking, True
