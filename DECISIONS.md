
# Checkpoint C1 — Parallel Row E Lonely-Seat Race
Locking only the picked seats lets both requests pass at once and leaves E-3 alone. Instead, I lock the whole row first so the second request waits and gets blocked.

# Decision Point D1 — Preventing Double Sales
I lock the Row in ID order so requests check seats one by one without deadlocks, and add a database unique rule on active (HELD/PAID) seats. I skipped isolation because it fails too often under heavy traffic.

# Decision Point D2 — Only Two Side-by-Side Seats Remain
When only two seats are left in the whole event. I handle this with allow_last_pair_split on Event (only when total_free_in_event == 2 and len(selected) == 1), while keeping the lonely-seat rules everywhere else.

# Checkpoint C2 — Why `float` Money Is Risky & TC-11 Hand Calculation
Computers store float numbers in binary. Float numbers can't store decimals like 0.1 cleanly, so prices can round the wrong way and split totals.

# Checkpoint C3 — Crash After Payment Commit, Before Webhook Answer / Ticket Queue
The booking is already saved as PAID in PostgreSQL. Since no OK reply went back, the gateway retries and our handler queues the missing tickets and if retries stop, 'sweep_missing_tickets' creates them.

# Decision Point D3 — Payment Succeeds 1 Minute After Hold Expired
If a payment arrives late, I lock the row and check if the seats are still free. If they are, the buyer gets the tickets. if someone else took them, the late booking becomes REFUND_REQUIRED.

# Decision Point D4 — Booking States & Allowed Transitions
Bookings only move in allowed ways: HELD can change to PAID, EXPIRED, PAYMENT_FAILED, REFUND_REQUIRED, or AMOUNT_MISMATCH; EXPIRED/PAYMENT_FAILED can still move to PAID, REFUND_REQUIRED, or AMOUNT_MISMATCH; and PAID can only become CANCELLED. Every change locks the row and goes through transition_booking() to block bad moves like PAID -> PAYMENT_FAILED.

# Decision Point D5 — Seat Map Design (360px Phone & Keyboard)
Fitting 15 seats onto a small 360px phone screen makes them too tiny to tap. Instead, I put section tabs at the top, a fixed bar at the bottom, and rows you can swipe sideways with full-size 44×44px buttons. Each seat state shows clear icons (○, ✓, ⏱, ✕) instead of just colors, and I chose plain HTML buttons over an SVG map because they are much easier to tap on a phone and use with a keyboard.

# Decision Point D6 — Detecting & Catching Up Missed WebSocket Messages
Every seat update gets a number (seq) over WebSocket; if the browser misses one or reconnects, it fetches only the missing updates (or reloads the full map if over 500 are missed) without refreshing the page.

# Checkpoint C4 — Why Page 5,000 Is Slow Even With an Index
Using OFFSET 125000 is like flipping past 125,000 items one by one just to show the next 25, so deeper pages get much slower. With cursor pagination and an index on (paid_at, id), the database uses the last item as a bookmark to jump straight to page 5,000 and read only the next 26 rows.

# Decision Point D7 — 20,000 Users Opening the Seat Map in 1 Minute
PostgreSQL runs out of connections and gets bogged down by locks when 20,000 users load the seat map and open WebSockets at once—especially if every request also cleans up expired holds.
   Fixes in priority order:
   1. Cache reads & move cleanup
   2. Add PgBouncer to reuse database connections and run multiple WebSocket servers behind a load balancer.
   3. Put a virtual waiting room / queue in front
