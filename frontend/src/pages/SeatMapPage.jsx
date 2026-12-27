import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, apiFetch, formatBdt } from "../api";
import { useLiveSeatMap } from "../hooks/useLiveSeatMap";

const SYMBOLS = {
  FREE: "○",
  SELECTED: "✓",
  HELD: "⏱",
  PAID: "✕",
};

export function SeatMapPage({ eventSlug, onHoldCreated }) {
  const [selected, setSelected] = useState([]);
  const [activeSection, setActiveSection] = useState("ALL");
  const [coupon, setCoupon] = useState("");
  const [preview, setPreview] = useState(null);
  const [violations, setViolations] = useState([]);
  const [conflictNotice, setConflictNotice] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const handleRemoteTaken = useCallback((takenLabels) => {
    setSelected((prev) => {
      const takenSet = new Set(takenLabels);
      const removed = prev.filter((lbl) => takenSet.has(lbl));
      if (removed.length > 0) {
        setConflictNotice(
          `Seat(s) ${removed.join(", ")} were taken by another customer and removed. Your remaining seats are still selected.`
        );
        return prev.filter((lbl) => !takenSet.has(lbl));
      }
      return prev;
    });
  }, []);

  const { data, connState, errorMsg, reload } = useLiveSeatMap(eventSlug, handleRemoteTaken);

  useEffect(() => {
    if (selected.length === 0) {
      setPreview(null);
      return;
    }
    let cancelled = false;
    apiFetch(`/api/events/${eventSlug}/price-preview`, {
      method: "POST",
      body: JSON.stringify({ seats: selected, coupon }),
    })
      .then((res) => {
        if (!cancelled) setPreview(res);
      })
      .catch(() => {
        if (!cancelled) setPreview(null);
      });
    return () => {
      cancelled = true;
    };
  }, [selected, coupon, eventSlug]);

  const rowsToRender = useMemo(() => {
    if (!data) return [];
    const byRow = new Map();
    for (const s of data.seats) {
      const list = byRow.get(s.row_label) || [];
      list.push(s);
      byRow.set(s.row_label, list);
    }
    return data.rows
      .filter((r) => activeSection === "ALL" || r.section_code === activeSection)
      .map((r) => ({ row: r, seats: byRow.get(r.label) || [] }));
  }, [data, activeSection]);

  const toggleSeat = (label, status) => {
    if (status !== "FREE") return;
    setViolations([]);
    setSelected((prev) =>
      prev.includes(label) ? prev.filter((l) => l !== label) : [...prev, label]
    );
  };

  const handleHold = async () => {
    if (selected.length === 0 || submitting) return;
    setSubmitting(true);
    setViolations([]);
    setConflictNotice("");
    const idempotencyKey = crypto.randomUUID();

    try {
      const res = await apiFetch("/api/holds", {
        method: "POST",
        idempotencyKey,
        body: JSON.stringify({ event_slug: eventSlug, seats: selected, coupon }),
      });
      onHoldCreated(res.booking, res.server_time);
    } catch (err) {
      if (err instanceof ApiError) {
        const vList = err.body.violations || [];
        if (err.status === 409 && Array.isArray(err.body.taken_seats)) {
          const taken = err.body.taken_seats;
          setSelected((prev) => prev.filter((l) => !taken.includes(l)));
          setConflictNotice(
            `Seats already taken: ${taken.join(", ")}. We kept the rest of your selection.`
          );
        }
        setViolations(vList);
      } else {
        setConflictNotice("Could not create hold. Please try again.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  if (connState === "loading" && !data) {
    return <p role="status">Loading seat map…</p>;
  }
  if (connState === "error" && !data) {
    return (
      <div className="banner banner-error" role="alert">
        <p>{errorMsg}</p>
        <button className="btn" onClick={reload}>Retry</button>
      </div>
    );
  }
  if (!data || data.seats.length === 0) {
    return <p>No seats configured for this event.</p>;
  }

  return (
    <section aria-labelledby="seatmap-heading">
      <h1 id="seatmap-heading">{data.event.name}</h1>
      <p style={{ color: "#475569", marginTop: 0 }}>
        Max {data.event.max_seats_per_booking} seats per booking · Hold lasts{" "}
        {Math.floor(data.event.hold_duration_seconds / 60)} minutes.
      </p>

      {connState === "reconnecting" && (
        <div className="banner banner-warn" role="status" aria-live="polite">
          Connection lost — reconnecting and syncing latest seats automatically…
        </div>
      )}

      {conflictNotice && (
        <div className="banner banner-warn" role="alert" aria-live="assertive">
          {conflictNotice}
        </div>
      )}

      {violations.length > 0 && (
        <div className="banner banner-error" role="alert" aria-live="assertive">
          <strong>Please adjust your selection:</strong>
          <ul style={{ margin: "6px 0 0 18px", padding: 0 }}>
            {violations.map((v, i) => (
              <li key={`${v.rule_id}-${i}`}>
                [{v.rule_id}] {v.message}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="section-tabs" role="tablist" aria-label="Filter by section">
        <button
          role="tab"
          aria-selected={activeSection === "ALL"}
          className={`btn ${activeSection === "ALL" ? "btn-primary" : ""}`}
          onClick={() => setActiveSection("ALL")}
        >
          All sections
        </button>
        {data.sections.map((sec) => (
          <button
            key={sec.code}
            role="tab"
            aria-selected={activeSection === sec.code}
            className={`btn ${activeSection === sec.code ? "btn-primary" : ""}`}
            onClick={() => setActiveSection(sec.code)}
          >
            {sec.name} ({formatBdt(sec.price)})
          </button>
        ))}
      </div>

      <div className="legend" aria-label="Seat status legend">
        <span><strong>{SYMBOLS.FREE}</strong> Free</span>
        <span><strong>{SYMBOLS.SELECTED}</strong> Selected</span>
        <span><strong>{SYMBOLS.HELD}</strong> Held (dashed)</span>
        <span><strong>{SYMBOLS.PAID}</strong> Sold (strikethrough)</span>
      </div>

      <div className="card" style={{ textAlign: "center", fontWeight: 700, background: "#f8fafc" }}>
        STAGE
      </div>

      {rowsToRender.map(({ row, seats }) => (
        <div key={row.id} className="row-strip">
          <div className="row-label" aria-hidden="true">{row.label}</div>
          <div className="row-scroll" role="group" aria-label={`Row ${row.label} (${row.section_code})`}>
            {seats.map((seat) => {
              const isSelected = selected.includes(seat.label);
              const visualState = isSelected ? "SELECTED" : seat.status;
              return (
                <button
                  key={seat.id}
                  type="button"
                  disabled={seat.status !== "FREE"}
                  aria-pressed={isSelected}
                  aria-label={`Seat ${seat.label}, ${seat.section_code}, ${formatBdt(
                    seat.price
                  )}, status ${visualState.toLowerCase()}`}
                  className={`seat-btn seat-${visualState}`}
                  onClick={() => toggleSeat(seat.label, seat.status)}
                >
                  <span aria-hidden="true">{SYMBOLS[visualState]}</span>
                  <span>{seat.number}</span>
                </button>
              );
            })}
          </div>
        </div>
      ))}

      <div className="card" style={{ marginTop: 16 }}>
        <label htmlFor="coupon-input" style={{ display: "block", fontWeight: 600 }}>
          Promo code (optional)
        </label>
        <input
          id="coupon-input"
          value={coupon}
          onChange={(e) => setCoupon(e.target.value)}
          placeholder="e.g. STAGE15"
          style={{ padding: "8px 10px", marginTop: 6, width: "100%", maxWidth: 260 }}
        />

        {preview && (
          <dl style={{ display: "grid", gridTemplateColumns: "1fr auto", gap: "4px 12px", marginTop: 12 }}>
            <dt>Gross</dt><dd>{formatBdt(preview.gross)}</dd>
            <dt>Early bird</dt><dd>- {formatBdt(preview.early_bird)}</dd>
            <dt>Discount ({preview.applied_discount_code || "None"})</dt>
            <dd>- {formatBdt(preview.discount)}</dd>
            <dt>Service fee</dt><dd>{formatBdt(preview.service_fee)}</dd>
            <dt>VAT</dt><dd>{formatBdt(preview.vat)}</dd>
            <dt style={{ fontWeight: 700 }}>Payable (whole BDT)</dt>
            <dd style={{ fontWeight: 700 }}>BDT {preview.payable.toLocaleString()}</dd>
          </dl>
        )}
      </div>

      <div className="sticky-bar" role="region" aria-label="Selection summary">
        <div>
          <strong>{selected.length} seat(s):</strong> {selected.join(", ") || "None selected"}
          {preview ? ` · BDT ${preview.payable.toLocaleString()}` : ""}
        </div>
        <button
          type="button"
          className="btn btn-primary"
          disabled={selected.length === 0 || submitting}
          onClick={handleHold}
        >
          {submitting ? "Holding…" : "Hold & Checkout"}
        </button>
      </div>
    </section>
  );
}
