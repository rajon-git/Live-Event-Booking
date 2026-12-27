import { useEffect, useState } from "react";
import { apiFetch, clearTokens, getAccessToken, setTokens } from "./api";
import { CheckoutPage } from "./pages/CheckoutPage";
import { MyBookingsPage } from "./pages/MyBookingsPage";
import { OrganizerDashboardPage } from "./pages/OrganizerDashboardPage";
import { SeatMapPage } from "./pages/SeatMapPage";

function parseHash() {
  const hash = window.location.hash.replace(/^#/, "");
  if (hash.startsWith("/checkout/")) {
    return { page: "checkout", bookingId: hash.slice("/checkout/".length) };
  }
  if (hash === "/bookings") return { page: "bookings" };
  if (hash === "/organizer") return { page: "organizer" };
  return { page: "map" };
}

export function App() {
  const [user, setUser] = useState(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [route, setRoute] = useState(parseHash);
  const [email, setEmail] = useState("customer@example.com");
  const [password, setPassword] = useState("customer123!");
  const [loginError, setLoginError] = useState("");

  const navigate = (next) => {
    if (next.page === "map") window.location.hash = "/map";
    else if (next.page === "checkout") window.location.hash = `/checkout/${next.bookingId}`;
    else if (next.page === "bookings") window.location.hash = "/bookings";
    else window.location.hash = "/organizer";
    setRoute(next);
  };

  useEffect(() => {
    const onHash = () => setRoute(parseHash());
    window.addEventListener("hashchange", onHash);
    (async () => {
      if (!getAccessToken()) {
        setAuthChecked(true);
        return;
      }
      try {
        const me = await apiFetch("/api/auth/me");
        setUser(me);
      } catch {
        clearTokens();
        setUser(null);
      } finally {
        setAuthChecked(true);
      }
    })();
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const handleLogin = async (e) => {
    e.preventDefault();
    setLoginError("");
    try {
      const me = await apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      setTokens({ access: me.access, refresh: me.refresh });
      setUser(me);
    } catch {
      setLoginError("Invalid email or password.");
    }
  };

  const handleLogout = async () => {
    try {
      await apiFetch("/api/auth/logout", { method: "POST" });
    } catch {
      // Ignore logout network/token errors
    } finally {
      clearTokens();
      setUser(null);
    }
  };

  if (!authChecked) return <main className="container"><p>Loading…</p></main>;

  if (!user) {
    return (
      <main className="container" style={{ maxWidth: 420 }}>
        <h1>Sign In — Live Event Ticketing</h1>
        {loginError && <div className="banner banner-error" role="alert">{loginError}</div>}
        <form onSubmit={handleLogin} className="card">
          <div style={{ marginBottom: 10 }}>
            <label htmlFor="email">Email</label>
            <input
              id="email"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              style={{ width: "100%", padding: 8, marginTop: 4 }}
            />
          </div>
          <div style={{ marginBottom: 12 }}>
            <label htmlFor="password">Password</label>
            <input
              id="password"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              style={{ width: "100%", padding: 8, marginTop: 4 }}
            />
          </div>
          <button type="submit" className="btn btn-primary" style={{ width: "100%" }}>
            Sign In
          </button>
          <p style={{ fontSize: "0.85rem", color: "#475569", marginTop: 12 }}>
            Seeded accounts: <code>customer@example.com / customer123!</code> or{" "}
            <code>organizer@example.com / organizer123!</code>
          </p>
        </form>
      </main>
    );
  }

  return (
    <>
      <header className="topbar">
        <strong>Dhaka Winter Concert</strong>
        <nav className="nav-links" aria-label="Main navigation">
          <button className="btn" onClick={() => navigate({ page: "map" })}>Seat Map</button>
          <button className="btn" onClick={() => navigate({ page: "bookings" })}>My Bookings</button>
          {user.role === "ORGANIZER" && (
            <button className="btn" onClick={() => navigate({ page: "organizer" })}>Organizer</button>
          )}
          <button className="btn" onClick={handleLogout}>Sign Out ({user.email})</button>
        </nav>
      </header>
      <main className="container">
        {route.page === "map" && (
          <SeatMapPage
            eventSlug="dhaka-winter-concert"
            onHoldCreated={(booking) => navigate({ page: "checkout", bookingId: booking.id })}
          />
        )}
        {route.page === "checkout" && (
          <CheckoutPage
            bookingId={route.bookingId}
            onBackToMap={() => navigate({ page: "map" })}
            onGoToBookings={() => navigate({ page: "bookings" })}
          />
        )}
        {route.page === "bookings" && (
          <MyBookingsPage onOpenCheckout={(id) => navigate({ page: "checkout", bookingId: id })} />
        )}
        {route.page === "organizer" && (
          <OrganizerDashboardPage eventSlug="dhaka-winter-concert" />
        )}
      </main>
    </>
  );
}
