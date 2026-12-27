from collections import defaultdict
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from django.core.management.base import BaseCommand

from ticketing.management.commands.seed_initial_data import APPENDIX_B_BOOKINGS
from ticketing.models import Event, Seat, Section
from ticketing.pricing import calculate_seat_refund, price_booking
from ticketing.services.holds import load_event_promotions
from ticketing.services.payments import compute_webhook_signature

DHAKA = ZoneInfo("Asia/Dhaka")


class Command(BaseCommand):
    def handle(self, *args, **options):
        event = Event.objects.get(slug="dhaka-winter-concert")
        promos = load_event_promotions(event)
        fee_cfg = {
            "service_fee_bps": event.service_fee_bps,
            "service_fee_min": event.service_fee_min,
            "service_fee_max": event.service_fee_max,
            "vat_bps": event.vat_bps,
        }

        results = {}
        dhaka_daily = defaultdict(int)
        wrong_utc = []
        total_payable = 0

        for code, iso_ts, labels, coupon in APPENDIX_B_BOOKINGS:
            ts = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
            seats = list(Seat.objects.select_related("section", "row").filter(event=event, label__in=labels))
            inputs = [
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
            res = price_booking(inputs, promos, coupon, ts, fee_cfg)
            results[code] = (ts, res)
            total_payable += res["payable"]
            dhaka_day = ts.astimezone(DHAKA).date().isoformat()
            utc_day = ts.astimezone(timezone.utc).date().isoformat()
            dhaka_daily[dhaka_day] += res["payable"]
            if dhaka_day != utc_day:
                wrong_utc.append((code, utc_day, dhaka_day))

        self.stdout.write("Q1:")
        for code, (_, r) in results.items():
            self.stdout.write(f"  {code}: {r['payable']} BDT")
        self.stdout.write(f"  TOTAL: {total_payable} BDT")

        self.stdout.write("Q2:")
        for day in sorted(dhaka_daily):
            self.stdout.write(f"  {day}: {dhaka_daily[day]} BDT")
        self.stdout.write(f"  Wrong in UTC: {wrong_utc}")

        b5_ts, b5 = results["B5"]
        self.stdout.write("Q3:")
        self.stdout.write(f"  Dhaka time: {b5_ts.astimezone(DHAKA).isoformat()}")
        self.stdout.write(f"  {b5}")

        cancel_ts = datetime.fromisoformat("2027-01-12T13:00:01+00:00")
        _, b2 = results["B2"]
        refund_total = 0
        tier = ""
        self.stdout.write("Q4:")
        for sb in b2["seat_breakdowns"]:
            if sb["label"] in {"C-3", "C-4"}:
                ref_p, tier = calculate_seat_refund(sb["net_price"], event.starts_at, cancel_ts)
                refund_total += ref_p
                self.stdout.write(f"  {sb['label']}: {ref_p / 100:.2f} BDT ({tier})")
        self.stdout.write(f"  Total refund: {refund_total / 100:.2f} BDT ({tier})")

        sold_labels = {lbl for _, _, labels, _ in APPENDIX_B_BOOKINGS for lbl in labels} - {"C-3", "C-4"}
        self.stdout.write("Q5:")
        for sec in Section.objects.filter(event=event).order_by("display_order"):
            total_s = Seat.objects.filter(section=sec).count()
            sold_s = Seat.objects.filter(section=sec, label__in=sold_labels).count()
            self.stdout.write(f"  {sec.code}: {sold_s}/{total_s} = {(sold_s / total_s) * 100:.2f}%")

        ex2_body = '{"event_id":"evt_1002","type":"payment.failed","payment_ref":"PAY-1002","amount":4060}'
        sig = compute_webhook_signature("1798700300", ex2_body, "whsec_fullstack_test")
        self.stdout.write(f"Q7: {sig}")
