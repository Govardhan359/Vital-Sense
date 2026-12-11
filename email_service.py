"""Gmail SMTP email service for Vital Sense patient and hospital notifications."""

from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import os
import re
import smtplib
from threading import Lock, Thread
import time

from dotenv import find_dotenv, load_dotenv

import email_templates as tpl

_basedir = os.path.abspath(os.path.dirname(__file__))
_dotenv_path = find_dotenv()
if _dotenv_path:
    load_dotenv(_dotenv_path)
else:
    load_dotenv(os.path.join(_basedir, '.env'))

EMAIL_REGEX = re.compile(r'^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$')

_dedupe_lock = Lock()
_recent_events = {}
_DEDUPE_TTL_SECONDS = 5.0


def _load_smtp_settings():
    """Load Gmail SMTP credentials strictly from environment variables."""
    host = (os.getenv('MAIL_SERVER') or os.getenv('SMTP_SERVER') or 'smtp.gmail.com').strip()
    raw_port = (os.getenv('MAIL_PORT') or os.getenv('SMTP_PORT') or '587').strip()
    try:
        port = int(raw_port)
    except ValueError:
        port = 587

    username = (os.getenv('MAIL_USERNAME') or os.getenv('SMTP_USERNAME') or '').strip()
    # Gmail App Passwords are often copied with spaces; strip whitespace only in memory
    password = (os.getenv('MAIL_PASSWORD') or os.getenv('SMTP_PASSWORD') or '').replace(' ', '').strip()
    return {
        'host': host or 'smtp.gmail.com',
        'port': port,
        'username': username,
        'password': password,
    }


def is_gmail_configured():
    """Return True when MAIL_USERNAME and MAIL_PASSWORD are both present."""
    cfg = _load_smtp_settings()
    return bool(cfg['username'] and cfg['password'])


def get_hospital_notification_email():
    """Return the configured hospital admin mailbox (MAIL_USERNAME), or empty string."""
    cfg = _load_smtp_settings()
    email = cfg['username']
    return email if is_valid_email(email) else ''


def is_valid_email(email_address):
    """Validate single recipient email format and prevent header injection."""
    if not email_address or not isinstance(email_address, str):
        return False
    cleaned = email_address.strip()
    if not cleaned or '\r' in cleaned or '\n' in cleaned or len(cleaned) > 254:
        return False
    return bool(EMAIL_REGEX.match(cleaned))


def _sanitize_header(value):
    return str(value or '').replace('\r', ' ').replace('\n', ' ').strip()


def _should_dispatch_event(event_key):
    """Prevent duplicate dispatch of the exact same notification event within a short window."""
    if not event_key:
        return True
    now = time.monotonic()
    with _dedupe_lock:
        expired = [k for k, ts in _recent_events.items() if now - ts > 60.0]
        for k in expired:
            _recent_events.pop(k, None)
        last_ts = _recent_events.get(event_key)
        if last_ts is not None and (now - last_ts) < _DEDUPE_TTL_SECONDS:
            return False
        _recent_events[event_key] = now
        return True


def _is_patient_email_enabled(user):
    settings = getattr(user, 'notification_settings', None)
    return (settings is None) or bool(getattr(settings, 'email_enabled', True))


def _format_time_12h(hhmm):
    try:
        from datetime import datetime as _dt
        return _dt.strptime(str(hhmm).strip(), '%H:%M').strftime('%I:%M %p').lstrip('0')
    except Exception:
        return str(hhmm or '')


def _hospital_contact_dict(hospital):
    if not hospital:
        return None
    return {
        'name': getattr(hospital, 'name', '') or '',
        'address': getattr(hospital, 'address', '') or '',
        'phone': getattr(hospital, 'phone', '') or '',
    }


def _resolve_doctor_name(appointment, doctor=None):
    doc = doctor or getattr(appointment, 'doctor', None)
    return getattr(doc, 'name', None) if doc else None


def send_hospital_email(to_email, subject, html_message):
    """Send an HTML email synchronously via Gmail SMTP using TLS.

    Returns True if delivered, False on validation, configuration, or SMTP failure.
    Never logs passwords or raises unhandled exceptions.
    """
    if not is_valid_email(to_email):
        print('[WARN] Gmail SMTP skipped: invalid recipient email address.')
        return False

    cfg = _load_smtp_settings()
    if not cfg['username'] or not cfg['password']:
        print('[ERROR] Gmail SMTP credentials (MAIL_USERNAME / MAIL_PASSWORD) are missing in .env.')
        return False

    recipient = to_email.strip()
    safe_subject = _sanitize_header(subject) or 'Vital Sense Notification'

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = safe_subject
        msg['From'] = f"Vital Sense <{cfg['username']}>"
        msg['To'] = recipient
        msg.attach(MIMEText(html_message or '', 'html', 'utf-8'))

        with smtplib.SMTP(cfg['host'], cfg['port'], timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(cfg['username'], cfg['password'])
            server.send_message(msg)

        print(f"[OK] Gmail SMTP email sent to {recipient} ({safe_subject})")
        return True
    except smtplib.SMTPAuthenticationError:
        print(f"[ERROR] Gmail SMTP authentication failed while sending to {recipient}. Check MAIL_USERNAME and 16-char App Password in .env.")
        return False
    except smtplib.SMTPRecipientsRefused:
        print(f"[ERROR] Gmail SMTP recipient refused: {recipient}")
        return False
    except (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected, TimeoutError, OSError) as exc:
        print(f"[ERROR] Gmail SMTP connection error for {recipient}: {exc.__class__.__name__}")
        return False
    except smtplib.SMTPException as exc:
        print(f"[ERROR] Gmail SMTP protocol error for {recipient}: {exc.__class__.__name__}")
        return False
    except Exception as exc:
        print(f"[ERROR] Unexpected email failure for {recipient}: {exc.__class__.__name__}")
        return False


def send_hospital_email_async(to_email, subject, html_message):
    """Dispatch send_hospital_email on a daemon thread so request handlers never block."""
    if not is_valid_email(to_email):
        return False
    try:
        t = Thread(
            target=send_hospital_email,
            args=(to_email, subject, html_message),
            daemon=True,
        )
        t.start()
        return True
    except Exception as exc:
        print(f"[ERROR] Could not start async Gmail thread: {exc.__class__.__name__}")
        return False


# ============ WORKFLOW NOTIFICATION DISPATCHERS ============


def notify_patient_registered(user, async_mode=True):
    """Send patient welcome email and hospital admin new-patient notification."""
    if not user:
        return
    patient_name = (getattr(user, 'full_name', None) or getattr(user, 'username', None) or 'Patient').strip()
    username = (getattr(user, 'username', None) or '').strip()
    patient_email = (getattr(user, 'email', None) or '').strip()
    hospital_email = get_hospital_notification_email()
    dispatch = send_hospital_email_async if async_mode else send_hospital_email

    if is_valid_email(patient_email) and _should_dispatch_event(f"reg_patient:{user.id}:{patient_email.lower()}"):
        subj, body = tpl.render_welcome_email(patient_name, username)
        dispatch(patient_email, subj, body)

    if hospital_email and _should_dispatch_event(f"reg_hospital:{user.id}:{hospital_email.lower()}"):
        from datetime import datetime as _dt
        reg_at = _dt.utcnow().strftime('%Y-%m-%d %H:%M UTC')
        subj, body = tpl.render_hospital_new_patient_email(patient_name, username, patient_email or 'Not provided', reg_at)
        dispatch(hospital_email, subj, body)


def notify_appointment_booked(user, hospital, department, appointment, doctor=None, async_mode=True):
    """Send patient booking confirmation and hospital new-booking alert."""
    if not user or not appointment:
        return
    patient_name = (getattr(user, 'full_name', None) or getattr(user, 'username', None) or 'Patient').strip()
    patient_email = (getattr(user, 'email', None) or '').strip()
    hospital_email = get_hospital_notification_email()
    hospital_name = getattr(hospital, 'name', None) or 'Vital Sense Partner Hospital'
    date_str = appointment.date.strftime('%B %d, %Y')
    time_label = _format_time_12h(appointment.time_slot)
    doc_name = _resolve_doctor_name(appointment, doctor)
    h_contact = _hospital_contact_dict(hospital)
    dispatch = send_hospital_email_async if async_mode else send_hospital_email

    if is_valid_email(patient_email) and _is_patient_email_enabled(user):
        if _should_dispatch_event(f"book_patient:{appointment.id}:{patient_email.lower()}"):
            subj, body = tpl.render_booking_confirmation_email(
                patient_name=patient_name,
                appointment_id=appointment.id,
                hospital_name=hospital_name,
                department=department,
                date_str=date_str,
                time_label=time_label,
                status=appointment.status,
                doctor_name=doc_name,
                hospital_contact=h_contact,
            )
            dispatch(patient_email, subj, body)

    if hospital_email and _should_dispatch_event(f"book_hospital:{appointment.id}:{hospital_email.lower()}"):
        subj, body = tpl.render_hospital_new_booking_email(
            appointment_id=appointment.id,
            patient_name=patient_name,
            patient_email=patient_email or 'Not provided',
            hospital_name=hospital_name,
            department=department,
            date_str=date_str,
            time_label=time_label,
            status=appointment.status,
            doctor_name=doc_name,
            hospital_contact=h_contact,
        )
        dispatch(hospital_email, subj, body)


def notify_appointment_approved(user, hospital, department, appointment, doctor=None, async_mode=True):
    """Send patient confirmation email when appointment is approved by staff."""
    if not user or not appointment:
        return
    patient_email = (getattr(user, 'email', None) or '').strip()
    if not (is_valid_email(patient_email) and _is_patient_email_enabled(user)):
        return
    if not _should_dispatch_event(f"approve:{appointment.id}:{patient_email.lower()}"):
        return

    patient_name = (getattr(user, 'full_name', None) or getattr(user, 'username', None) or 'Patient').strip()
    hospital_name = getattr(hospital, 'name', None) or 'Vital Sense Partner Hospital'
    date_str = appointment.date.strftime('%B %d, %Y')
    time_label = _format_time_12h(appointment.time_slot)
    doc_name = _resolve_doctor_name(appointment, doctor)
    dispatch = send_hospital_email_async if async_mode else send_hospital_email

    subj, body = tpl.render_appointment_approved_email(
        patient_name=patient_name,
        appointment_id=appointment.id,
        hospital_name=hospital_name,
        department=department,
        date_str=date_str,
        time_label=time_label,
        doctor_name=doc_name,
        hospital_contact=_hospital_contact_dict(hospital),
    )
    dispatch(patient_email, subj, body)


def notify_appointment_rejected(user, hospital, department, appointment, reason=None, async_mode=True):
    """Send patient notification when appointment request is declined/rejected."""
    if not user or not appointment:
        return
    patient_email = (getattr(user, 'email', None) or '').strip()
    if not (is_valid_email(patient_email) and _is_patient_email_enabled(user)):
        return
    if not _should_dispatch_event(f"reject:{appointment.id}:{patient_email.lower()}"):
        return

    patient_name = (getattr(user, 'full_name', None) or getattr(user, 'username', None) or 'Patient').strip()
    hospital_name = getattr(hospital, 'name', None) or 'Vital Sense Partner Hospital'
    date_str = appointment.date.strftime('%B %d, %Y')
    time_label = _format_time_12h(appointment.time_slot)
    dispatch = send_hospital_email_async if async_mode else send_hospital_email

    subj, body = tpl.render_appointment_rejected_email(
        patient_name=patient_name,
        appointment_id=appointment.id,
        hospital_name=hospital_name,
        department=department,
        date_str=date_str,
        time_label=time_label,
        reason=reason,
        hospital_contact=_hospital_contact_dict(hospital),
    )
    dispatch(patient_email, subj, body)


def notify_appointment_cancelled(user, hospital, department, appointment, cancelled_by='Patient', async_mode=True):
    """Send patient cancellation confirmation and hospital cancellation alert."""
    if not user or not appointment:
        return
    patient_name = (getattr(user, 'full_name', None) or getattr(user, 'username', None) or 'Patient').strip()
    patient_email = (getattr(user, 'email', None) or '').strip()
    hospital_email = get_hospital_notification_email()
    hospital_name = getattr(hospital, 'name', None) or 'Vital Sense Partner Hospital'
    date_str = appointment.date.strftime('%B %d, %Y')
    time_label = _format_time_12h(appointment.time_slot)
    h_contact = _hospital_contact_dict(hospital)
    dispatch = send_hospital_email_async if async_mode else send_hospital_email

    if is_valid_email(patient_email) and _is_patient_email_enabled(user):
        if _should_dispatch_event(f"cancel_patient:{appointment.id}:{patient_email.lower()}"):
            subj, body = tpl.render_appointment_cancelled_email(
                patient_name=patient_name,
                appointment_id=appointment.id,
                hospital_name=hospital_name,
                department=department,
                date_str=date_str,
                time_label=time_label,
                cancelled_by=cancelled_by,
                hospital_contact=h_contact,
            )
            dispatch(patient_email, subj, body)

    if hospital_email and _should_dispatch_event(f"cancel_hospital:{appointment.id}:{hospital_email.lower()}"):
        subj, body = tpl.render_hospital_cancellation_email(
            appointment_id=appointment.id,
            patient_name=patient_name,
            patient_email=patient_email or 'Not provided',
            hospital_name=hospital_name,
            department=department,
            date_str=date_str,
            time_label=time_label,
            cancelled_by=cancelled_by,
            hospital_contact=h_contact,
        )
        dispatch(hospital_email, subj, body)


def notify_appointment_rescheduled(
    user,
    hospital,
    department,
    appointment,
    old_date_str=None,
    old_time_label=None,
    doctor=None,
    async_mode=True,
):
    """Send updated appointment details to patient and reschedule alert to hospital."""
    if not user or not appointment:
        return
    patient_name = (getattr(user, 'full_name', None) or getattr(user, 'username', None) or 'Patient').strip()
    patient_email = (getattr(user, 'email', None) or '').strip()
    hospital_email = get_hospital_notification_email()
    hospital_name = getattr(hospital, 'name', None) or 'Vital Sense Partner Hospital'
    new_date_str = appointment.date.strftime('%B %d, %Y')
    new_time_label = _format_time_12h(appointment.time_slot)
    doc_name = _resolve_doctor_name(appointment, doctor)
    h_contact = _hospital_contact_dict(hospital)
    dispatch = send_hospital_email_async if async_mode else send_hospital_email

    event_token = f"{appointment.id}:{appointment.date.isoformat()}:{appointment.time_slot}"
    if is_valid_email(patient_email) and _is_patient_email_enabled(user):
        if _should_dispatch_event(f"resched_patient:{event_token}:{patient_email.lower()}"):
            subj, body = tpl.render_appointment_rescheduled_email(
                patient_name=patient_name,
                appointment_id=appointment.id,
                hospital_name=hospital_name,
                department=department,
                new_date_str=new_date_str,
                new_time_label=new_time_label,
                old_date_str=old_date_str,
                old_time_label=old_time_label,
                doctor_name=doc_name,
                hospital_contact=h_contact,
            )
            dispatch(patient_email, subj, body)

    if hospital_email and _should_dispatch_event(f"resched_hospital:{event_token}:{hospital_email.lower()}"):
        subj, body = tpl.render_hospital_reschedule_email(
            appointment_id=appointment.id,
            patient_name=patient_name,
            patient_email=patient_email or 'Not provided',
            hospital_name=hospital_name,
            department=department,
            new_date_str=new_date_str,
            new_time_label=new_time_label,
            old_date_str=old_date_str,
            old_time_label=old_time_label,
            hospital_contact=h_contact,
        )
        dispatch(hospital_email, subj, body)


def notify_doctor_assigned(user, hospital, department, appointment, doctor, async_mode=True):
    """Send patient notification when a doctor is assigned to their appointment."""
    if not user or not appointment or not doctor:
        return
    patient_email = (getattr(user, 'email', None) or '').strip()
    if not (is_valid_email(patient_email) and _is_patient_email_enabled(user)):
        return
    if not _should_dispatch_event(f"doc_assign:{appointment.id}:{doctor.id}:{patient_email.lower()}"):
        return

    patient_name = (getattr(user, 'full_name', None) or getattr(user, 'username', None) or 'Patient').strip()
    hospital_name = getattr(hospital, 'name', None) or 'Vital Sense Partner Hospital'
    date_str = appointment.date.strftime('%B %d, %Y')
    time_label = _format_time_12h(appointment.time_slot)
    dispatch = send_hospital_email_async if async_mode else send_hospital_email

    subj, body = tpl.render_doctor_assigned_email(
        patient_name=patient_name,
        appointment_id=appointment.id,
        hospital_name=hospital_name,
        department=department,
        doctor_name=doctor.name,
        specialization=getattr(doctor, 'specialization', '') or department,
        date_str=date_str,
        time_label=time_label,
        hospital_contact=_hospital_contact_dict(hospital),
    )
    dispatch(patient_email, subj, body)


def notify_appointment_reminder(user, hospital, department, appointment, doctor=None, async_mode=True):
    """Send an appointment reminder email to the patient."""
    if not user or not appointment:
        return False
    patient_email = (getattr(user, 'email', None) or '').strip()
    if not (is_valid_email(patient_email) and _is_patient_email_enabled(user)):
        return False
    if not _should_dispatch_event(f"reminder:{appointment.id}:{appointment.date.isoformat()}"):
        return False

    patient_name = (getattr(user, 'full_name', None) or getattr(user, 'username', None) or 'Patient').strip()
    hospital_name = getattr(hospital, 'name', None) or 'Vital Sense Partner Hospital'
    date_str = appointment.date.strftime('%B %d, %Y')
    time_label = _format_time_12h(appointment.time_slot)
    doc_name = _resolve_doctor_name(appointment, doctor)
    dispatch = send_hospital_email_async if async_mode else send_hospital_email

    subj, body = tpl.render_appointment_reminder_email(
        patient_name=patient_name,
        appointment_id=appointment.id,
        hospital_name=hospital_name,
        department=department,
        date_str=date_str,
        time_label=time_label,
        doctor_name=doc_name,
        hospital_contact=_hospital_contact_dict(hospital),
    )
    return bool(dispatch(patient_email, subj, body))
