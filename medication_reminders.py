# ============================================
# VITAL SENSE - MEDICATION REMINDERS & N8N CLOUD INTEGRATION
# File: medication_reminders.py
# ============================================

from datetime import date, datetime, time as dt_time, timedelta, timezone
from functools import wraps
import hmac
import os
import re
import secrets
import sys
import threading
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import Blueprint, jsonify, request, session
from sqlalchemy import and_

import email_templates as tpl

# Resolve main app module cleanly whether started via run.py or app.py
_main = sys.modules.get('__main__')
if _main is not None and hasattr(_main, 'db') and hasattr(_main, 'User'):
    _app_module = _main
else:
    import app as _app_module

db = _app_module.db
User = _app_module.User
login_required = _app_module.login_required

medication_reminders_bp = Blueprint('medication_reminders', __name__)

DEFAULT_TIMEZONE = 'Asia/Kolkata'
DEFAULT_LEAD_MINUTES = 15
CLAIM_TTL_MINUTES = 5
MISSED_GRACE_MINUTES = 15
MAX_RETRY_ATTEMPTS = 3

WEEKDAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
EMAIL_REGEX = re.compile(r'^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$')

_FALLBACK_OFFSETS = {
    'asia/kolkata': timedelta(hours=5, minutes=30),
    'asia/calcutta': timedelta(hours=5, minutes=30),
    'ist': timedelta(hours=5, minutes=30),
    'utc': timedelta(0),
    'etc/utc': timedelta(0),
    'gmt': timedelta(0),
    'america/new_york': timedelta(hours=-5),
    'america/los_angeles': timedelta(hours=-8),
    'europe/london': timedelta(0),
}

_claim_lock = threading.Lock()


def _utc_now():
    """Return current naive UTC datetime (patchable in tests)."""
    return datetime.utcnow().replace(microsecond=0)


def resolve_timezone(tz_name):
    """Resolve an IANA timezone cleanly on Windows/Linux without requiring external tzdata."""
    cleaned = (tz_name or DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE
    try:
        return ZoneInfo(cleaned), cleaned
    except (ZoneInfoNotFoundError, Exception):
        lowered = cleaned.lower()
        if lowered in _FALLBACK_OFFSETS:
            return timezone(_FALLBACK_OFFSETS[lowered], name=cleaned), cleaned
        return None, cleaned


def _format_time_12h(hhmm):
    try:
        return datetime.strptime(str(hhmm).strip(), '%H:%M').strftime('%I:%M %p').lstrip('0')
    except Exception:
        return str(hhmm or '')


def _utc_naive_to_local_str(dt_utc, tz_name):
    if dt_utc is None:
        return None
    tz_obj, _ = resolve_timezone(tz_name)
    if tz_obj is None:
        tz_obj, _ = resolve_timezone(DEFAULT_TIMEZONE)
    aware_utc = dt_utc.replace(tzinfo=timezone.utc)
    local_dt = aware_utc.astimezone(tz_obj)
    return local_dt.strftime('%Y-%m-%d %I:%M %p').replace(' 0', ' ')


def _utc_naive_to_local_hhmm(dt_utc, tz_name):
    if dt_utc is None:
        return ''
    tz_obj, _ = resolve_timezone(tz_name)
    if tz_obj is None:
        tz_obj, _ = resolve_timezone(DEFAULT_TIMEZONE)
    return dt_utc.replace(tzinfo=timezone.utc).astimezone(tz_obj).strftime('%H:%M')


def _sanitize_error_details(raw_text):
    """Strip potential tokens/passwords and bound error length before storing or returning."""
    if not raw_text:
        return None
    text = str(raw_text).strip()
    text = re.sub(r'(?i)(bearer\s+)[A-Za-z0-9._\-+/=]+', r'\1[REDACTED]', text)
    text = re.sub(r'(?i)(password|token|secret|api_key)\s*[:=]\s*\S+', r'\1=[REDACTED]', text)
    return text[:400]


def _normalize_repeat_days(days_input):
    """Normalize weekday selection list or CSV into canonical 'Mon,Tue,...' CSV."""
    if isinstance(days_input, list):
        raw_items = [str(x).strip() for x in days_input if str(x).strip()]
    else:
        raw_items = [x.strip() for x in str(days_input or '').split(',') if x.strip()]

    lookup = {w.lower(): w for w in WEEKDAY_NAMES}
    selected = []
    seen = set()
    for item in raw_items:
        abbr = item[:3].lower()
        canonical = lookup.get(abbr)
        if canonical and canonical not in seen:
            seen.add(canonical)
            selected.append(canonical)
    # Preserve Mon..Sun order
    ordered = [w for w in WEEKDAY_NAMES if w in seen]
    return ','.join(ordered)


# ============ DATABASE MODELS ============


class MedicationReminder(db.Model):
    __tablename__ = 'medication_reminders'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    medication_name = db.Column(db.String(150), nullable=False)
    dosage = db.Column(db.String(100), nullable=True)
    scheduled_time = db.Column(db.String(5), nullable=False)  # 24-hour HH:MM
    lead_time_minutes = db.Column(db.Integer, nullable=False, default=DEFAULT_LEAD_MINUTES)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=True)
    repeat_type = db.Column(db.String(20), nullable=False, default='daily')  # daily | weekdays | once
    repeat_days = db.Column(db.String(40), nullable=True)  # e.g. "Mon,Wed,Fri"
    timezone = db.Column(db.String(64), nullable=False, default=DEFAULT_TIMEZONE)
    email_enabled = db.Column(db.Boolean, nullable=False, default=True)
    include_med_details_in_email = db.Column(db.Boolean, nullable=False, default=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True, index=True)
    next_scheduled_at_utc = db.Column(db.DateTime, nullable=True)
    next_reminder_at_utc = db.Column(db.DateTime, nullable=True, index=True)
    last_notified_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship(
        'User',
        backref=db.backref('medication_reminders', lazy=True, cascade='all, delete-orphan'),
    )
    occurrences = db.relationship(
        'MedicationReminderOccurrence',
        backref='reminder',
        lazy=True,
        cascade='all, delete-orphan',
        order_by='MedicationReminderOccurrence.scheduled_at_utc.desc()',
    )

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'medication_name': self.medication_name,
            'dosage': self.dosage or '',
            'scheduled_time': self.scheduled_time,
            'scheduled_time_display': _format_time_12h(self.scheduled_time),
            'lead_time_minutes': self.lead_time_minutes,
            'reminder_time': _calc_notify_hhmm(self.scheduled_time, self.lead_time_minutes),
            'reminder_time_display': _format_time_12h(_calc_notify_hhmm(self.scheduled_time, self.lead_time_minutes)),
            'start_date': self.start_date.isoformat() if self.start_date else None,
            'end_date': self.end_date.isoformat() if self.end_date else None,
            'repeat_type': self.repeat_type,
            'repeat_days': [d for d in (self.repeat_days or '').split(',') if d],
            'timezone': self.timezone,
            'email_enabled': bool(self.email_enabled),
            'include_med_details_in_email': bool(self.include_med_details_in_email),
            'is_active': bool(self.is_active),
            'next_reminder_at': self.next_reminder_at_utc.isoformat() + 'Z' if self.next_reminder_at_utc else None,
            'next_reminder_display': _utc_naive_to_local_str(self.next_reminder_at_utc, self.timezone),
            'last_notified_at': self.last_notified_at.isoformat() + 'Z' if self.last_notified_at else None,
            'last_notified_display': _utc_naive_to_local_str(self.last_notified_at, self.timezone),
            'created_at': self.created_at.isoformat() + 'Z' if self.created_at else None,
        }


class MedicationReminderOccurrence(db.Model):
    __tablename__ = 'medication_reminder_occurrences'
    __table_args__ = (
        db.UniqueConstraint('reminder_id', 'scheduled_at_utc', name='uq_med_rem_occ_slot'),
    )

    id = db.Column(db.Integer, primary_key=True)
    occurrence_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    reminder_id = db.Column(db.Integer, db.ForeignKey('medication_reminders.id', ondelete='CASCADE'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    scheduled_at_utc = db.Column(db.DateTime, nullable=False)
    notify_at_utc = db.Column(db.DateTime, nullable=False, index=True)
    status = db.Column(db.String(24), nullable=False, default='pending', index=True)
    claim_token = db.Column(db.String(128), nullable=True)
    claimed_at = db.Column(db.DateTime, nullable=True)
    claim_expires_at = db.Column(db.DateTime, nullable=True)
    attempt_count = db.Column(db.Integer, nullable=False, default=0)
    next_retry_at = db.Column(db.DateTime, nullable=True)
    sent_at = db.Column(db.DateTime, nullable=True)
    error_details = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self, reminder_obj=None):
        rem = reminder_obj or self.reminder
        tz_name = rem.timezone if rem else DEFAULT_TIMEZONE
        return {
            'occurrence_id': self.occurrence_uid,
            'reminder_id': self.reminder_id,
            'medication_name': rem.medication_name if rem else '',
            'dosage': (rem.dosage or '') if rem else '',
            'scheduled_at': self.scheduled_at_utc.isoformat() + 'Z',
            'scheduled_display': _utc_naive_to_local_str(self.scheduled_at_utc, tz_name),
            'notify_at': self.notify_at_utc.isoformat() + 'Z',
            'notify_display': _utc_naive_to_local_str(self.notify_at_utc, tz_name),
            'status': self.status,
            'attempt_count': self.attempt_count,
            'sent_at': self.sent_at.isoformat() + 'Z' if self.sent_at else None,
            'sent_display': _utc_naive_to_local_str(self.sent_at, tz_name),
            'error_details': self.error_details or '',
        }


# ============ SCHEDULING HELPERS ============


def _calc_notify_hhmm(scheduled_hhmm, lead_minutes):
    try:
        t = datetime.strptime(str(scheduled_hhmm).strip(), '%H:%M')
        return (t - timedelta(minutes=int(lead_minutes or 0))).strftime('%H:%M')
    except Exception:
        return str(scheduled_hhmm or '')


def compute_next_occurrence_datetimes(
    scheduled_time,
    lead_time_minutes,
    start_date,
    end_date,
    repeat_type,
    repeat_days,
    tz_name,
    now_utc=None,
    strictly_after_utc=None,
):
    """Return (scheduled_at_utc, notify_at_utc) for the next valid occurrence, or (None, None)."""
    now_utc = now_utc or _utc_now()
    tz_obj, _ = resolve_timezone(tz_name)
    if tz_obj is None:
        return None, None

    try:
        parsed_time = datetime.strptime(scheduled_time, '%H:%M').time()
    except ValueError:
        return None, None

    now_local = now_utc.replace(tzinfo=timezone.utc).astimezone(tz_obj)
    search_start = max(start_date, now_local.date() - timedelta(days=1))
    if end_date is not None and search_start > end_date:
        return None, None

    allowed_weekdays = {
        WEEKDAY_NAMES.index(d)
        for d in (repeat_days or '').split(',')
        if d in WEEKDAY_NAMES
    }

    grace_cutoff_utc = now_utc - timedelta(minutes=MISSED_GRACE_MINUTES)
    max_days = 1 if repeat_type == 'once' else 400

    for offset in range(max_days):
        candidate_date = start_date if repeat_type == 'once' else (search_start + timedelta(days=offset))
        if candidate_date < start_date:
            continue
        if end_date is not None and candidate_date > end_date:
            break
        if repeat_type == 'weekdays' and candidate_date.weekday() not in allowed_weekdays:
            continue

        sched_local = datetime.combine(candidate_date, parsed_time, tzinfo=tz_obj)
        notify_local = sched_local - timedelta(minutes=int(lead_time_minutes))
        sched_utc = sched_local.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0)
        notify_utc = notify_local.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0)

        if strictly_after_utc is not None and sched_utc <= strictly_after_utc:
            continue
        if sched_utc < grace_cutoff_utc:
            continue
        return sched_utc, notify_utc

    return None, None


def _ensure_pending_occurrence_for_reminder(rem, now_utc=None):
    """Ensure next_scheduled_at_utc / next_reminder_at_utc has an up-to-date pending occurrence row."""
    now_utc = now_utc or _utc_now()
    if not rem.is_active:
        return None

    expiry_cutoff = now_utc - timedelta(minutes=MISSED_GRACE_MINUTES)

    # If the reminder's currently scheduled slot already expired, record missed occurrence & advance
    if rem.next_scheduled_at_utc and rem.next_scheduled_at_utc < expiry_cutoff:
        existing_expired = MedicationReminderOccurrence.query.filter_by(
            reminder_id=rem.id,
            scheduled_at_utc=rem.next_scheduled_at_utc,
        ).first()
        if existing_expired and existing_expired.status in ('pending', 'claimed', 'failed'):
            existing_expired.status = 'missed'
            existing_expired.claim_token = None
            existing_expired.error_details = 'Reminder window expired before delivery'
        elif existing_expired is None:
            missed_occ = MedicationReminderOccurrence(
                occurrence_uid=f"occ_{uuid.uuid4().hex}",
                reminder_id=rem.id,
                user_id=rem.user_id,
                scheduled_at_utc=rem.next_scheduled_at_utc,
                notify_at_utc=rem.next_reminder_at_utc or rem.next_scheduled_at_utc,
                status='missed',
                error_details='Reminder window expired before delivery',
            )
            db.session.add(missed_occ)

        rem.next_scheduled_at_utc, rem.next_reminder_at_utc = compute_next_occurrence_datetimes(
            rem.scheduled_time,
            rem.lead_time_minutes,
            rem.start_date,
            rem.end_date,
            rem.repeat_type,
            rem.repeat_days,
            rem.timezone,
            now_utc=now_utc,
            strictly_after_utc=rem.next_scheduled_at_utc,
        )
        if rem.next_scheduled_at_utc is None:
            rem.is_active = False
            return None

    if rem.next_scheduled_at_utc is None:
        rem.next_scheduled_at_utc, rem.next_reminder_at_utc = compute_next_occurrence_datetimes(
            rem.scheduled_time,
            rem.lead_time_minutes,
            rem.start_date,
            rem.end_date,
            rem.repeat_type,
            rem.repeat_days,
            rem.timezone,
            now_utc=now_utc,
        )
        if rem.next_scheduled_at_utc is None:
            rem.is_active = False
            return None

    occ = MedicationReminderOccurrence.query.filter_by(
        reminder_id=rem.id,
        scheduled_at_utc=rem.next_scheduled_at_utc,
    ).first()
    if occ is None:
        occ = MedicationReminderOccurrence(
            occurrence_uid=f"occ_{uuid.uuid4().hex}",
            reminder_id=rem.id,
            user_id=rem.user_id,
            scheduled_at_utc=rem.next_scheduled_at_utc,
            notify_at_utc=rem.next_reminder_at_utc,
            status='pending',
        )
        db.session.add(occ)
    return occ


def _advance_reminder_after_completion(rem, completed_scheduled_utc, now_utc=None):
    """Compute and schedule the next recurring slot (or deactivate once/ended schedules)."""
    now_utc = now_utc or _utc_now()
    if rem.repeat_type == 'once':
        rem.is_active = False
        rem.next_scheduled_at_utc = None
        rem.next_reminder_at_utc = None
        return None

    next_sched, next_notify = compute_next_occurrence_datetimes(
        rem.scheduled_time,
        rem.lead_time_minutes,
        rem.start_date,
        rem.end_date,
        rem.repeat_type,
        rem.repeat_days,
        rem.timezone,
        now_utc=now_utc,
        strictly_after_utc=completed_scheduled_utc,
    )
    rem.next_scheduled_at_utc = next_sched
    rem.next_reminder_at_utc = next_notify
    if next_sched is None:
        rem.is_active = False
        return None

    existing = MedicationReminderOccurrence.query.filter_by(
        reminder_id=rem.id,
        scheduled_at_utc=next_sched,
    ).first()
    if existing is None:
        occ = MedicationReminderOccurrence(
            occurrence_uid=f"occ_{uuid.uuid4().hex}",
            reminder_id=rem.id,
            user_id=rem.user_id,
            scheduled_at_utc=next_sched,
            notify_at_utc=next_notify,
            status='pending',
        )
        db.session.add(occ)
        return occ
    return existing


def _validate_reminder_payload(data, existing=None):
    """Validate and normalize patient reminder form payload."""
    if not isinstance(data, dict):
        return None, 'Invalid JSON payload'

    med_name = (data.get('medication_name') or '').strip()
    if not med_name:
        return None, 'Medication name is required.'
    if len(med_name) > 150:
        return None, 'Medication name must be 150 characters or fewer.'

    dosage = (data.get('dosage') or '').strip()
    if len(dosage) > 100:
        return None, 'Dosage must be 100 characters or fewer.'

    scheduled_time = (data.get('scheduled_time') or '').strip()
    if not re.match(r'^([01]\d|2[0-3]):[0-5]\d$', scheduled_time):
        return None, 'Scheduled medication time must be in valid HH:MM format.'

    raw_lead = data.get('lead_time_minutes', DEFAULT_LEAD_MINUTES if existing is None else existing.lead_time_minutes)
    try:
        lead_time = int(raw_lead)
    except (TypeError, ValueError):
        return None, 'Reminder lead time must be a whole number of minutes.'
    if lead_time < 0 or lead_time > 180:
        return None, 'Reminder lead time must be between 0 and 180 minutes.'

    tz_name_raw = (data.get('timezone') or (existing.timezone if existing else DEFAULT_TIMEZONE)).strip()
    tz_obj, tz_clean = resolve_timezone(tz_name_raw)
    if tz_obj is None:
        return None, f'Unsupported timezone: {tz_name_raw}'

    now_local_date = _utc_now().replace(tzinfo=timezone.utc).astimezone(tz_obj).date()
    start_raw = (data.get('start_date') or '').strip()
    if not start_raw:
        start_date_val = existing.start_date if existing else now_local_date
    else:
        try:
            start_date_val = datetime.strptime(start_raw, '%Y-%m-%d').date()
        except ValueError:
            return None, 'Invalid start date (expected YYYY-MM-DD).'

    end_raw = (data.get('end_date') or '').strip()
    end_date_val = None
    if end_raw:
        try:
            end_date_val = datetime.strptime(end_raw, '%Y-%m-%d').date()
        except ValueError:
            return None, 'Invalid end date (expected YYYY-MM-DD).'
        if end_date_val < start_date_val:
            return None, 'End date cannot be earlier than start date.'

    repeat_type = (data.get('repeat_type') or 'daily').strip().lower()
    if repeat_type not in ('daily', 'weekdays', 'once'):
        return None, 'Repeat frequency must be daily, weekdays, or once.'

    repeat_days_csv = ''
    if repeat_type == 'weekdays':
        repeat_days_csv = _normalize_repeat_days(data.get('repeat_days'))
        if not repeat_days_csv:
            return None, 'Please select at least one weekday.'

    email_enabled = bool(data.get('email_enabled', True if existing is None else existing.email_enabled))
    include_details = bool(
        data.get('include_med_details_in_email', False if existing is None else existing.include_med_details_in_email)
    )

    return {
        'medication_name': med_name,
        'dosage': dosage or None,
        'scheduled_time': scheduled_time,
        'lead_time_minutes': lead_time,
        'start_date': start_date_val,
        'end_date': end_date_val,
        'repeat_type': repeat_type,
        'repeat_days': repeat_days_csv or None,
        'timezone': tz_clean,
        'email_enabled': email_enabled,
        'include_med_details_in_email': include_details,
    }, None


# ============ N8N API SECURITY DECORATOR ============


def require_n8n_bearer_auth(f):
    """Authenticate n8n Cloud requests with Bearer token and optional production HTTPS check."""
    @wraps(f)
    def decorated(*args, **kwargs):
        require_https = (
            os.getenv('FLASK_ENV', '').lower() == 'production'
            or os.getenv('REQUIRE_HTTPS_N8N', '').lower() in ('1', 'true', 'yes')
        )
        if require_https:
            proto = (request.headers.get('X-Forwarded-Proto') or '').split(',')[0].strip().lower()
            if not (request.is_secure or proto == 'https'):
                return jsonify({'success': False, 'message': 'HTTPS is required in production.'}), 403

        expected_token = (os.getenv('N8N_REMINDER_API_TOKEN') or '').strip()
        if not expected_token:
            return jsonify({
                'success': False,
                'message': 'N8N_REMINDER_API_TOKEN is not configured on the server.',
            }), 503

        auth_header = request.headers.get('Authorization', '')
        parts = auth_header.split(' ', 1)
        if len(parts) != 2 or parts[0].lower() != 'bearer':
            return jsonify({'success': False, 'message': 'Missing or malformed Bearer token.'}), 401

        provided_token = parts[1].strip()
        if not provided_token or not hmac.compare_digest(provided_token, expected_token):
            return jsonify({'success': False, 'message': 'Invalid API token.'}), 401

        return f(*args, **kwargs)
    return decorated


# ============ PATIENT-FACING MEDICATION REMINDER ROUTES ============


@medication_reminders_bp.route('/api/medication-reminders', methods=['GET'])
@login_required
def list_medication_reminders():
    """List logged-in patient's medication reminders and recent delivery history."""
    try:
        user_id = session['user_id']
        now_utc = _utc_now()
        reminders = (
            MedicationReminder.query
            .filter_by(user_id=user_id)
            .order_by(MedicationReminder.created_at.desc())
            .all()
        )

        # Keep upcoming/missed state fresh without modifying past sent records
        dirty = False
        for rem in reminders:
            if rem.is_active:
                prev_sched = rem.next_scheduled_at_utc
                _ensure_pending_occurrence_for_reminder(rem, now_utc=now_utc)
                if rem.next_scheduled_at_utc != prev_sched:
                    dirty = True
        if dirty:
            db.session.commit()

        history_rows = (
            MedicationReminderOccurrence.query
            .filter_by(user_id=user_id)
            .order_by(MedicationReminderOccurrence.scheduled_at_utc.desc(), MedicationReminderOccurrence.id.desc())
            .limit(40)
            .all()
        )
        rem_map = {r.id: r for r in reminders}

        return jsonify({
            'success': True,
            'timezone_default': DEFAULT_TIMEZONE,
            'reminders': [r.to_dict() for r in reminders],
            'history': [h.to_dict(rem_map.get(h.reminder_id)) for h in history_rows],
        })
    except Exception as exc:
        db.session.rollback()
        print(f'[ERROR] list_medication_reminders failed: {exc}')
        return jsonify({'success': False, 'message': 'Failed to load medication reminders'}), 500


@medication_reminders_bp.route('/api/medication-reminders', methods=['POST'])
@login_required
def create_medication_reminder():
    """Create a patient medication reminder schedule and materialize its next occurrence."""
    try:
        data = request.get_json(silent=True) or {}
        cleaned, err = _validate_reminder_payload(data)
        if err:
            return jsonify({'success': False, 'message': err}), 400

        now_utc = _utc_now()
        rem = MedicationReminder(
            user_id=session['user_id'],
            is_active=True,
            **cleaned,
        )
        next_sched, next_notify = compute_next_occurrence_datetimes(
            rem.scheduled_time,
            rem.lead_time_minutes,
            rem.start_date,
            rem.end_date,
            rem.repeat_type,
            rem.repeat_days,
            rem.timezone,
            now_utc=now_utc,
        )
        if next_sched is None:
            return jsonify({
                'success': False,
                'message': 'Selected schedule does not yield any upcoming reminder date/time.',
            }), 400

        rem.next_scheduled_at_utc = next_sched
        rem.next_reminder_at_utc = next_notify
        db.session.add(rem)
        db.session.flush()

        occ = MedicationReminderOccurrence(
            occurrence_uid=f"occ_{uuid.uuid4().hex}",
            reminder_id=rem.id,
            user_id=rem.user_id,
            scheduled_at_utc=next_sched,
            notify_at_utc=next_notify,
            status='pending',
        )
        db.session.add(occ)
        db.session.commit()

        return jsonify({
            'success': True,
            'message': 'Medication reminder created.',
            'reminder': rem.to_dict(),
        }), 201
    except Exception as exc:
        db.session.rollback()
        print(f'[ERROR] create_medication_reminder failed: {exc}')
        return jsonify({'success': False, 'message': 'Failed to create medication reminder'}), 500


@medication_reminders_bp.route('/api/medication-reminders/<int:reminder_id>', methods=['PUT'])
@login_required
def update_medication_reminder(reminder_id):
    """Edit an existing patient medication reminder and recalculate its upcoming occurrence."""
    try:
        rem = MedicationReminder.query.filter_by(id=reminder_id, user_id=session['user_id']).first()
        if not rem:
            return jsonify({'success': False, 'message': 'Medication reminder not found'}), 404

        data = request.get_json(silent=True) or {}
        cleaned, err = _validate_reminder_payload(data, existing=rem)
        if err:
            return jsonify({'success': False, 'message': err}), 400

        for k, v in cleaned.items():
            setattr(rem, k, v)

        # Cancel any unclaimed future pending occurrences tied to the previous schedule
        for old_occ in MedicationReminderOccurrence.query.filter_by(reminder_id=rem.id, status='pending').all():
            old_occ.status = 'cancelled'

        now_utc = _utc_now()
        if rem.is_active:
            next_sched, next_notify = compute_next_occurrence_datetimes(
                rem.scheduled_time,
                rem.lead_time_minutes,
                rem.start_date,
                rem.end_date,
                rem.repeat_type,
                rem.repeat_days,
                rem.timezone,
                now_utc=now_utc,
            )
            if next_sched is None:
                db.session.rollback()
                return jsonify({
                    'success': False,
                    'message': 'Updated schedule does not yield any upcoming reminder date/time.',
                }), 400

            rem.next_scheduled_at_utc = next_sched
            rem.next_reminder_at_utc = next_notify
            existing_slot = MedicationReminderOccurrence.query.filter_by(
                reminder_id=rem.id,
                scheduled_at_utc=next_sched,
            ).first()
            if existing_slot is None:
                db.session.add(MedicationReminderOccurrence(
                    occurrence_uid=f"occ_{uuid.uuid4().hex}",
                    reminder_id=rem.id,
                    user_id=rem.user_id,
                    scheduled_at_utc=next_sched,
                    notify_at_utc=next_notify,
                    status='pending',
                ))
            elif existing_slot.status == 'cancelled':
                existing_slot.status = 'pending'
                existing_slot.notify_at_utc = next_notify

        db.session.commit()
        return jsonify({
            'success': True,
            'message': 'Medication reminder updated.',
            'reminder': rem.to_dict(),
        })
    except Exception as exc:
        db.session.rollback()
        print(f'[ERROR] update_medication_reminder failed: {exc}')
        return jsonify({'success': False, 'message': 'Failed to update medication reminder'}), 500


@medication_reminders_bp.route('/api/medication-reminders/<int:reminder_id>/toggle', methods=['PATCH'])
@login_required
def toggle_medication_reminder(reminder_id):
    """Pause or resume a patient's medication reminder."""
    try:
        rem = MedicationReminder.query.filter_by(id=reminder_id, user_id=session['user_id']).first()
        if not rem:
            return jsonify({'success': False, 'message': 'Medication reminder not found'}), 404

        data = request.get_json(silent=True) or {}
        if 'is_active' in data:
            rem.is_active = bool(data.get('is_active'))
        else:
            rem.is_active = not rem.is_active

        now_utc = _utc_now()
        if not rem.is_active:
            for old_occ in MedicationReminderOccurrence.query.filter_by(reminder_id=rem.id, status='pending').all():
                old_occ.status = 'cancelled'
            rem.next_scheduled_at_utc = None
            rem.next_reminder_at_utc = None
        else:
            next_sched, next_notify = compute_next_occurrence_datetimes(
                rem.scheduled_time,
                rem.lead_time_minutes,
                rem.start_date,
                rem.end_date,
                rem.repeat_type,
                rem.repeat_days,
                rem.timezone,
                now_utc=now_utc,
            )
            if next_sched is None:
                db.session.rollback()
                return jsonify({
                    'success': False,
                    'message': 'This reminder has no remaining future occurrences to resume.',
                }), 400
            rem.next_scheduled_at_utc = next_sched
            rem.next_reminder_at_utc = next_notify
            existing_slot = MedicationReminderOccurrence.query.filter_by(
                reminder_id=rem.id,
                scheduled_at_utc=next_sched,
            ).first()
            if existing_slot is None:
                db.session.add(MedicationReminderOccurrence(
                    occurrence_uid=f"occ_{uuid.uuid4().hex}",
                    reminder_id=rem.id,
                    user_id=rem.user_id,
                    scheduled_at_utc=next_sched,
                    notify_at_utc=next_notify,
                    status='pending',
                ))
            elif existing_slot.status == 'cancelled':
                existing_slot.status = 'pending'

        db.session.commit()
        state_word = 'resumed' if rem.is_active else 'paused'
        return jsonify({
            'success': True,
            'message': f'Medication reminder {state_word}.',
            'reminder': rem.to_dict(),
        })
    except Exception as exc:
        db.session.rollback()
        print(f'[ERROR] toggle_medication_reminder failed: {exc}')
        return jsonify({'success': False, 'message': 'Failed to toggle medication reminder'}), 500


@medication_reminders_bp.route('/api/medication-reminders/<int:reminder_id>', methods=['DELETE'])
@login_required
def delete_medication_reminder(reminder_id):
    """Delete a patient's medication reminder and its history."""
    try:
        rem = MedicationReminder.query.filter_by(id=reminder_id, user_id=session['user_id']).first()
        if not rem:
            return jsonify({'success': False, 'message': 'Medication reminder not found'}), 404

        db.session.delete(rem)
        db.session.commit()
        return jsonify({'success': True, 'message': 'Medication reminder deleted.'})
    except Exception as exc:
        db.session.rollback()
        print(f'[ERROR] delete_medication_reminder failed: {exc}')
        return jsonify({'success': False, 'message': 'Failed to delete medication reminder'}), 500


# ============ N8N CLOUD INTEGRATION APIS ============


@medication_reminders_bp.route('/api/integrations/n8n/medication-reminders/claim', methods=['POST'])
@require_n8n_bearer_auth
def n8n_claim_due_reminders():
    """Atomically claim due medication reminder occurrences for n8n Cloud delivery."""
    try:
        now_utc = _utc_now()
        expiry_cutoff = now_utc - timedelta(minutes=MISSED_GRACE_MINUTES)
        claimed_items = []

        with _claim_lock:
            # 1. Recover any stale in-flight claims whose lock expired
            stale_claims = MedicationReminderOccurrence.query.filter(
                MedicationReminderOccurrence.status == 'claimed',
                MedicationReminderOccurrence.claim_expires_at < now_utc,
            ).all()
            for sc in stale_claims:
                sc.claim_token = None
                if sc.scheduled_at_utc < expiry_cutoff:
                    sc.status = 'missed'
                    sc.error_details = 'Claim expired past medication window'
                elif sc.attempt_count >= MAX_RETRY_ATTEMPTS:
                    sc.status = 'missed'
                    sc.error_details = 'Maximum retry attempts exceeded'
                else:
                    sc.status = 'failed'
                    sc.next_retry_at = now_utc + timedelta(seconds=60)
                    sc.error_details = 'Previous worker claim timed out'

            # 2. Reconcile active reminders so upcoming occurrences exist & past ones are recorded missed
            active_reminders = MedicationReminder.query.filter_by(
                is_active=True,
                email_enabled=True,
            ).all()
            for rem in active_reminders:
                _ensure_pending_occurrence_for_reminder(rem, now_utc=now_utc)
            db.session.commit()

            # 3. Query due candidates (pending OR retryable failed) within timely window
            due_pending = MedicationReminderOccurrence.query.filter(
                MedicationReminderOccurrence.status == 'pending',
                MedicationReminderOccurrence.notify_at_utc <= now_utc,
            ).all()
            due_retry = MedicationReminderOccurrence.query.filter(
                MedicationReminderOccurrence.status == 'failed',
                MedicationReminderOccurrence.attempt_count < MAX_RETRY_ATTEMPTS,
                MedicationReminderOccurrence.next_retry_at <= now_utc,
            ).all()
            candidates = due_pending + due_retry

            for occ in candidates:
                rem = MedicationReminder.query.get(occ.reminder_id)
                if not rem or not rem.is_active or not rem.email_enabled:
                    occ.status = 'cancelled'
                    continue

                if occ.scheduled_at_utc < expiry_cutoff:
                    occ.status = 'missed'
                    occ.claim_token = None
                    occ.error_details = 'Reminder window expired before delivery'
                    _advance_reminder_after_completion(rem, occ.scheduled_at_utc, now_utc=now_utc)
                    continue

                # Ensure duplicate occurrence for same slot isn't already sent
                already_sent = MedicationReminderOccurrence.query.filter(
                    MedicationReminderOccurrence.reminder_id == rem.id,
                    MedicationReminderOccurrence.scheduled_at_utc == occ.scheduled_at_utc,
                    MedicationReminderOccurrence.status == 'sent',
                ).first()
                if already_sent:
                    occ.status = 'cancelled'
                    continue

                user = User.query.get(rem.user_id)
                if not user:
                    continue
                user_settings = getattr(user, 'notification_settings', None)
                if user_settings is not None and not user_settings.email_enabled:
                    continue
                patient_email = (user.email or '').strip()
                if not EMAIL_REGEX.match(patient_email):
                    continue

                # Atomic conditional claim at SQL level prevents overlapping worker double-claims
                claim_token = secrets.token_urlsafe(32)
                claim_expires = now_utc + timedelta(minutes=CLAIM_TTL_MINUTES)
                updated_rows = (
                    MedicationReminderOccurrence.query
                    .filter(
                        and_(
                            MedicationReminderOccurrence.id == occ.id,
                            MedicationReminderOccurrence.status.in_(['pending', 'failed']),
                        )
                    )
                    .update(
                        {
                            'status': 'claimed',
                            'claim_token': claim_token,
                            'claimed_at': now_utc,
                            'claim_expires_at': claim_expires,
                            'attempt_count': occ.attempt_count + 1,
                            'updated_at': now_utc,
                        },
                        synchronize_session=False,
                    )
                )
                if updated_rows != 1:
                    continue

                patient_name = (user.full_name or user.username or 'Patient').strip()
                sched_disp = _format_time_12h(rem.scheduled_time)
                rem_hhmm = _utc_naive_to_local_hhmm(occ.notify_at_utc, rem.timezone)
                include_details = bool(rem.include_med_details_in_email)

                email_subject, email_html = tpl.render_n8n_medication_reminder_email(
                    patient_name=patient_name,
                    scheduled_time_display=sched_disp,
                    lead_time_minutes=rem.lead_time_minutes,
                    include_details=include_details,
                    medication_name=rem.medication_name if include_details else None,
                    dosage=rem.dosage if include_details else None,
                )

                claimed_items.append({
                    'occurrence_id': occ.occurrence_uid,
                    'claim_token': claim_token,
                    'patient_name': patient_name,
                    'patient_email': patient_email,
                    'medication_name': rem.medication_name if include_details else None,
                    'dosage': (rem.dosage or None) if include_details else None,
                    'include_details': include_details,
                    'scheduled_time': rem.scheduled_time,
                    'scheduled_time_display': sched_disp,
                    'reminder_time': rem_hhmm,
                    'reminder_time_display': _format_time_12h(rem_hhmm),
                    'timezone': rem.timezone,
                    'email_subject': email_subject,
                    'email_html': email_html,
                })

            db.session.commit()

        return jsonify({'items': claimed_items})
    except Exception as exc:
        db.session.rollback()
        print(f'[ERROR] n8n_claim_due_reminders failed: {exc}')
        return jsonify({'success': False, 'message': 'Failed to claim due reminders'}), 500


@medication_reminders_bp.route('/api/integrations/n8n/medication-reminders/sent', methods=['POST'])
@require_n8n_bearer_auth
def n8n_mark_reminder_sent():
    """Confirm email delivery for a claimed occurrence and advance recurring schedules."""
    try:
        data = request.get_json(silent=True) or {}
        occ_uid = (data.get('occurrence_id') or '').strip()
        claim_token = (data.get('claim_token') or '').strip()

        if not occ_uid or not claim_token:
            return jsonify({'success': False, 'message': 'occurrence_id and claim_token are required.'}), 400

        now_utc = _utc_now()
        with _claim_lock:
            occ = MedicationReminderOccurrence.query.filter_by(occurrence_uid=occ_uid).first()
            if not occ:
                return jsonify({'success': False, 'message': 'Occurrence not found.'}), 404

            if occ.status == 'sent':
                return jsonify({'success': False, 'message': 'Occurrence already marked as sent.'}), 409

            if occ.status != 'claimed' or not occ.claim_token:
                return jsonify({'success': False, 'message': f'Occurrence cannot be completed from status {occ.status}.'}), 409

            if not hmac.compare_digest(occ.claim_token, claim_token):
                return jsonify({'success': False, 'message': 'Invalid claim token.'}), 401

            if occ.claim_expires_at and now_utc > occ.claim_expires_at:
                occ.status = 'failed'
                occ.claim_token = None
                occ.next_retry_at = now_utc + timedelta(seconds=60)
                occ.error_details = 'Claim token expired before completion callback'
                db.session.commit()
                return jsonify({'success': False, 'message': 'Claim token has expired.'}), 409

            occ.status = 'sent'
            occ.sent_at = now_utc
            occ.claim_token = None
            occ.next_retry_at = None
            occ.error_details = None

            rem = MedicationReminder.query.get(occ.reminder_id)
            if rem:
                rem.last_notified_at = now_utc
                if rem.is_active:
                    _advance_reminder_after_completion(rem, occ.scheduled_at_utc, now_utc=now_utc)

            db.session.commit()
            return jsonify({
                'success': True,
                'occurrence_id': occ.occurrence_uid,
                'status': 'sent',
                'sent_at': occ.sent_at.isoformat() + 'Z',
                'next_reminder_at': (rem.next_reminder_at_utc.isoformat() + 'Z') if (rem and rem.next_reminder_at_utc) else None,
            })
    except Exception as exc:
        db.session.rollback()
        print(f'[ERROR] n8n_mark_reminder_sent failed: {exc}')
        return jsonify({'success': False, 'message': 'Failed to record sent status'}), 500


@medication_reminders_bp.route('/api/integrations/n8n/medication-reminders/failed', methods=['POST'])
@require_n8n_bearer_auth
def n8n_mark_reminder_failed():
    """Record delivery failure for a claimed occurrence with exponential backoff retry."""
    try:
        data = request.get_json(silent=True) or {}
        occ_uid = (data.get('occurrence_id') or '').strip()
        claim_token = (data.get('claim_token') or '').strip()
        raw_error = data.get('error') or data.get('error_details') or 'Email delivery failed'

        if not occ_uid or not claim_token:
            return jsonify({'success': False, 'message': 'occurrence_id and claim_token are required.'}), 400

        now_utc = _utc_now()
        safe_err = _sanitize_error_details(raw_error)

        with _claim_lock:
            occ = MedicationReminderOccurrence.query.filter_by(occurrence_uid=occ_uid).first()
            if not occ:
                return jsonify({'success': False, 'message': 'Occurrence not found.'}), 404

            if occ.status == 'sent':
                return jsonify({'success': False, 'message': 'Occurrence already marked as sent.'}), 409

            if occ.status != 'claimed' or not occ.claim_token:
                return jsonify({'success': False, 'message': f'Occurrence is not currently claimed (status: {occ.status}).'}), 409

            if not hmac.compare_digest(occ.claim_token, claim_token):
                return jsonify({'success': False, 'message': 'Invalid claim token.'}), 401

            rem = MedicationReminder.query.get(occ.reminder_id)
            expiry_cutoff = now_utc - timedelta(minutes=MISSED_GRACE_MINUTES)
            occ.claim_token = None
            occ.error_details = safe_err

            can_retry = (
                occ.attempt_count < MAX_RETRY_ATTEMPTS
                and occ.scheduled_at_utc >= expiry_cutoff
            )
            if can_retry:
                backoff_seconds = 60 * (2 ** max(0, occ.attempt_count - 1))
                occ.status = 'failed'
                occ.next_retry_at = now_utc + timedelta(seconds=backoff_seconds)
            else:
                occ.status = 'missed'
                occ.next_retry_at = None
                if rem and rem.is_active:
                    _advance_reminder_after_completion(rem, occ.scheduled_at_utc, now_utc=now_utc)

            db.session.commit()
            return jsonify({
                'success': True,
                'occurrence_id': occ.occurrence_uid,
                'status': occ.status,
                'attempt_count': occ.attempt_count,
                'next_retry_at': occ.next_retry_at.isoformat() + 'Z' if occ.next_retry_at else None,
            })
    except Exception as exc:
        db.session.rollback()
        print(f'[ERROR] n8n_mark_reminder_failed failed: {exc}')
        return jsonify({'success': False, 'message': 'Failed to record delivery failure'}), 500
