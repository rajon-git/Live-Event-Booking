import { useEffect, useState } from "react";
import { apiFetch, formatBdt } from "../api";

export function CheckoutPage({ bookingId, onBackToMap, onGoToBookings }) {
  const [booking, setBooking] = useState(null);
  const [clockOffsetMs, setClockOffsetMs] = useState(0);
  const [remainingSec, setRemainingSec] = useState(null);
  const [loading, setLoading] = useState(true);
  const [gatewayMsg, setGatewayMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const loadBooking = async () => {
    try {
      const res = await apiFetch(`/api/bookings/${bookingId}`);
      setBooking(res.booking);
      setClockOffsetMs(Date.parse(res.server_time) - Date.now());
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadBooking();
  }, [bookingId]);

  useEffect(() => {
    if (!booking || booking.status !== "HELD") return;
    const expiresMs = Date.parse(booking.expires_at);

    const tick = () => {
      const serverNowMs = Date.now() + clockOffsetMs;
      setRemainingSec(Math.max(0, Math.floor((expiresMs - serverNowMs) / 1000)));
    };
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, [booking, clockOffsetMs]);

  useEffect(() => {
    if (!gatewayMsg || !booking || booking.status === "PAID") return;
    const id = window.setInterval(loadBooking, 1500);
    return () => window.clearInterval(id);
  }, [gatewayMsg, booking?.status]);

  const triggerGateway = async (action, skipWait = false) => {
    setBusy(true);
    try {
      await apiFetch(`/api/gateway/${bookingId}/pay`, {
        method: "POST",
        body: JSON.stringify({ action, skip_wait: skipWait }),
      });
      setGatewayMsg(`Gateway webhook '${action}' queued. Waiting for confirmation…`);
      window.setTimeout(loadBooking, 1200);
    } finally {
      setBusy(false);
    }
  };

  if (loading) return <p role="status">Loading checkout…</p>;
  if (!booking) return <div className="banner banner-error">Booking not found.</div>;

  const isExpired = booking.status === "EXPIRED" || (booking.status === "HELD" && remainingSec === 0);
  const mins = remainingSec !== null ? Math.floor(remainingSec / 60) : 0;
  const secs = remainingSec !== null ? remainingSec % 60 : 0;

  return (
    <section aria-labelledby="checkout-heading">
      <h1 id="checkout-heading">Checkout — {booking.event_name}</h1>

      {booking.status === "PAID" && (
        <div className="banner banner-ok" role="status">
          <strong>Payment confirmed via webhook!</strong> Your tickets are issued.
          <div style={{ marginTop: 8 }}>
            <button className="btn btn-primary" onClick={onGoToBookings}>View My Bookings</button>
          </div>
        </div>
      )}

      {booking.status === "REFUND_REQUIRED" && (
        <div className="banner banner-warn" role="alert">
          <strong>Late payment received after seats were sold to someone else.</strong> Your payment
          has been logged and marked for a full refund.
        </div>
      )}

      {isExpired && booking.status !== "PAID" && (
        <div className="banner banner-error" role="alert">
          <strong>Your 8-minute hold expired.</strong> The seats were released back to the map.
          <div style={{ marginTop: 8 }}>
            <button className="btn btn-primary" onClick={onBackToMap}>Return to Seat Map</button>
          </div>
        </div>
      )}

      {booking.status === "HELD" && !isExpired && remainingSec !== null && (
        <div className="banner banner-warn" role="timer" aria-live="polite">
          Time remaining (server clock):{" "}
          <strong>{mins}:{String(secs).padStart(2, "0")}</strong>
        </div>
      )}

      <div className="card">
        <h2 style={{ marginTop: 0 }}>Price Breakdown</h2>
        <p><strong>Seats:</strong> {booking.seats.map((s) => s.label).join(", ")}</p>
        <p><strong>Payment Ref:</strong> {booking.payment_ref} · <strong>Status:</strong> {booking.status}</p>
        <dl style={{ display: "grid", gridTemplateColumns: "1fr auto", gap: "6px 12px" }}>
          <dt>Gross</dt><dd>{formatBdt(booking.gross)}</dd>
          <dt>Early bird</dt><dd>- {formatBdt(booking.early_bird)}</dd>
          <dt>Subtotal</dt><dd>{formatBdt(booking.subtotal)}</dd>
          <dt>Discount ({booking.applied_discount_code || "None"})</dt>
          <dd>- {formatBdt(booking.discount)}</dd>
          <dt>Service fee</dt><dd>{formatBdt(booking.service_fee)}</dd>
          <dt>VAT</dt><dd>{formatBdt(booking.vat)}</dd>
          <dt style={{ fontWeight: 700 }}>Payable</dt>
          <dd style={{ fontWeight: 700 }}>BDT {booking.payable.toLocaleString()}</dd>
        </dl>
      </div>

      {booking.status === "HELD" && (
        <div className="card">
          <h2 style={{ marginTop: 0 }}>Fake Payment Gateway</h2>
          <p style={{ color: "#475569" }}>
            Bookings only become PAID after the server verifies the gateway HMAC-SHA256 webhook.
          </p>
          {gatewayMsg && <p role="status">{gatewayMsg}</p>}
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
            <button className="btn btn-primary" disabled={busy} onClick={() => triggerGateway("succeed")}>
              Succeed
            </button>
            <button className="btn" disabled={busy} onClick={() => triggerGateway("fail")}>
              Fail
            </button>
            <button className="btn" disabled={busy} onClick={() => triggerGateway("succeed_twice")}>
              Succeed (Send Twice)
            </button>
            <button className="btn" disabled={busy} onClick={() => triggerGateway("succeed_delayed", false)}>
              Succeed After 9 Minutes
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
