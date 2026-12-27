from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import uuid
from django.core.management.base import BaseCommand
from django.db import transaction

from ticketing.clock import freeze_clock
from ticketing.models import (
    Booking,
    BookingSeat,
    Event,
    EventRow,
    Promotion,
    Seat,
    Section,
    Ticket,
    User,
    Venue,
)
from ticketing.services.holds import create_seat_hold

DHAKA = ZoneInfo("Asia/Dhaka")

APPENDIX_B_BOOKINGS = [
    ("B1", "2026-12-30T17:45:00Z", ["A-1", "A-2"], ""),
    ("B2", "2026-12-30T18:15:00Z", ["C-1", "C-2", "C-3", "C-4"], "STAGE15"),
    ("B3", "2026-12-31T17:59:59Z", ["G-1", "G-2", "G-3"], "STAGE15"),
    ("B4", "2026-12-31T18:00:00Z", ["G-4", "G-5", "G-6"], "STAGE15"),
    ("B5", "2027-01-09T18:00:00Z", ["D-5", "D-6", "D-7", "H-8"], "STAGE15"),
    ("B6", "2027-01-10T06:30:00Z", ["A-3", "A-4", "A-5", "A-6", "A-7", "A-8"], ""),
]


class Command(BaseCommand):
    @transaction.atomic
    def handle(self, *args, **options):
        organizer, _ = User.objects.get_or_create(
            email="organizer@example.com",
            defaults={"username": "organizer", "role": User.Role.ORGANIZER},
        )
        organizer.set_password("organizer123!")
        organizer.save()

        customer, _ = User.objects.get_or_create(
            email="customer@example.com",
            defaults={"username": "customer", "role": User.Role.CUSTOMER},
        )
        customer.set_password("customer123!")
        customer.save()

        venue, _ = Venue.objects.get_or_create(
            name="Dhaka Concert Hall",
            defaults={"timezone": "Asia/Dhaka"},
        )

        event_start = datetime(2027, 1, 15, 19, 0, 0, tzinfo=DHAKA).astimezone(timezone.utc)
        event, created = Event.objects.get_or_create(
            slug="dhaka-winter-concert",
            defaults={
                "venue": venue,
                "organizer": organizer,
                "name": "Dhaka Winter Concert",
                "starts_at": event_start,
                "timezone": "Asia/Dhaka",
                "max_seats_per_booking": 6,
                "hold_duration_seconds": 480,
                "allow_last_pair_split": True,
            },
        )

        if created:
            section_specs = [
                ("VIP", "VIP", 350000, 1, ["A", "B"], 10),
                ("GOLD", "Gold", 225000, 2, ["C", "D", "E", "F"], 12),
                ("SILVER", "Silver", 127500, 3, ["G", "H", "J", "K", "L", "M"], 15),
            ]
            row_order = 1
            seats_to_create = []
            for code, name, price, order, row_labels, per_row in section_specs:
                section = Section.objects.create(
                    event=event,
                    code=code,
                    name=name,
                    price=price,
                    display_order=order,
                )
                for rlabel in row_labels:
                    erow = EventRow.objects.create(
                        event=event,
                        section=section,
                        label=rlabel,
                        row_order=row_order,
                        seat_count=per_row,
                    )
                    row_order += 1
                    for num in range(1, per_row + 1):
                        seats_to_create.append(
                            Seat(
                                event=event,
                                section=section,
                                row=erow,
                                number=num,
                                label=f"{rlabel}-{num}",
                            )
                        )
            Seat.objects.bulk_create(seats_to_create)

            Promotion.objects.bulk_create(
                [
                    Promotion(
                        event=event,
                        code="P1_EARLY_BIRD",
                        promo_type=Promotion.PromoType.EARLY_BIRD,
                        discount_bps=1200,
                        eligible_section_codes=["GOLD", "SILVER"],
                        valid_until=datetime(2027, 1, 1, 0, 0, 0, tzinfo=DHAKA).astimezone(timezone.utc),
                        priority=1,
                    ),
                    Promotion(
                        event=event,
                        code="P2_GROUP",
                        promo_type=Promotion.PromoType.GROUP,
                        discount_bps=800,
                        min_seats=4,
                        priority=2,
                    ),
                    Promotion(
                        event=event,
                        code="STAGE15",
                        promo_type=Promotion.PromoType.COUPON,
                        discount_bps=1500,
                        min_subtotal=500000,
                        max_discount=60000,
                        valid_until=datetime(2027, 1, 10, 0, 0, 0, tzinfo=DHAKA).astimezone(timezone.utc),
                        priority=3,
                    ),
                ]
            )

        for ref_code, iso_ts, seats, coupon in APPENDIX_B_BOOKINGS:
            idem = f"seed-{ref_code}"
            if Booking.objects.filter(event=event, idempotency_key=idem).exists():
                continue
            ts = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
            with freeze_clock(ts):
                booking, _ = create_seat_hold(
                    user=customer,
                    event=event,
                    seat_labels=seats,
                    coupon_code=coupon,
                    idempotency_key=idem,
                )
                booking.status = Booking.Status.PAID
                booking.paid_at = ts
                booking.save(update_fields=["status", "paid_at"])
                booking.booking_seats.update(status=BookingSeat.Status.PAID)
                for bs in booking.booking_seats.all():
                    Ticket.objects.get_or_create(
                        booking_seat=bs,
                        defaults={
                            "booking": booking,
                            "ticket_code": f"TKT-{uuid.uuid4().hex[:10].upper()}",
                            "issued_at": ts,
                        },
                    )

        self.stdout.write(self.style.SUCCESS("Seeded Concert bookings."))
