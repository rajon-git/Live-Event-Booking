# How to Start the Project

```bash
docker compose up --build
```

- Frontend: http://localhost:5173
- Backend API: http://localhost:8000

# Tests & Verification Commands

```bash
# Run full test (TC-01 - TC-22)
docker compose exec api pytest -v

# Recompute Q1–Q7 answers 
docker compose exec api python manage.py compute_answers

# Generate 200,000 paid bookings for report performance testing
docker compose exec api python manage.py generate_bulk_bookings --count 200000
```



## 5. Actual Hours Spent


Project setup, Docker Compose, schema & seed data  4 h 
Seat holds, lonely-seat validation & concurrency locking  2 h 
Integer pricing engine, rounding & partial refunds  3 h 
Fake gateway, HMAC webhooks, state machine & Celery tickets  3 h 
WebSocket live sync, reconnect catch-up & React UI redesign |4 h 
Auth, rate limits, 200k data generator & fast reports  3 h 
Tests & Docs (`pytest`, `DECISIONS.md`, `README.md`) | 2 h 

# Total 21 h