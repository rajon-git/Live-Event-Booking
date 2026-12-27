import io
import uuid
from datetime import datetime, timedelta, timezone
from django.core.management.base import BaseCommand
from django.db import connection, transaction

from ticketing.models import Event, EventRow, Seat, Section, User, Venue


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument("--count", type=int, default=200000)

    def handle(self, *args, **options):
        count = options["count"]
        organizer, _ = User.objects.get_or_create(
            email="organizer@example.com",
            defaults={"username": "organizer", "role": User.Role.ORGANIZER},
        )
        venue, _ = Venue.objects.get_or_create(name="National Stadium", defaults={"timezone": "Asia/Dhaka"})
        event, created = Event.objects.get_or_create(
            slug="mega-festival-2027",
            defaults={
                "venue": venue,
                "organizer": organizer,
                "name": "Mega Festival 2027",
                "starts_at": datetime(2027, 2, 15, 13, 0, 0, tzinfo=timezone.utc),
                "timezone": "Asia/Dhaka",
            },
        )

        existing = set(User.objects.filter(email__startswith="bench_user_").values_list("email", flat=True))
        new_users = []
        for i in range(500):
            email = f"bench_user_{i:04d}@example.com"
            if email not in existing:
                new_users.append(
                    User(username=f"bench_user_{i:04d}", email=email, role=User.Role.CUSTOMER, password="!")
                )
        if new_users:
            User.objects.bulk_create(new_users, batch_size=500)
        customer_ids = list(
            User.objects.filter(email__startswith="bench_user_").values_list("id", flat=True)
        )

        if created:
            for idx, (code, name, price) in enumerate(
                [("VIP", "VIP", 350000), ("GOLD", "Gold", 225000), ("SILVER", "Silver", 127500)], 1
            ):
                sec = Section.objects.create(
                    event=event, code=code, name=name, price=price, display_order=idx
                )
                row = EventRow.objects.create(
                    event=event, section=sec, label=f"{code[0]}1", row_order=idx, seat_count=100
                )
                Seat.objects.bulk_create(
                    [Seat(event=event, section=sec, row=row, number=n, label=f"{row.label}-{n}") for n in range(1, 101)]
                )

        base_dt = datetime(2027, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        now_iso = datetime.now(timezone.utc).isoformat()
        payables = [2500, 4444, 7220, 8199, 12000, 20444]

        buf = io.StringIO()
        for i in range(count):
            bid = str(uuid.uuid4())
            uid = customer_ids[i % len(customer_ids)]
            day_offset = i % 28
            if day_offset >= 10:
                day_offset += 1
            if day_offset >= 20:
                day_offset += 1
            paid_dt = base_dt + timedelta(days=day_offset, seconds=(i * 17) % 86400)
            payable = payables[i % len(payables)]
            payable_p = payable * 100
            paid_iso = paid_dt.isoformat()
            exp_iso = (paid_dt + timedelta(minutes=8)).isoformat()
            ref = f"BENCH-{i:07d}-{bid[:6]}"
            buf.write(
                f"{bid}\t{event.id}\t{uid}\tPAID\t\\N\t{ref}\t\t"
                f"{paid_iso}\t{exp_iso}\t{paid_iso}\t"
                f"{payable_p}\t0\t{payable_p}\t0\t\t10000\t20000\t{payable}\t0\t\t"
                f"{now_iso}\t{now_iso}\n"
            )

        buf.seek(0)
        cols = (
            "id, event_id, user_id, status, idempotency_key, payment_ref, coupon_code, "
            "hold_created_at, expires_at, paid_at, gross, early_bird, subtotal, "
            "discount, applied_discount_code, service_fee, vat, "
            "payable, refunded, mismatch_note, created_at, updated_at"
        )
        with transaction.atomic():
            with connection.cursor() as cur:
                with cur.copy(f"COPY ticketing_booking ({cols}) FROM STDIN") as copy:
                    copy.write(buf.read())

        with connection.cursor() as cur:
            cur.execute("ANALYZE ticketing_booking;")

        self.stdout.write(self.style.SUCCESS(f"Inserted {count} paid bookings for {event.slug}."))
