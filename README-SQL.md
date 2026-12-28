# Maison Maroon — SQL Database Version

## Run it (works today, one command)
    python3 server.py            # serves website + SQL API on http://0.0.0.0:8000
    # or:  PORT=8000 python3 server.py

Database: SQLite file at data/app.db (created automatically, seeded with the
16 products + admin account Admin@gmail.com / Admin123).
Schema: see database.sql. Tables: users, sessions, products, orders, inquiries, login_log.

## How the website uses it
- Register/Login (customer + admin tabs) -> /api/auth/*  (passwords PBKDF2-hashed in SQL)
- Products in shop + Admin CRUD -> /api/products (admin token required for writes)
- Checkout orders (login required) -> /api/orders (server recomputes totals)
- Custom jewelry requests -> /api/inquiries
- Admin Dashboard inbox/users/login-log -> /api/admin/* (admin only)
- If the site is opened from static hosting (Netlify) with no API, it automatically
  falls back to browser localStorage mode — same pages, device-local data.

## Deploy the SQL version to the public internet (free options)
Option A — Render (free web service): push this folder to a GitHub repo, then on render.com
  New -> Web Service -> connect repo -> Build: (none) -> Start: python3 server.py
  Port is provided by Render via $PORT (server.py reads it). Note: Render free plans have an
  ephemeral filesystem — use a persistent disk or swap DATABASE_PATH to a hosted SQL
  (Turso/Neon/Supabase Postgres) for production durability.
Option B — Any VPS / Railway / Fly.io: same start command `python3 server.py`, set
  PORT and optionally DATABASE_PATH to a persistent volume.
Option C — Keep the Netlify static link for the storefront (localStorage mode) and use
  this SQL server on Arena preview / your own host for shared accounts & catalog.

Security notes: DB file and server code are blocked from web access by the server.
Change the seeded admin password before a real public launch (rehash via /api/auth/* flow
or edit the seed), and always serve over HTTPS in production.
