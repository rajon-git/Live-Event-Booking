import os
import uuid
from django.contrib.auth import authenticate
from django.db import transaction
from django.db.models import Max
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken

from ticketing.clock import server_now
from ticketing.models import Booking, BookingSeat, Event, EventRow, Seat, SeatEventLog, Section
from ticketing.permissions import HoldCreateThrottle
from ticketing.pricing import price_booking
from ticketing.serializers import BookingSerializer
from ticketing.services.cancellations import CancellationError, cancel_booking_seats
from ticketing.services.holds import (
    HoldValidationError,
    SeatConflictError,
    create_seat_hold,
    expire_stale_holds,
    load_event_promotions,
)
from ticketing.services.payments import process_payment_webhook
from ticketing.tasks import deliver_fake_gateway_webhook


@api_view(["POST"])
@permission_classes([AllowAny])
def auth_login(request):
    email = (request.data.get("email") or "").strip().lower()
    password = request.data.get("password") or ""
    user = authenticate(request, username=email, password=password)
    if user is None:
        return Response({"error": "Invalid credentials"}, status=status.HTTP_401_UNAUTHORIZED)
    refresh = RefreshToken.for_user(user)
    return Response(
        {
            "id": user.id,
            "email": user.email,
            "role": user.role,
            "access": str(refresh.access_token),
            "refresh": str(refresh),
            "server_time": server_now().isoformat(),
        }
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def auth_refresh(request):
    refresh_token = request.data.get("refresh") or ""
    if not refresh_token:
        return Response({"error": "Refresh token required"}, status=status.HTTP_400_BAD_REQUEST)
    try:
        refresh = RefreshToken(refresh_token)
        return Response({"access": str(refresh.access_token)})
    except Exception:
        return Response({"error": "Invalid or expired refresh token"}, status=status.HTTP_401_UNAUTHORIZED)


@api_view(["POST"])
@permission_classes([AllowAny])
def auth_logout(request):
    return Response({"status": "logged_out"})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def auth_me(request):
    return Response(
        {
            "id": request.user.id,
            "email": request.user.email,
            "role": request.user.role,
            "server_time": server_now().isoformat(),
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def event_seat_map(request, event_slug):
    event = get_object_or_404(Event, slug=event_slug)
    now = server_now()

    with transaction.atomic():
        expire_stale_holds(event.id)

    since_seq = request.query_params.get("since_seq")
    latest_seq = SeatEventLog.objects.filter(event=event).aggregate(m=Max("id"))["m"] or 0

    if since_seq is not None:
        try:
            seq_num = int(since_seq)
        except ValueError:
            return Response({"error": "Invalid since_seq"}, status=400)
        deltas = list(
            SeatEventLog.objects.filter(event=event, id__gt=seq_num)
            .order_by("id")
            .values("id", "seat_id", "seat_label", "status")[:500]
        )
        return Response(
            {
                "mode": "delta",
                "latest_seq": latest_seq,
                "server_time": now.isoformat(),
                "events": [
                    {
                        "seq": d["id"],
                        "seat_id": d["seat_id"],
                        "label": d["seat_label"],
                        "status": d["status"],
                    }
                    for d in deltas
                ],
            }
        )

    sections = list(
        Section.objects.filter(event=event).values("id", "code", "name", "price", "display_order")
    )
    rows = list(
        EventRow.objects.filter(event=event)
        .select_related("section")
        .order_by("row_order")
        .values("id", "label", "row_order", "seat_count", "section__code")
    )
    active_map = dict(
        BookingSeat.objects.filter(
            event=event, status__in=[BookingSeat.Status.HELD, BookingSeat.Status.PAID]
        ).values_list("seat_id", "status")
    )
    seats = list(
        Seat.objects.filter(event=event)
        .select_related("row", "section")
        .order_by("row__row_order", "number")
    )

    return Response(
        {
            "event": {
                "id": event.id,
                "slug": event.slug,
                "name": event.name,
                "starts_at": event.starts_at.isoformat(),
                "timezone": event.timezone,
                "max_seats_per_booking": event.max_seats_per_booking,
                "hold_duration_seconds": event.hold_duration_seconds,
            },
            "server_time": now.isoformat(),
            "latest_seq": latest_seq,
            "sections": sections,
            "rows": [
                {
                    "id": r["id"],
                    "label": r["label"],
                    "row_order": r["row_order"],
                    "seat_count": r["seat_count"],
                    "section_code": r["section__code"],
                }
                for r in rows
            ],
            "seats": [
                {
                    "id": s.id,
                    "label": s.label,
                    "row_label": s.row.label,
                    "number": s.number,
                    "section_code": s.section.code,
                    "price": s.section.price,
                    "status": active_map.get(s.id, "FREE"),
                }
                for s in seats
            ],
        }
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def price_preview(request, event_slug):
    event = get_object_or_404(Event, slug=event_slug)
    seat_labels = request.data.get("seats") or []
    coupon = request.data.get("coupon") or ""

    seats = list(
        Seat.objects.select_related("section", "row").filter(
            event=event, label__in=[s.strip().upper() for s in seat_labels]
        )
    )
    if not seats:
        return Response({"error": "No valid seats provided"}, status=400)

    seat_inputs = [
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
    fee_cfg = {
        "service_fee_bps": event.service_fee_bps,
        "service_fee_min": event.service_fee_min,
        "service_fee_max": event.service_fee_max,
        "vat_bps": event.vat_bps,
    }
    priced = price_booking(seat_inputs, load_event_promotions(event), coupon, server_now(), fee_cfg)
    return Response(priced)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@throttle_classes([HoldCreateThrottle])
def holds_create(request):
    event_slug = request.data.get("event_slug") or "dhaka-winter-concert"
    event = get_object_or_404(Event, slug=event_slug)
    seat_labels = request.data.get("seats") or []
    coupon_code = request.data.get("coupon") or ""
    idempotency_key = request.headers.get("Idempotency-Key") or request.data.get("idempotency_key")

    try:
        booking, created = create_seat_hold(
            user=request.user,
            event=event,
            seat_labels=seat_labels,
            coupon_code=coupon_code,
            idempotency_key=idempotency_key,
        )
    except SeatConflictError as exc:
        return Response(
            {
                "error": "SEATS_TAKEN",
                "taken_seats": exc.taken_seats,
                "violations": [
                    {
                        "rule_id": "SEAT_ALREADY_TAKEN",
                        "seats": exc.taken_seats,
                        "message": f"Seats already taken: {', '.join(exc.taken_seats)}",
                    }
                ],
            },
            status=status.HTTP_409_CONFLICT,
        )
    except HoldValidationError as exc:
        return Response({"violations": exc.violations}, status=exc.status_code)

    booking = Booking.objects.prefetch_related(
        "booking_seats__seat__section", "tickets__booking_seat__seat"
    ).get(id=booking.id)
    return Response(
        {"booking": BookingSerializer(booking).data, "server_time": server_now().isoformat()},
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def my_bookings_list(request):
    qs = (
        Booking.objects.filter(user=request.user)
        .select_related("event")
        .prefetch_related("booking_seats__seat__section", "tickets__booking_seat__seat")
        .order_by("-created_at")
    )
    return Response(
        {"bookings": BookingSerializer(qs, many=True).data, "server_time": server_now().isoformat()}
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def booking_detail(request, booking_id):
    booking = (
        Booking.objects.filter(id=booking_id, user=request.user)
        .select_related("event")
        .prefetch_related("booking_seats__seat__section", "tickets__booking_seat__seat")
        .first()
    )
    if booking is None:
        return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)
    return Response(
        {"booking": BookingSerializer(booking).data, "server_time": server_now().isoformat()}
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def booking_cancel(request, booking_id):
    booking = Booking.objects.filter(id=booking_id, user=request.user).first()
    if booking is None:
        return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)

    seat_labels = request.data.get("seats")
    try:
        result = cancel_booking_seats(booking=booking, seat_labels=seat_labels)
    except CancellationError as exc:
        return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(result)


@csrf_exempt
def payment_webhook_view(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed"}, status=405)

    code, payload = process_payment_webhook(
        timestamp_header=request.headers.get("X-Timestamp", ""),
        signature_header=request.headers.get("X-Signature", ""),
        raw_body=request.body,
    )
    return JsonResponse(payload, status=code)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def fake_gateway_action(request, booking_id):
    booking = Booking.objects.filter(id=booking_id, user=request.user).first()
    if booking is None:
        return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)

    action = request.data.get("action", "succeed")
    skip_wait = bool(request.data.get("skip_wait", False))
    event_id = f"evt_{uuid.uuid4().hex[:10]}"
    webhook_url = os.environ.get("INTERNAL_WEBHOOK_URL") or request.build_absolute_uri("/webhooks/payment")

    if action == "succeed":
        event_type, send_twice, delay = "payment.succeeded", False, 0
    elif action == "fail":
        event_type, send_twice, delay = "payment.failed", False, 0
    elif action == "succeed_twice":
        event_type, send_twice, delay = "payment.succeeded", True, 0
    elif action == "succeed_delayed":
        event_type, send_twice, delay = "payment.succeeded", False, 0 if skip_wait else 540
    else:
        return Response({"error": "Unknown gateway action"}, status=400)

    deliver_fake_gateway_webhook.delay(
        webhook_url=webhook_url,
        event_id=event_id,
        event_type=event_type,
        payment_ref=booking.payment_ref,
        amount=booking.payable,
        delay_seconds=delay,
        send_twice=send_twice,
    )
    return Response({"queued": True, "event_id": event_id, "action": action, "delay_seconds": delay})
