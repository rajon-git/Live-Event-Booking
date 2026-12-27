from rest_framework import serializers
from ticketing.models import Booking, BookingSeat, Ticket


class BookingSeatSerializer(serializers.ModelSerializer):
    label = serializers.CharField(source="seat.label", read_only=True)
    section = serializers.CharField(source="seat.section.code", read_only=True)

    class Meta:
        model = BookingSeat
        fields = [
            "seat_id",
            "label",
            "section",
            "status",
            "base_price",
            "early_bird",
            "discount_share",
            "net_price",
            "refunded",
        ]


class TicketSerializer(serializers.ModelSerializer):
    seat_label = serializers.CharField(source="booking_seat.seat.label", read_only=True)

    class Meta:
        model = Ticket
        fields = ["ticket_code", "seat_label", "issued_at"]


class BookingSerializer(serializers.ModelSerializer):
    seats = BookingSeatSerializer(source="booking_seats", many=True, read_only=True)
    tickets = TicketSerializer(many=True, read_only=True)
    event_slug = serializers.CharField(source="event.slug", read_only=True)
    event_name = serializers.CharField(source="event.name", read_only=True)
    event_starts_at = serializers.DateTimeField(source="event.starts_at", read_only=True)

    class Meta:
        model = Booking
        fields = [
            "id",
            "event_slug",
            "event_name",
            "event_starts_at",
            "status",
            "payment_ref",
            "coupon_code",
            "hold_created_at",
            "expires_at",
            "paid_at",
            "gross",
            "early_bird",
            "subtotal",
            "discount",
            "applied_discount_code",
            "service_fee",
            "vat",
            "payable",
            "refunded",
            "mismatch_note",
            "seats",
            "tickets",
        ]
