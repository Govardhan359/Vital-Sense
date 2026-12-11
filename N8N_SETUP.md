# Vital Sense — n8n Cloud Medication Reminder Setup Guide

This guide explains how to connect **n8n Cloud** (`Vital Sense - Medication Reminder Automation`) to your Vital Sense Flask backend so patients automatically receive Gmail SMTP medication reminders (default **15 minutes** prior to their scheduled dose in **Asia/Kolkata**).

---

## 1. Deployment & Reachability Requirement

> **Important:** n8n Cloud runs on n8n's hosted servers and **cannot** reach `http://127.0.0.1:5001` or `http://localhost:5001` directly.

Before activating the n8n Cloud workflow:
1. Deploy your Vital Sense Flask app to a publicly reachable **HTTPS** URL (for example Render, Railway, Fly.io, Cloud Run, or an HTTPS reverse-proxy/tunnel such as Cloudflare Tunnel / ngrok for testing).
2. In production, set `FLASK_ENV=production` (or `REQUIRE_HTTPS_N8N=true`) in your server environment so the n8n integration routes reject plain HTTP requests (`403`).

---

## 2. Required Flask `.env` Variables

Ensure the following variables exist in `.env` (already ignored by `.gitignore`; **never** commit `.env` or hardcode tokens):

```env
MAIL_USERNAME=jobmart2025@gmail.com
MAIL_PASSWORD=your_16_char_gmail_app_password
N8N_REMINDER_API_TOKEN=your_generated_secure_random_token
```

Keep `N8N_REMINDER_API_TOKEN` secret. Never expose it in HTML templates or frontend JavaScript.

---

## 3. Flask API Endpoints for n8n Cloud

All three endpoints require `Authorization: Bearer <N8N_REMINDER_API_TOKEN>` (validated with constant-time comparison):

| Purpose | Method & Path | Response / Behavior |
|---|---|---|
| Claim due reminders | `POST /api/integrations/n8n/medication-reminders/claim` | Atomically claims due occurrences (`status: pending` or retryable `failed`), checks active + email preference, returns `{"items": [...]}` (or `{"items": []}`). |
| Confirm email sent | `POST /api/integrations/n8n/medication-reminders/sent` | Accepts `{"occurrence_id", "claim_token"}`, marks occurrence `sent`, records `sent_at`, and schedules the next recurring occurrence. |
| Record delivery failure | `POST /api/integrations/n8n/medication-reminders/failed` | Accepts `{"occurrence_id", "claim_token", "error"}`, logs sanitized error, increments retry tracking with exponential backoff (or marks `missed` once expired). |

---

## 4. Import the Workflow in n8n Cloud

1. Sign in to **n8n Cloud** (`https://app.n8n.cloud`).
2. Click **Create Workflow** -> **... (menu)** -> **Import from File...**.
3. Select **[n8n_medication_reminder_workflow.json](n8n_medication_reminder_workflow.json)**.
4. Set the workflow timezone to **`Asia/Kolkata`**:
   - Click the workflow **Settings (gear icon)** -> **Timezone** -> **`Asia/Kolkata`**.

---

## 5. Configure Credentials & URLs After Import

Credentials are intentionally left blank in the exported workflow JSON.

### A. HTTP Bearer Auth Credential (for the 3 HTTP Request nodes)
1. In n8n Cloud, go to **Credentials -> Add Credential -> Header Auth**.
2. Set:
   - **Name**: `Authorization`
   - **Value**: `Bearer YOUR_N8N_REMINDER_API_TOKEN_FROM_ENV`
3. Save the credential (e.g., `Vital Sense n8n Bearer`).
4. Open each of the three HTTP Request nodes:
   - **Claim Due Reminders**
   - **Mark Reminder Sent**
   - **Mark Reminder Failed**
5. Replace `https://YOUR_PUBLIC_VITAL_SENSE_URL` with your actual HTTPS Vital Sense base URL, and select your `Vital Sense n8n Bearer` credential under **Credential for Header Auth**.

### B. Gmail SMTP Credential (for **Send Medication Reminder Email** node)
1. Go to **Credentials -> Add Credential -> SMTP**.
2. Enter:
   - **Host**: `smtp.gmail.com`
   - **Port**: `587`
   - **SSL/TLS**: **Disabled** (STARTTLS is used automatically on port 587; enable STARTTLS if prompted)
   - **User**: `jobmart2025@gmail.com`
   - **Password**: Your 16-character Google **App Password**
3. Select this SMTP credential inside the **Send Medication Reminder Email** node.
4. Keep **On Error** set to **Continue (Using Regular Output)** (`onError: continueRegularOutput`) so a single patient's email failure routes to **Mark Reminder Failed** without stopping other patients' reminders.

### C. Schedule Trigger Configuration
- Node: **Schedule Trigger (Every 1 Min)**
- Interval: **1 Minute**
- Workflow timezone: **`Asia/Kolkata`**

---

## 6. Activate & Verify

1. Create a medication reminder in the **Vital Sense Patient Dashboard** (`Medication Reminders` section) scheduled ~16–18 minutes ahead of current `Asia/Kolkata` time with default `15` minute lead time.
2. Wait until 15 minutes before the scheduled time (or click **Execute Workflow** manually in n8n Cloud during testing).
3. Verify the patient receives `"Vital Sense - Medication Reminder"` (generic content by default, or detailed if opted in) and confirm the **Delivery History & Status** table on the dashboard flips from `Pending` -> `Claimed` -> `Sent`.
4. Once verified, toggle the workflow switch at the top of n8n Cloud to **Active**.

---

## 7. Troubleshooting

- **`401 Invalid API token`**: Confirm the `Authorization` header value starts with `Bearer ` followed by the exact `N8N_REMINDER_API_TOKEN` from `.env`.
- **`403 HTTPS is required in production`**: Ensure n8n Cloud targets an `https://` URL (or proxy sets `X-Forwarded-Proto: https`).
- **Connection refused / timeout in Claim node**: n8n Cloud cannot reach `localhost` / `127.0.0.1`; deploy Vital Sense publicly or use an HTTPS tunnel.
- **`409 Occurrence already marked as sent` or `Claim token has expired`**: Normal idempotency guard against duplicate or stale callbacks; duplicate emails are automatically blocked.
- **Gmail SMTP 535 Authentication Error in n8n**: Verify 2-Step Verification is enabled on `jobmart2025@gmail.com` and use a 16-character App Password (not the normal Gmail password).
