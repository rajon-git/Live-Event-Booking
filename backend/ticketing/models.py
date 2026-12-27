import uuid
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Index, Q, UniqueConstraint


class User(AbstractUser):
    class Role(models.TextChoices):
        CUSTOMER = "CUSTOMER", "Customer"
        ORGANIZER = "ORGANIZER", "Organizer"

    email = models.EmailField(unique=True)
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.CUSTOMER)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["username"]


class Venue(models.Model):
    name = models.CharField(max_length=200)
    timezone = models.CharField(max_length=64, default="Asia/Dhaka")

    def __str__(self):
        return self.name


class Event(models.Model):
    venue = models.ForeignKey(Venue, on_delete=models.PROTECT, related_name="events")
    organizer = models.ForeignKey(User, on_delete=models.PROTECT, related_name="organized_events")
    slug = models.SlugField(unique=True)
    name = models.CharField(max_length=200)
    starts_at = models.DateTimeField()
    timezone = models.CharField(max_length=64, default="Asia/Dhaka")
    max_seats_per_booking = models.PositiveSmallIntegerField(default=6)
    hold_duration_seconds = models.PositiveIntegerField(default=480)
    allow_last_pair_split = models.BooleanField(default=True)
    service_fee_bps = models.PositiveIntegerField(default=250)
    service_fee_min = models.PositiveIntegerField(default=4000)
    service_fee_max = models.PositiveIntegerField(default=15000)
    vat_bps = models.PositiveIntegerField(default=500)

    def __str__(self):
        return self.name


class Section(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="sections")
    code = models.CharField(max_length=32)
    name = models.CharField(max_length=100)
    price = models.PositiveIntegerField()
    display_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            UniqueConstraint(fields=["event", "code"], name="uniq_section_event_code"),
        ]
        ordering = ["display_order", "id"]


class EventRow(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="rows")
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="rows")
    label = models.CharField(max_length=16)
    row_order = models.PositiveSmallIntegerField()
    seat_count = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [
            UniqueConstraint(fields=["event", "label"], name="uniq_row_event_label"),
        ]
        ordering = ["row_order", "id"]


class Seat(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="seats")
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="seats")
    row = models.ForeignKey(EventRow, on_delete=models.CASCADE, related_name="seats")
    number = models.PositiveSmallIntegerField()
    label = models.CharField(max_length=16)

    class Meta:
        constraints = [
            UniqueConstraint(fields=["event", "label"], name="uniq_seat_event_label"),
            UniqueConstraint(fields=["row", "number"], name="uniq_seat_row_number"),
        ]
        indexes = [
            Index(fields=["event", "row", "number"], name="idx_seat_event_row_num"),
        ]
        ordering = ["row__row_order", "number"]


class Promotion(models.Model):
    class PromoType(models.TextChoices):
        EARLY_BIRD = "EARLY_BIRD", "Early Bird"
        GROUP = "GROUP", "Group Discount"
        COUPON = "COUPON", "Coupon Discount"

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="promotions")
    code = models.CharField(max_length=64)
    promo_type = models.CharField(max_length=16, choices=PromoType.choices)
    discount_bps = models.PositiveIntegerField()
    eligible_section_codes = models.JSONField(default=list, blank=True)
    min_seats = models.PositiveSmallIntegerField(null=True, blank=True)
    min_subtotal = models.PositiveIntegerField(null=True, blank=True)
    max_discount = models.PositiveIntegerField(null=True, blank=True)
    valid_until = models.DateTimeField(null=True, blank=True)
    priority = models.PositiveSmallIntegerField(default=10)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            UniqueConstraint(fields=["event", "code"], name="uniq_promo_event_code"),
        ]


class Booking(models.Model):
    class Status(models.TextChoices):
        HELD = "HELD", "Held"
        PAID = "PAID", "Paid"
        EXPIRED = "EXPIRED", "Expired"
        PAYMENT_FAILED = "PAYMENT_FAILED", "Payment Failed"
        CANCELLED = "CANCELLED", "Cancelled"
        REFUND_REQUIRED = "REFUND_REQUIRED", "Refund Required"
        AMOUNT_MISMATCH = "AMOUNT_MISMATCH", "Amount Mismatch"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="bookings")
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="bookings")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.HELD)
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)
    payment_ref = models.CharField(max_length=64, unique=True)
    coupon_code = models.CharField(max_length=64, blank=True, default="")

    hold_created_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    paid_at = models.DateTimeField(null=True, blank=True)

    gross = models.BigIntegerField()
    early_bird = models.BigIntegerField(default=0)
    subtotal = models.BigIntegerField()
    discount = models.BigIntegerField(default=0)
    applied_discount_code = models.CharField(max_length=64, blank=True, default="")
    service_fee = models.BigIntegerField(default=0)
    vat = models.BigIntegerField(default=0)
    payable = models.BigIntegerField()
    refunded = models.BigIntegerField(default=0)

    mismatch_note = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            UniqueConstraint(
                fields=["user", "event", "idempotency_key"],
                condition=Q(idempotency_key__isnull=False),
                name="uniq_booking_idempotency",
            ),
        ]
        indexes = [
            Index(fields=["event", "status", "paid_at"], name="idx_booking_evt_stat_paid"),
            Index(
                fields=["event", "-paid_at", "-id"],
                condition=Q(paid_at__isnull=False),
                name="idx_booking_keyset_paid",
            ),
            Index(fields=["user", "created_at"], name="idx_booking_user_created"),
            Index(fields=["status", "expires_at"], name="idx_booking_stat_exp"),
        ]


class BookingSeat(models.Model):
    class Status(models.TextChoices):
        HELD = "HELD", "Held"
        PAID = "PAID", "Paid"
        EXPIRED = "EXPIRED", "Expired"
        CANCELLED = "CANCELLED", "Cancelled"

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="booking_seats")
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="booking_seats")
    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, related_name="booking_seats")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.HELD)

    base_price = models.BigIntegerField()
    early_bird = models.BigIntegerField(default=0)
    discount_share = models.BigIntegerField(default=0)
    net_price = models.BigIntegerField()
    refunded = models.BigIntegerField(default=0)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            UniqueConstraint(
                fields=["event", "seat"],
                condition=Q(status__in=["HELD", "PAID"]),
                name="uniq_active_booking_seat",
            ),
            UniqueConstraint(
                fields=["booking", "seat"],
                name="uniq_seat_per_booking",
            ),
        ]
        indexes = [
            Index(fields=["event", "status"], name="idx_bseat_event_status"),
        ]


class PaymentEvent(models.Model):
    event_id = models.CharField(max_length=128)
    payment_ref = models.CharField(max_length=64, db_index=True)
    booking = models.ForeignKey(
        Booking, on_delete=models.SET_NULL, null=True, blank=True, related_name="payment_events"
    )
    event_type = models.CharField(max_length=64)
    amount = models.BigIntegerField(null=True, blank=True)
    timestamp_header = models.CharField(max_length=64, blank=True, default="")
    signature_header = models.CharField(max_length=128, blank=True, default="")
    raw_body = models.TextField()
    signature_valid = models.BooleanField(default=False)
    processed = models.BooleanField(default=False)
    outcome = models.CharField(max_length=64, blank=True, default="")
    received_at = models.DateTimeField()

    class Meta:
        indexes = [
            Index(fields=["event_id"], name="idx_payevt_event_id"),
            Index(fields=["received_at"], name="idx_payevt_received_at"),
        ]


class Ticket(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="tickets")
    booking_seat = models.OneToOneField(BookingSeat, on_delete=models.CASCADE, related_name="ticket")
    ticket_code = models.CharField(max_length=64, unique=True)
    issued_at = models.DateTimeField()


class SeatEventLog(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="seat_logs")
    seat_id = models.PositiveIntegerField()
    seat_label = models.CharField(max_length=16)
    status = models.CharField(max_length=16)
    created_at = models.DateTimeField()

    class Meta:
        indexes = [
            Index(fields=["event", "id"], name="idx_seatlog_event_seq"),
        ]
