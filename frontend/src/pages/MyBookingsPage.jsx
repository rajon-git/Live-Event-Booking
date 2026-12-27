import { useEffect, useState } from "react";
import { apiFetch, formatBdt } from "../api";

export function MyBookingsPage({ onOpenCheckout }) {
  const [bookings, setBookings] = useState([]);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState("");
  const [selectedCancel, setSelectedCancel] = useState({});

  const load = async () => {
    setLoading(true);
    try {
      const res = await apiFetch("/api/bookings");
      setBookings(res.bookings);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const toggleSeat = (bookingId, label) => {
    setSelectedCancel((prev) => {
      const cur = prev[bookingId] || [];
      return {
        ...prev,
        [bookingId]: cur.includes(label) ? cur.filter((x) => x !== label) : [...cur, label],
      };
    });
  };

  const submitCancel = async (bookingId) => {
    const seats = selectedCancel[bookingId] || [];
    if (seats.length === 0) return;
    const res = await apiFetch(`/api/bookings/${bookingId}/cancel`, {
      method: "POST",
      body: JSON.stringify({ seats }),
    });
    setNotice(`Cancelled ${seats.join(", ")} (${res.tier} tier) — Refund: ${formatBdt(res.refund)}`);
    setSelectedCancel((prev) => ({ ...prev, [bookingId]: [] }));
    await load();
  };

  if (loading) return <p role="status">Loading your bookings…</p>;

  return (
    <section aria-labelledby="bookings-heading">
      <h1 id="bookings-heading">My Bookings</h1>
      {notice && <div className="banner banner-ok" role="status">{notice}</div>}
      {bookings.length === 0 && <p>You have no bookings yet.</p>}

      {bookings.map((b) => {
        const activePaid = b.seats.filter((s) => s.status === "PAID");
        const chosen = selectedCancel[b.id] || [];
        return (
          <article key={b.id} className="card">
            <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
              <strong>{b.event_name} ({b.status})</strong>
              <span>Payable: BDT {b.payable.toLocaleString()}</span>
            </div>
            <p style={{ color: "#475569", margin: "6px 0" }}>
              Ref: {b.payment_ref} · Refunded: {formatBdt(b.refunded)}
            </p>
            {b.status === "HELD" && (
              <button className="btn btn-primary" onClick={() => onOpenCheckout(b.id)}>
                Resume Checkout
              </button>
            )}
            {b.tickets.length > 0 && (
              <p><strong>Tickets:</strong> {b.tickets.map((t) => `${t.seat_label} (${t.ticket_code})`).join(", ")}</p>
            )}
            {activePaid.length > 0 && (
              <div style={{ marginTop: 8 }}>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 8 }}>
                  {activePaid.map((s) => (
                    <label key={s.label} style={{ display: "flex", gap: 4, alignItems: "center" }}>
                      <input
                        type="checkbox"
                        checked={chosen.includes(s.label)}
                        onChange={() => toggleSeat(b.id, s.label)}
                      />
                      {s.label} ({formatBdt(s.net_price)})
                    </label>
                  ))}
                </div>
                <button className="btn" disabled={chosen.length === 0} onClick={() => submitCancel(b.id)}>
                  Cancel Selected Seat(s)
                </button>
              </div>
            )}
          </article>
        );
      })}
    </section>
  );
}
