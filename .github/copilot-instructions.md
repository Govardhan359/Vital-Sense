# Copilot / AI Agent Instructions — Vital Sense (Flask)

This file gives focused, actionable guidance so an AI coding agent can be productive immediately in this repo.

1) Big-picture architecture
- Python Flask backend (single app): main entry is `app.py` (models, API routes, notifications, PDF generation, scheduler).
- Config in `config.py` (reads `.env`); defaults to a local SQLite DB at the repo root (`vital_sense.db`).
- Dev runner: `run.py` initializes DB and starts the scheduler then runs Flask on port 5000.
- Frontend/static: `static/` contains a standalone Node mock server (`static/server.js`) that implements an in-memory version of the same APIs and runs on port 3000.
- Templates: `templates/` contains server-rendered UI; `static/` contains client JS/html assets.

2) Key files to read first (shortlist)
- `app.py` — primary logic: models, auth, vitals, meds, notifications, PDF export, scheduler functions.
- `config.py` — env-driven values (SMTP/Twilio, folder locations, DB URI, session lifetime).
- `run.py` — development entrypoint; calls `init_db()` and `run_scheduler()` before `app.run()`.
- `instance/scripts/view_db.py` — utility to inspect the SQL DB using the Flask app context.
- `static/server.js` — JS mock backend with identical-ish API routes (`/api/auth/*`, `/api/vitals`, `/api/medications`).

3) Developer workflows / commands
- Setup Python environment and install dependencies:
  - Windows PowerShell:
    ```powershell
    py -3 -m venv .venv
    .\.venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    ```
- Start the Flask dev server (recommended for backend work):
  - `python run.py` (runs DB init + background scheduler, listens on http://127.0.0.1:5000)
- Inspect the database quickly:
  - `python instance/scripts/view_db.py` — prints configured `SQLALCHEMY_DATABASE_URI`, lists tables and sample rows.
- The Node mock backend (optional, for frontend dev):
  - From `static/`: `npm install` then `node server.js` (serves on port 3000, in-memory stores)

4) Project-specific conventions & patterns
- Environment-first configuration: `config.py` reads `.env`. Sensitive values (SMTP/TWILIO) are expected in the environment.
- Default DB is SQLite — migrations are not present; `init_db()` in `app.py` creates tables on startup.
- Notifications are implemented synchronously + background threads: `send_email_async`, `send_sms_async` spawn threads; tests or local runs will attempt real SMTP/Twilio unless env vars are unset.
- Scheduler: medication reminders and periodic work run in a background thread started by `run.py` / `run_scheduler()`.
- API routes follow `/api/...` namespace (examples: `/api/auth/login`, `/api/vitals`, `/api/medications`). `static/server.js` mirrors these endpoints for client-side testing.

5) Integration points & external dependencies to be careful with
- SMTP: `EMAIL_CONFIG` from `config.py` (env vars `SMTP_*`) — avoid sending real emails during tests.
- Twilio: `TWILIO_CONFIG` (env vars `TWILIO_*`) — avoid triggering outbound SMS in CI unless mocked.
- ReportLab: PDF generation in `app.py` (heavy binary dependency); keep content generation code in that file.

6) Useful code examples to reference
- How to start the app: `run.py` calls `init_db()` then `run_scheduler()` then `app.run()`.
- Inspect DB with Flask context: `instance/scripts/view_db.py` demonstrates prepending the project root to `sys.path` and using `inspect(db.engine)`.
- Frontend mock endpoints: `static/server.js` shows auth/session handling and in-memory data shapes (look at `users`, `vitalsHistory`, `medications` variables).

7) What AI agents should avoid changing without confirmation
- Replacing or sending real SMTP/Twilio credentials; instead, stub or mock these during development.
- Changing CORS origins or session cookie policies without verifying frontend behavior — `app.py` explicitly whitelist localhost ports.
- Modifying DB schema without updating `init_db()` or ensuring migrations — data persistence is simple SQLite by default.

