import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch, getAccessToken, WS_BASE } from "../api";

export function useLiveSeatMap(eventSlug, onRemoteSeatTaken) {
  const [data, setData] = useState(null);
  const [connState, setConnState] = useState("loading");
  const [errorMsg, setErrorMsg] = useState("");
  const lastSeqRef = useRef(0);
  const onTakenRef = useRef(onRemoteSeatTaken);
  onTakenRef.current = onRemoteSeatTaken;

  const applyEvents = useCallback((events) => {
    if (!events || events.length === 0) return;
    const takenNow = [];
    setData((prev) => {
      if (!prev) return prev;
      const updates = new Map();
      for (const ev of events) {
        if (ev.seq > lastSeqRef.current) {
          lastSeqRef.current = ev.seq;
        }
        updates.set(ev.seat_id, ev);
        if (ev.status !== "FREE") {
          takenNow.push(ev.label);
        }
      }
      return {
        ...prev,
        latest_seq: lastSeqRef.current,
        seats: prev.seats.map((s) => {
          const u = updates.get(s.id);
          return u ? { ...s, status: u.status } : s;
        }),
      };
    });
    if (takenNow.length > 0 && onTakenRef.current) {
      onTakenRef.current(takenNow);
    }
  }, []);

  const fetchFull = useCallback(async () => {
    try {
      const res = await apiFetch(`/api/events/${eventSlug}/seat-map`);
      lastSeqRef.current = res.latest_seq;
      setData(res);
      setErrorMsg("");
      return true;
    } catch (err) {
      setErrorMsg(err.message || "Failed to load seat map");
      setConnState("error");
      return false;
    }
  }, [eventSlug]);

  const syncMissed = useCallback(async () => {
    try {
      const res = await apiFetch(`/api/events/${eventSlug}/seat-map?since_seq=${lastSeqRef.current}`);
      if (res.events.length >= 500) {
        await fetchFull();
      } else {
        applyEvents(res.events);
        lastSeqRef.current = Math.max(lastSeqRef.current, res.latest_seq);
      }
    } catch {
      await fetchFull();
    }
  }, [applyEvents, eventSlug, fetchFull]);

  useEffect(() => {
    let active = true;
    let ws = null;
    let retryTimer = null;
    let attempt = 0;

    const connect = () => {
      if (!active) return;
      const token = getAccessToken();
      const qs = token ? `?token=${encodeURIComponent(token)}` : "";
      ws = new WebSocket(`${WS_BASE}/ws/events/${eventSlug}/seats/${qs}`);

      ws.onopen = async () => {
        if (!active) return;
        const wasReconnect = attempt > 0;
        attempt = 0;
        if (wasReconnect) {
          await syncMissed();
        }
        setConnState("connected");
      };

      ws.onmessage = async (msg) => {
        if (!active) return;
        const parsed = JSON.parse(msg.data);
        if (parsed.type === "seat_update" && parsed.events && parsed.events.length > 0) {
          const minIncoming = Math.min(...parsed.events.map((e) => e.seq));
          if (minIncoming > lastSeqRef.current + 1) {
            await syncMissed();
          } else {
            applyEvents(parsed.events);
          }
        }
      };

      ws.onclose = () => {
        if (!active) return;
        setConnState("reconnecting");
        attempt += 1;
        retryTimer = window.setTimeout(connect, Math.min(1000 * attempt, 5000));
      };
    };

    (async () => {
      const ok = await fetchFull();
      if (ok && active) connect();
    })();

    return () => {
      active = false;
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      if (ws) ws.close();
    };
  }, [applyEvents, eventSlug, fetchFull, syncMissed]);

  return { data, connState, errorMsg, reload: fetchFull };
}
