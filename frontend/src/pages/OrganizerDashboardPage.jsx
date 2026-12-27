import { useEffect, useState } from "react";
import { apiFetch, formatBdt } from "../api";

export function OrganizerDashboardPage({ eventSlug }) {
  const [slug, setSlug] = useState(eventSlug);
  const [events, setEvents] = useState([]);
  const [daily, setDaily] = useState([]);
  const [sections, setSections] = useState([]);
  const [bookings, setBookings] = useState([]);
  const [nextCursor, setNextCursor] = useState(null);
  const [emailFilter, setEmailFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    apiFetch("/api/organizer/events")
      .then((res) => setEvents(res.events))
      .catch(() => setError("Organizer access required."));
  }, []);

  const loadReports = async (cursor) => {
    try {
      setError("");
      let q = `/api/organizer/events/${slug}/reports/bookings?limit=25`;
      if (emailFilter) q += `&email=${encodeURIComponent(emailFilter)}`;
      if (statusFilter) q += `&status=${encodeURIComponent(statusFilter)}`;
      if (cursor) q += `&cursor=${encodeURIComponent(cursor)}`;

      const [dRes, oRes, bRes] = await Promise.all([
        apiFetch(`/api/organizer/events/${slug}/reports/daily`),
        apiFetch(`/api/organizer/events/${slug}/reports/occupancy`),
        apiFetch(q),
      ]);
      setDaily(dRes.days);
      setSections(oRes.sections);
      setBookings(bRes.results);
      setNextCursor(bRes.next_cursor);
    } catch (e) {
      setError(e.message || "Failed to load reports");
    }
  };

  useEffect(() => {
    loadReports();
  }, [slug]);

  return (
    <section aria-labelledby="org-heading">
      <h1 id="org-heading">Organizer Dashboard</h1>
      {error && <div className="banner banner-error" role="alert">{error}</div>}

      <div className="card" style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
        <label htmlFor="event-select"><strong>Event:</strong></label>
        <select id="event-select" value={slug} onChange={(e) => setSlug(e.target.value)}>
          {events.map((ev) => (
            <option key={ev.slug} value={ev.slug}>{ev.name}</option>
          ))}
        </select>
      </div>

      <div className="card table-wrap">
        <h2 style={{ marginTop: 0 }}>Occupancy & Refunds per Section</h2>
        <table>
          <thead>
            <tr><th>Section</th><th>Sold / Total</th><th>Occupancy</th><th>Refunds Paid</th></tr>
          </thead>
          <tbody>
            {sections.map((s) => (
              <tr key={s.code}>
                <td>{s.name} ({s.code})</td>
                <td>{s.sold_seats} / {s.total_seats}</td>
                <td>{s.occupancy_pct.toFixed(2)}%</td>
                <td>{formatBdt(s.refunded)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card table-wrap">
        <h2 style={{ marginTop: 0 }}>Daily Revenue (Asia/Dhaka)</h2>
        <table>
          <thead>
            <tr><th>Business Day</th><th>Bookings</th><th>Revenue (BDT)</th></tr>
          </thead>
          <tbody>
            {daily.map((d) => (
              <tr key={d.date}>
                <td>{d.date}</td>
                <td>{d.bookings}</td>
                <td>{d.revenue.toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card table-wrap">
        <h2 style={{ marginTop: 0 }}>Bookings (Cursor Paginated)</h2>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 10 }}>
          <input
            aria-label="Search by email prefix"
            placeholder="Email prefix…"
            value={emailFilter}
            onChange={(e) => setEmailFilter(e.target.value)}
          />
          <select aria-label="Filter by status" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            <option value="">All paid</option>
            <option value="PAID">PAID</option>
            <option value="CANCELLED">CANCELLED</option>
            <option value="REFUND_REQUIRED">REFUND_REQUIRED</option>
            <option value="AMOUNT_MISMATCH">AMOUNT_MISMATCH</option>
          </select>
          <button className="btn btn-primary" onClick={() => loadReports()}>Filter</button>
        </div>
        <table>
          <thead>
            <tr><th>Ref</th><th>Email</th><th>Status</th><th>Payable</th><th>Seats / Notes</th></tr>
          </thead>
          <tbody>
            {bookings.map((b) => (
              <tr key={b.id}>
                <td>{b.payment_ref}</td>
                <td>{b.customer_email}</td>
                <td>{b.status}</td>
                <td>BDT {b.payable.toLocaleString()}</td>
                <td>{b.mismatch_note || b.seats.join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {nextCursor && (
          <div style={{ marginTop: 10 }}>
            <button className="btn" onClick={() => loadReports(nextCursor)}>Next Page →</button>
          </div>
        )}
      </div>
    </section>
  );
}
