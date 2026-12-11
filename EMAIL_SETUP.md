# Vital Sense — Gmail SMTP Email Setup

Vital Sense uses **Gmail SMTP** with TLS (`smtp.gmail.com:587`) via Python's built-in `smtplib` and `email_service.py` to deliver patient and hospital notifications.

## 1. Environment Variables (`.env`)

Add or verify these variables in `.env` (already listed in `.gitignore` so credentials are never committed):

```env
MAIL_USERNAME=your_hospital_gmail@gmail.com
MAIL_PASSWORD=your_16_character_app_password
SMTP_SERVER=smtp.gmail.com
SMTP_PORT=587
```

- `MAIL_USERNAME`: The Gmail account that sends Vital Sense notifications **and** receives hospital administrative alerts (new patient registration, new booking, cancellation, rescheduling).
- `MAIL_PASSWORD`: A Google **16-character App Password** (NOT your regular Gmail login password).

## 2. How to Generate a Gmail App Password

1. Sign in to the Google Account you plan to use for `MAIL_USERNAME`.
2. Open **Google Account** -> **Security**.
3. Ensure **2-Step Verification** is turned **On** (required by Google before App Passwords can be created).
4. In the Security search bar, search for **App Passwords** (or open *App passwords* under 2-Step Verification).
5. Enter an app name such as `Vital Sense` and click **Create**.
6. Copy the generated 16-character password into `MAIL_PASSWORD=` in `.env`.

## 3. Automated Email Triggers

| Event | Patient Email (`user.email`) | Hospital Alert (`MAIL_USERNAME`) |
|---|---|---|
| Patient registration (`/api/auth/register`) | Welcome email | New patient alert |
| Appointment booked (`/api/appointments/book`) | Booking confirmation | New booking alert |
| Appointment approved (`/api/staff/appointments/<id>/status` -> `Confirmed`) | Approval confirmation | — |
| Appointment rejected (`/api/staff/appointments/<id>/status` -> `Rejected`) | Rejection notification | — |
| Appointment cancelled (`/api/appointments/<id>/cancel` or staff `Cancelled`) | Cancellation confirmation | Cancellation alert |
| Appointment rescheduled (`/api/appointments/<id>/reschedule`) | Reschedule confirmation | Reschedule alert |
| Doctor assigned (`/api/staff/appointments/<id>/assign-doctor`) | Doctor assignment update | — |
| Upcoming appointment reminder (`schedule` job in `app.py`) | Reminder email | — |

## 4. Testing Email Delivery

Run offline mock verification (no real emails sent):

```powershell
.\venv\Scripts\python.exe test_email.py --verify
```

Send a live test email (defaults to `MAIL_USERNAME`, or specify `--to`):

```powershell
.\venv\Scripts\python.exe test_email.py --to your_test_inbox@gmail.com
```

## 5. Scheduled Reminders Setup Note

`run.py` launches `run_scheduler()` on a background thread using the `schedule` library. Upcoming appointment reminders (`send_upcoming_appointment_reminders`) run hourly when `run.py` is running.
If you host Flask under a multi-worker WSGI server (such as Gunicorn or Waitress) without `run.py`'s background thread, trigger reminders on a schedule via Windows Task Scheduler / cron:

```powershell
.\venv\Scripts\python.exe -c "from app import send_upcoming_appointment_reminders; send_upcoming_appointment_reminders(async_mode=False)"
```

## 6. Troubleshooting Common SMTP Errors

- **535 Authentication Failed (`SMTPAuthenticationError`)**:
  - Verify `MAIL_USERNAME` is the exact Gmail address that generated the App Password.
  - Ensure `MAIL_PASSWORD` is a 16-character App Password (2-Step Verification must be enabled on the Google account).
- **Connection Timeout / `SMTPConnectError`**:
  - Confirm outbound TCP traffic on port **587** (`smtp.gmail.com`) is not blocked by a firewall, VPN, or corporate proxy.
- **No emails received**:
  - Check Spam/Promotions folders, verify the patient account has a valid email address, and confirm *Email Alerts Enabled* is turned on in Notification Channels.
