import base64
import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from django.db import connection
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from ticketing.models import Booking, BookingSeat, Event
from ticketing.permissions import IsOrganizer

DHAKA = ZoneInfo("Asia/Dhaka")


def parse_date_range(request, event):
    start_str = request.query_params.get("start_date")
    end_str = request.query_params.get("end_date")
    if start_str and end_str:
        return date.fromisoformat(start_str), date.fromisoformat(end_str)
    end_d = event.starts_at.astimezone(DHAKA).date()
    return end_d - timedelta(days=29), end_d


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsOrganizer])
def organizer_events_list(request):
    events = list(
        Event.objects.filter(organizer=request.user).values("id", "slug", "name", "starts_at", "timezone")
    )
    return Response({"events": events})


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsOrganizer])
def report_daily_revenue(request, event_slug):
    event = get_object_or_404(Event, slug=event_slug, organizer=request.user)
    start_date, end_date = parse_date_range(request, event)

    start_utc = datetime(start_date.year, start_date.month, start_date.day, tzinfo=DHAKA)
    end_utc = datetime(end_date.year, end_date.month, end_date.day, tzinfo=DHAKA) + timedelta(days=1)

    sql = """
        WITH days AS (
            SELECT generate_series(%s::date, %s::date, interval '1 day')::date AS biz_day
        ),
        daily AS (
            SELECT
                (paid_at AT TIME ZONE %s)::date AS biz_day,
                COUNT(*) AS bookings_count,
                COALESCE(SUM(payable), 0) AS revenue,
                COALESCE(SUM(refunded), 0) AS refunded
            FROM ticketing_booking
            WHERE event_id = %s
              AND status IN ('PAID', 'CANCELLED')
              AND paid_at >= %s
              AND paid_at < %s
            GROUP BY 1
        )
        SELECT
            d.biz_day,
            COALESCE(daily.bookings_count, 0),
            COALESCE(daily.revenue, 0),
            COALESCE(daily.refunded, 0)
        FROM days d
        LEFT JOIN daily ON daily.biz_day = d.biz_day
        ORDER BY d.biz_day ASC;
    """
    with connection.cursor() as cur:
        cur.execute(sql, [start_date, end_date, event.timezone, event.id, start_utc, end_utc])
        rows = [
            {
                "date": r[0].isoformat(),
                "bookings": int(r[1]),
                "revenue": int(r[2]),
                "refunded": int(r[3]),
            }
            for r in cur.fetchall()
        ]
    return Response({"event": event.slug, "timezone": event.timezone, "days": rows})


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsOrganizer])
def report_section_occupancy(request, event_slug):
    event = get_object_or_404(Event, slug=event_slug, organizer=request.user)
    sql = """
        WITH section_totals AS (
            SELECT section_id, COUNT(*) AS total_seats
            FROM ticketing_seat
            WHERE event_id = %s
            GROUP BY section_id
        ),
        section_sales AS (
            SELECT
                s.section_id,
                COUNT(*) FILTER (WHERE bs.status = 'PAID') AS sold_seats,
                COALESCE(SUM(bs.refunded), 0) AS refunded
            FROM ticketing_bookingseat bs
            JOIN ticketing_seat s ON s.id = bs.seat_id
            WHERE bs.event_id = %s
              AND bs.status IN ('PAID', 'CANCELLED')
            GROUP BY s.section_id
        )
        SELECT
            sec.code,
            sec.name,
            COALESCE(st.total_seats, 0),
            COALESCE(ss.sold_seats, 0),
            COALESCE(ss.refunded, 0)
        FROM ticketing_section sec
        LEFT JOIN section_totals st ON st.section_id = sec.id
        LEFT JOIN section_sales ss ON ss.section_id = sec.id
        WHERE sec.event_id = %s
        ORDER BY sec.display_order ASC, sec.id ASC;
    """
    with connection.cursor() as cur:
        cur.execute(sql, [event.id, event.id, event.id])
        sections = []
        total_refunds = 0
        for code, name, total_seats, sold_seats, refunded in cur.fetchall():
            occupancy = round((sold_seats / total_seats) * 100, 2) if total_seats else 0.0
            total_refunds += int(refunded)
            sections.append(
                {
                    "code": code,
                    "name": name,
                    "total_seats": int(total_seats),
                    "sold_seats": int(sold_seats),
                    "occupancy_pct": occupancy,
                    "refunded": int(refunded),
                }
            )
    return Response(
        {"event": event.slug, "sections": sections, "total_refunded": total_refunds}
    )


def encode_cursor(paid_at_iso, booking_id):
    raw = json.dumps({"p": paid_at_iso, "i": booking_id}).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def decode_cursor(cursor):
    data = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8"))
    return datetime.fromisoformat(data["p"]), data["i"]


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsOrganizer])
def report_bookings_list(request, event_slug):
    event = get_object_or_404(Event, slug=event_slug, organizer=request.user)
    limit = min(max(int(request.query_params.get("limit", 25)), 1), 100)
    status_filter = request.query_params.get("status")
    email_query = (request.query_params.get("email") or "").strip().lower()
    cursor = request.query_params.get("cursor")

    qs = Booking.objects.filter(event=event).select_related("user")
    if status_filter:
        qs = qs.filter(status=status_filter.upper())
    else:
        qs = qs.filter(paid_at__isnull=False)

    if email_query:
        qs = qs.filter(user__email__istartswith=email_query)

    if cursor:
        cursor_paid_at, cursor_id = decode_cursor(cursor)
        qs = qs.extra(
            where=["(ticketing_booking.paid_at, ticketing_booking.id) < (%s, %s::uuid)"],
            params=[cursor_paid_at, cursor_id],
        )

    rows = list(qs.order_by("-paid_at", "-id")[: limit + 1])
    has_next = len(rows) > limit
    page_rows = rows[:limit]

    booking_ids = [b.id for b in page_rows]
    seats_by_booking = {bid: [] for bid in booking_ids}
    if booking_ids:
        for bid, label in (
            BookingSeat.objects.filter(booking_id__in=booking_ids)
            .select_related("seat")
            .values_list("booking_id", "seat__label")
        ):
            seats_by_booking[bid].append(label)

    next_cursor = None
    if has_next and page_rows and page_rows[-1].paid_at:
        last = page_rows[-1]
        next_cursor = encode_cursor(last.paid_at.isoformat(), str(last.id))

    return Response(
        {
            "results": [
                {
                    "id": str(b.id),
                    "payment_ref": b.payment_ref,
                    "customer_email": b.user.email,
                    "status": b.status,
                    "paid_at": b.paid_at.isoformat() if b.paid_at else None,
                    "payable": b.payable,
                    "refunded": b.refunded,
                    "mismatch_note": b.mismatch_note,
                    "seats": seats_by_booking.get(b.id, []),
                }
                for b in page_rows
            ],
            "next_cursor": next_cursor,
        }
    )
