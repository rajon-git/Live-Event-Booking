from datetime import timedelta


def round_half_up(numerator, denominator):
    return (2 * numerator + denominator) // (2 * denominator)


def apply_bps(amount, bps):
    return round_half_up(amount * bps, 10000)


def price_booking(seats, promotions, coupon, at, fee_config=None):
    if not seats:
        raise ValueError("At least one seat is required")

    cfg = fee_config or {
        "service_fee_bps": 250,
        "service_fee_min": 4000,
        "service_fee_max": 15000,
        "vat_bps": 500,
    }

    ordered = sorted(seats, key=lambda s: (s["row_order"], s["seat_number"]))
    coupon_clean = (coupon or "").strip().upper()

    gross = sum(s["price"] for s in ordered)

    eb_rules = [
        p for p in promotions
        if p["promo_type"] == "EARLY_BIRD" and (p["valid_until"] is None or at < p["valid_until"])
    ]

    seat_rows = []
    early_bird_total = 0
    for seat in ordered:
        best_eb = 0
        for rule in eb_rules:
            eligible = rule["eligible_section_codes"]
            if not eligible or seat["section_code"] in eligible:
                val = apply_bps(seat["price"], rule["discount_bps"])
                if val > best_eb:
                    best_eb = val
        early_bird_total += best_eb
        seat_rows.append((seat, best_eb, seat["price"] - best_eb))

    subtotal = gross - early_bird_total

    candidates = []
    for rule in promotions:
        if rule["valid_until"] is not None and not (at < rule["valid_until"]):
            continue
        if rule["promo_type"] not in ("GROUP", "COUPON"):
            continue
        if rule["promo_type"] == "COUPON" and rule["code"].upper() != coupon_clean:
            continue
        if rule["min_seats"] is not None and len(ordered) < rule["min_seats"]:
            continue
        if rule["min_subtotal"] is not None and subtotal < rule["min_subtotal"]:
            continue
        amt = apply_bps(subtotal, rule["discount_bps"])
        if rule["max_discount"] is not None:
            amt = min(amt, rule["max_discount"])
        candidates.append((amt, rule["priority"], rule["code"]))

    discount = 0
    discount_code = ""
    if candidates:
        best = max(candidates, key=lambda item: (item[0], -item[1]))
        if best[0] > 0:
            discount = best[0]
            discount_code = best[2]

    after_discount = subtotal - discount

    raw_fee = apply_bps(after_discount, cfg["service_fee_bps"])
    service_fee = max(cfg["service_fee_min"], min(cfg["service_fee_max"], raw_fee))

    vat = apply_bps(after_discount + service_fee, cfg["vat_bps"])
    payable = round_half_up(after_discount + service_fee + vat, 100)

    shares = [0] * len(seat_rows)
    if discount > 0 and subtotal > 0:
        remainders = []
        for idx, (seat, eb, after_eb) in enumerate(seat_rows):
            num = after_eb * discount
            shares[idx] = num // subtotal
            remainders.append((-(num % subtotal), seat["row_order"], seat["seat_number"], idx))
        leftover = discount - sum(shares)
        remainders.sort()
        for i in range(leftover):
            shares[remainders[i][3]] += 1

    seat_breakdowns = []
    for (seat, eb, after_eb), share in zip(seat_rows, shares):
        seat_breakdowns.append(
            {
                "seat_id": seat["seat_id"],
                "label": seat["label"],
                "base_price": seat["price"],
                "early_bird": eb,
                "discount_share": share,
                "net_price": after_eb - share,
            }
        )

    return {
        "gross": gross,
        "early_bird": early_bird_total,
        "subtotal": subtotal,
        "discount": discount,
        "applied_discount_code": discount_code,
        "service_fee": service_fee,
        "vat": vat,
        "payable": payable,
        "seat_breakdowns": seat_breakdowns,
    }


def get_refund_tier(event_starts_at, cancelled_at):
    delta = event_starts_at - cancelled_at
    if delta >= timedelta(hours=72):
        return 9000, "90%"
    if delta >= timedelta(hours=24):
        return 5000, "50%"
    return 0, "0%"


def calculate_seat_refund(net_price, event_starts_at, cancelled_at):
    bps, label = get_refund_tier(event_starts_at, cancelled_at)
    return apply_bps(net_price, bps), label
