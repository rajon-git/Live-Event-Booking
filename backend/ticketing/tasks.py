import json
import time
import urllib.error
import urllib.request
from celery import shared_task
from django.conf import settings
from django.db.models import Count, F, Q

from ticketing.clock import server_now


@shared_task(bind=True, max_retries=5, default_retry_delay=5)
def issue_tickets_for_booking(self, booking_id):
    from ticketing.services.payments import issue_tickets_sync

    return issue_tickets_sync(booking_id)


@shared_task
def sweep_missing_tickets():
    from ticketing.models import Booking, BookingSeat
    from ticketing.services.payments import issue_tickets_sync

    missing = (
        Booking.objects.filter(status=Booking.Status.PAID)
        .annotate(
            paid_seat_cnt=Count("booking_seats", filter=Q(booking_seats__status=BookingSeat.Status.PAID)),
            ticket_cnt=Count("tickets"),
        )
        .filter(ticket_cnt__lt=F("paid_seat_cnt"))
        .values_list("id", flat=True)
    )
    total = 0
    for bid in missing:
        total += issue_tickets_sync(str(bid))
    return total


@shared_task
def deliver_fake_gateway_webhook(
    webhook_url,
    event_id,
    event_type,
    payment_ref,
    amount,
    delay_seconds=0,
    send_twice=False,
):
    from ticketing.services.payments import compute_webhook_signature

    if delay_seconds > 0:
        time.sleep(delay_seconds)

    body = {
        "event_id": event_id,
        "type": event_type,
        "payment_ref": payment_ref,
        "amount": amount,
    }
    raw_body = json.dumps(body, separators=(",", ":")).encode("utf-8")

    def send_once():
        delays = [0, 1, 2, 4, 8, 16]
        last_code = 0
        for attempt in range(6):
            if attempt > 0:
                time.sleep(delays[attempt])
            ts = str(int(server_now().timestamp()))
            sig = compute_webhook_signature(ts, raw_body, settings.WEBHOOK_SECRET)
            req = urllib.request.Request(
                webhook_url,
                data=raw_body,
                headers={
                    "Content-Type": "application/json",
                    "X-Timestamp": ts,
                    "X-Signature": sig,
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    last_code = resp.status
                    if 200 <= resp.status < 300:
                        return resp.status
            except urllib.error.HTTPError as exc:
                last_code = exc.code
            except Exception:
                last_code = 500
        return last_code

    first = send_once()
    second = send_once() if send_twice else None
    return {"first_status": first, "second_status": second}
