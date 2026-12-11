# ============================================
# VITAL SENSE - STAFF & ADMIN AUTH BLUEPRINT
# File: staff.py
# ============================================

import hashlib
import io
import os
import re
import secrets
import sys
import threading
import time
import uuid
from collections import defaultdict
from datetime import datetime
from functools import wraps

from flask import (
    Blueprint,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    session,
)
from werkzeug.security import generate_password_hash
from werkzeug.utils import secure_filename

from email_service import (
    notify_appointment_approved,
    notify_appointment_cancelled,
    notify_appointment_rejected,
    notify_doctor_assigned,
)

# Resolve main app module safely whether started via run.py or app.py
_main = sys.modules.get('__main__')
if _main is not None and hasattr(_main, 'db') and hasattr(_main, 'User'):
    _app_module = _main
else:
    import app as _app_module

db = _app_module.db
User = _app_module.User

staff_bp = Blueprint('staff', __name__)

ALLOWED_CERT_EXTENSIONS = {'pdf', 'jpg', 'jpeg', 'png'}
MAX_CERT_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_REQUEST_BYTES = 6 * 1024 * 1024  # 5 MB file + multipart form fields overhead
STAFF_SESSION_DURATION_SECONDS = 8 * 3600  # 8 hours

RATE_LIMIT_MAX_ATTEMPTS = 5
RATE_LIMIT_WINDOW_SECONDS = 15 * 60  # 15 minutes
_failed_login_attempts = defaultdict(list)
_rate_limit_lock = threading.Lock()

# Routes restricted to patients only (blocked for staff)
PATIENT_ONLY_PAGE_PATHS = {
    '/',
    '/index.html',
    '/health-goals',
    '/today-reminders',
    '/appointments',
}
PATIENT_ONLY_API_PREFIXES = (
    '/api/vitals',
    '/api/medications',
    '/api/medication-reminders',
    '/api/emergency-contacts',
    '/api/ai/',
    '/api/profile',
    '/api/notifications/settings',
    '/api/export/pdf',
    '/api/analytics/',
    '/api/reminders/',
    '/api/chat',
    '/api/appointments/',
    '/api/sos',
)


# ============ DATABASE MODEL ============

class StaffProfile(db.Model):
    __tablename__ = 'staff_profiles'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, unique=True)
    hospital_id = db.Column(db.String(32), nullable=False, unique=True, index=True)
    hospital_name = db.Column(db.String(200), nullable=False)
    hospital_location = db.Column(db.String(200), nullable=False)
    hospital_name_normalized = db.Column(db.String(200), nullable=False, index=True)
    hospital_location_normalized = db.Column(db.String(200), nullable=False, index=True)
    certificate_filename = db.Column(db.String(255), nullable=False)
    certificate_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    status = db.Column(db.String(20), nullable=False, default='pending')
    rejection_reason = db.Column(db.Text)
    reviewed_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    reviewed_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship(
        'User',
        foreign_keys=[user_id],
        backref=db.backref('staff_profile', uselist=False, lazy=True),
    )
    reviewer = db.relationship('User', foreign_keys=[reviewed_by])

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'hospital_id': self.hospital_id,
            'hospital_name': self.hospital_name,
            'hospital_location': self.hospital_location,
            'status': self.status,
            'rejection_reason': self.rejection_reason or '',
            'reviewed_by': self.reviewed_by,
            'reviewed_at': self.reviewed_at.isoformat() if self.reviewed_at else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


# ============ BLUEPRINT HOOKS ============

@staff_bp.record_once
def configure_upload_limit(state):
    """Set MAX_CONTENT_LENGTH cleanly without impacting existing JSON routes."""
    if state.app.config.get('MAX_CONTENT_LENGTH') is None:
        state.app.config['MAX_CONTENT_LENGTH'] = MAX_REQUEST_BYTES


@staff_bp.app_errorhandler(413)
def handle_request_entity_too_large(error):
    if request.path.startswith('/api/'):
        return jsonify({
            'success': False,
            'message': 'Uploaded file exceeds the 5 MB maximum size limit.',
        }), 413
    return 'Uploaded file exceeds the 5 MB maximum size limit.', 413


@staff_bp.before_app_request
def enforce_role_boundaries_and_staff_ttl():
    """Enforce 8-hour staff session expiry and cross-role route isolation."""
    path = request.path

    # Allow static assets and public/debug routes
    if path.startswith('/static/') or path.startswith('/debug/'):
        return None

    # Allow auth endpoints & logout for all roles
    if path in ('/api/auth/login', '/api/auth/register', '/api/auth/logout', '/api/auth/status'):
        return None
    if path in ('/api/staff/login', '/api/staff/register', '/api/staff/session-role'):
        return None

    if 'user_id' not in session:
        return None

    user = User.query.get(session['user_id'])
    if not user:
        session.clear()
        return None

    role = getattr(user, 'role', 'patient') or 'patient'

    # Enforce 8-hour expiration on staff sessions
    if role == 'staff':
        expires_at = session.get('staff_expires_at')
        if not expires_at or time.time() > float(expires_at):
            session.clear()
            if path.startswith('/api/'):
                return jsonify({
                    'success': False,
                    'message': 'Your staff session has expired. Please sign in again.',
                }), 401
            return redirect('/auth.html?role=staff')

        # Redirect logged-in staff away from /auth.html directly to /staff/dashboard
        if path == '/auth.html':
            return redirect('/staff/dashboard')

        # Block staff from opening patient-only pages or APIs
        if path in PATIENT_ONLY_PAGE_PATHS:
            return render_template('403.html', current_role=role), 403
        if any(path.startswith(prefix) for prefix in PATIENT_ONLY_API_PREFIXES):
            return jsonify({'success': False, 'message': 'Access forbidden for staff accounts.'}), 403

    elif role in ('admin', 'super_admin'):
        if path == '/auth.html':
            return redirect('/super-admin')

    return None


# ============ HELPERS & DECORATORS ============

def normalize_text(value):
    """Trim, lowercase, and collapse repeated whitespace."""
    return re.sub(r'\s+', ' ', (value or '').strip()).lower()


def normalize_hospital_id(value):
    """Trim and uppercase Hospital ID."""
    return re.sub(r'\s+', '', (value or '').strip()).upper()


def generate_hospital_id():
    """Generate a unique human-readable Hospital ID such as HOSP-7F3A9C."""
    for _ in range(20):
        candidate = f"HOSP-{secrets.token_hex(3).upper()}"
        if not StaffProfile.query.filter_by(hospital_id=candidate).first():
            return candidate
    return f"HOSP-{uuid.uuid4().hex[:8].upper()}"


def get_client_ip():
    forwarded = request.headers.get('X-Forwarded-For', '')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.remote_addr or 'unknown'


def is_rate_limited(ip_addr):
    now = time.time()
    with _rate_limit_lock:
        recent = [ts for ts in _failed_login_attempts[ip_addr] if now - ts < RATE_LIMIT_WINDOW_SECONDS]
        _failed_login_attempts[ip_addr] = recent
        return len(recent) >= RATE_LIMIT_MAX_ATTEMPTS


def record_failed_attempt(ip_addr):
    now = time.time()
    with _rate_limit_lock:
        recent = [ts for ts in _failed_login_attempts[ip_addr] if now - ts < RATE_LIMIT_WINDOW_SECONDS]
        recent.append(now)
        _failed_login_attempts[ip_addr] = recent


def clear_failed_attempts(ip_addr):
    with _rate_limit_lock:
        _failed_login_attempts.pop(ip_addr, None)


def get_certificates_dir():
    cert_dir = os.path.join(current_app.instance_path, 'staff_certificates')
    os.makedirs(cert_dir, exist_ok=True)
    return cert_dir


def detect_magic_type(file_bytes):
    """Verify actual binary signature (magic bytes) of PDF, JPG/JPEG, or PNG."""
    if file_bytes.startswith(b'%PDF-'):
        return 'pdf'
    if file_bytes.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if file_bytes.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    return None


def validate_and_read_certificate(file_storage):
    """Validate uploaded certificate extension, size (<= 5 MB), and magic bytes."""
    if not file_storage or not file_storage.filename:
        return None, None, None, 'Hospital-provided certificate file is required.'

    safe_orig = secure_filename(file_storage.filename)
    if '.' not in safe_orig:
        return None, None, None, 'Certificate must be a PDF, JPG, JPEG, or PNG file.'

    ext = safe_orig.rsplit('.', 1)[1].lower()
    if ext not in ALLOWED_CERT_EXTENSIONS:
        return None, None, None, 'Only PDF, JPG, JPEG, and PNG certificate files are allowed.'

    file_bytes = file_storage.read(MAX_CERT_BYTES + 1)
    if not file_bytes:
        return None, None, None, 'Uploaded certificate file is empty.'

    if len(file_bytes) > MAX_CERT_BYTES:
        return None, None, None, 'Certificate file size must not exceed 5 MB.'

    detected = detect_magic_type(file_bytes)
    expected = 'jpg' if ext in ('jpg', 'jpeg') else ext
    if detected != expected:
        return None, None, None, 'Certificate file content does not match a valid PDF, JPG, or PNG.'

    cert_hash = hashlib.sha256(file_bytes).hexdigest()
    return file_bytes, ext, cert_hash, None


def get_redirect_for_role(role):
    if role == 'staff':
        return '/staff/dashboard'
    if role in ('admin', 'super_admin'):
        return '/super-admin'
    return '/'


def role_required(*allowed_roles):
    """Decorator built on top of existing session authentication to enforce user roles."""
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            is_api = request.path.startswith('/api/')
            if 'user_id' not in session:
                if is_api:
                    return jsonify({'success': False, 'message': 'Authentication required'}), 401
                return redirect('/auth.html')

            user = User.query.get(session['user_id'])
            if not user:
                session.clear()
                if is_api:
                    return jsonify({'success': False, 'message': 'Authentication required'}), 401
                return redirect('/auth.html')

            user_role = getattr(user, 'role', 'patient') or 'patient'

            if user_role == 'staff':
                expires_at = session.get('staff_expires_at')
                if not expires_at or time.time() > float(expires_at):
                    session.clear()
                    if is_api:
                        return jsonify({'success': False, 'message': 'Staff session expired'}), 401
                    return redirect('/auth.html?role=staff')

            if user_role not in allowed_roles and not (user_role == 'super_admin' and 'admin' in allowed_roles):
                if is_api:
                    return jsonify({'success': False, 'message': 'Forbidden: insufficient permissions'}), 403
                return render_template('403.html', current_role=user_role), 403

            return f(*args, **kwargs)
        return decorated
    return decorator


# ============ STAFF AUTH ENDPOINTS ============

@staff_bp.route('/api/staff/session-role', methods=['GET'])
def session_role():
    """Return current authenticated user role and target landing route."""
    if 'user_id' not in session:
        return jsonify({'authenticated': False})

    user = User.query.get(session['user_id'])
    if not user:
        return jsonify({'authenticated': False})

    role = getattr(user, 'role', 'patient') or 'patient'
    return jsonify({
        'authenticated': True,
        'role': role,
        'redirect': get_redirect_for_role(role),
    })


@staff_bp.route('/api/staff/register', methods=['POST'])
def staff_register():
    """Register a new hospital staff account with certificate upload and auto-generated Hospital ID."""
    try:
        hospital_name = (request.form.get('hospital_name') or '').strip()
        hospital_location = (request.form.get('hospital_location') or '').strip()
        cert_file = request.files.get('certificate')

        if not hospital_name or not hospital_location:
            return jsonify({
                'success': False,
                'message': 'Hospital Name and Hospital Location are required.',
            }), 400

        norm_name = normalize_text(hospital_name)
        norm_location = normalize_text(hospital_location)
        if not norm_name or not norm_location:
            return jsonify({
                'success': False,
                'message': 'Hospital Name and Hospital Location cannot be blank.',
            }), 400

        file_bytes, ext, cert_hash, err = validate_and_read_certificate(cert_file)
        if err:
            return jsonify({'success': False, 'message': err}), 400

        if StaffProfile.query.filter_by(certificate_hash=cert_hash).first():
            return jsonify({
                'success': False,
                'message': 'A staff account with this certificate has already been registered.',
            }), 409

        # Store certificate outside static/ with a random UUID filename
        cert_dir = get_certificates_dir()
        stored_filename = secure_filename(f'{uuid.uuid4().hex}.{ext}')
        stored_path = os.path.join(cert_dir, stored_filename)
        with open(stored_path, 'wb') as out_file:
            out_file.write(file_bytes)

        hospital_id = generate_hospital_id()

        # Create minimal internal linked user record (staff never sees/uses these)
        internal_id = uuid.uuid4().hex[:12]
        internal_user = User(
            username=f'staff_{internal_id}',
            email=f'staff_{internal_id}@internal.vitalsense.local',
            password_hash=generate_password_hash(secrets.token_urlsafe(32)),
            full_name=f'{hospital_name} Staff',
            role='staff',
        )
        db.session.add(internal_user)
        db.session.flush()

        profile = StaffProfile(
            user_id=internal_user.id,
            hospital_id=hospital_id,
            hospital_name=hospital_name,
            hospital_location=hospital_location,
            hospital_name_normalized=norm_name,
            hospital_location_normalized=norm_location,
            certificate_filename=stored_filename,
            certificate_hash=cert_hash,
            status='pending',
        )
        db.session.add(profile)
        db.session.commit()

        return jsonify({
            'success': True,
            'hospital_id': hospital_id,
            'message': f'Hospital registered! Your Hospital ID is {hospital_id}. Save it for Sign In once approved by the admin.',
        }), 201

    except Exception as e:
        db.session.rollback()
        print(f'[ERROR] staff_register failed: {e}')
        return jsonify({'success': False, 'message': 'Staff registration failed.'}), 500


@staff_bp.route('/api/staff/login', methods=['POST'])
def staff_login():
    """Sign in hospital staff using Hospital ID, Hospital Name, and Hospital Location (no certificate upload)."""
    ip_addr = get_client_ip()
    if is_rate_limited(ip_addr):
        return jsonify({
            'success': False,
            'message': 'Too many failed login attempts. Please try again in 15 minutes.',
        }), 429

    try:
        if request.is_json:
            data = request.get_json(silent=True) or {}
            hospital_id_raw = data.get('hospital_id') or ''
            hospital_name = (data.get('hospital_name') or '').strip()
            hospital_location = (data.get('hospital_location') or '').strip()
        else:
            hospital_id_raw = request.form.get('hospital_id') or ''
            hospital_name = (request.form.get('hospital_name') or '').strip()
            hospital_location = (request.form.get('hospital_location') or '').strip()

        hospital_id = normalize_hospital_id(hospital_id_raw)
        norm_name = normalize_text(hospital_name)
        norm_location = normalize_text(hospital_location)

        if not hospital_id or not norm_name or not norm_location:
            record_failed_attempt(ip_addr)
            return jsonify({
                'success': False,
                'message': 'Details do not match any approved staff account.',
            }), 401

        profile = StaffProfile.query.filter_by(
            hospital_id=hospital_id,
            hospital_name_normalized=norm_name,
            hospital_location_normalized=norm_location,
        ).first()

        if not profile:
            record_failed_attempt(ip_addr)
            return jsonify({
                'success': False,
                'message': 'Details do not match any approved staff account.',
            }), 401

        if profile.status == 'pending':
            return jsonify({
                'success': False,
                'message': 'Your registration is awaiting verification by the hospital admin.',
            }), 403

        if profile.status == 'rejected':
            reason = profile.rejection_reason or 'No reason provided.'
            return jsonify({
                'success': False,
                'message': f'Your registration was rejected. Reason: {reason}',
            }), 403

        if profile.status != 'approved' or not profile.user or profile.user.role != 'staff':
            record_failed_attempt(ip_addr)
            return jsonify({
                'success': False,
                'message': 'Details do not match any approved staff account.',
            }), 401

        # Approved staff login succeeded; set short-lived 8-hour session
        clear_failed_attempts(ip_addr)
        session.clear()
        session['user_id'] = profile.user.id
        session['username'] = profile.user.username
        session['role'] = 'staff'
        session['hospital_id'] = profile.hospital_id
        session['staff_expires_at'] = int(time.time()) + STAFF_SESSION_DURATION_SECONDS
        session.permanent = False

        return jsonify({
            'success': True,
            'hospital_id': profile.hospital_id,
            'message': 'Staff portal authentication verified.',
            'redirect': '/staff/dashboard',
        })
    except Exception as e:
        print(f'[ERROR] staff_login failed: {e}')
        return jsonify({
            'success': False,
            'message': 'Authentication failed. Please try again.',
        }), 500


# ============ STAFF PORTAL PAGES & MANAGEMENT APIs ============

def get_or_link_staff_hospital(staff_profile):
    """Resolve the Hospital record belonging to the logged-in staff profile."""
    from sqlalchemy import func
    from appointments import Hospital, HospitalDepartment

    hospital = Hospital.query.filter(
        func.lower(Hospital.name) == staff_profile.hospital_name_normalized
    ).first()

    if not hospital:
        hospital = Hospital(
            name=staff_profile.hospital_name,
            address=staff_profile.hospital_location,
            city=staff_profile.hospital_location,
            latitude=17.4126,
            longitude=78.4398,
            phone='',
            is_active=True,
        )
        db.session.add(hospital)
        db.session.flush()
        db.session.add(HospitalDepartment(
            hospital_id=hospital.id,
            department='General Medicine',
            opd_days='Mon,Tue,Wed,Thu,Fri,Sat',
            opd_start_time='09:00',
            opd_end_time='17:00',
            slot_duration_minutes=30,
            max_per_slot=3,
        ))
        db.session.commit()

    return hospital


@staff_bp.route('/staff/dashboard')
@role_required('staff')
def staff_dashboard():
    from appointments import DEPARTMENTS
    user = User.query.get(session['user_id'])
    profile = StaffProfile.query.filter_by(user_id=user.id).first()
    hospital = get_or_link_staff_hospital(profile) if profile else None
    return render_template(
        'staff_dashboard.html',
        staff_profile=profile,
        hospital=hospital,
        all_departments=DEPARTMENTS,
    )


@staff_bp.route('/api/staff/appointments', methods=['GET'])
@role_required('staff')
def staff_list_appointments():
    """Return patient OP appointment requests/bookings for this hospital."""
    from datetime import date as date_cls
    from sqlalchemy import func
    from appointments import Appointment, format_time_label

    try:
        profile = StaffProfile.query.filter_by(user_id=session['user_id']).first()
        if not profile:
            return jsonify({'success': False, 'message': 'Staff profile not found'}), 404

        hospital = get_or_link_staff_hospital(profile)
        dept_filter = (request.args.get('department') or '').strip()
        date_filter = (request.args.get('date') or '').strip()
        status_filter = (request.args.get('status') or '').strip()

        query = Appointment.query.filter(Appointment.hospital_id == hospital.id)
        if dept_filter and dept_filter.lower() != 'all':
            query = query.filter(func.lower(Appointment.department) == dept_filter.lower())
        if date_filter:
            try:
                parsed_date = datetime.strptime(date_filter, '%Y-%m-%d').date()
                query = query.filter(Appointment.date == parsed_date)
            except ValueError:
                return jsonify({'success': False, 'message': 'Invalid date filter'}), 400
        if status_filter and status_filter.lower() != 'all':
            query = query.filter(func.lower(Appointment.status) == status_filter.lower())

        appts = query.order_by(Appointment.date.asc(), Appointment.time_slot.asc()).all()
        today = date_cls.today()
        now_hhmm = datetime.now().strftime('%H:%M')

        results = []
        for appt in appts:
            patient = appt.user
            is_upcoming = (
                appt.status in ('Pending', 'Confirmed')
                and (appt.date > today or (appt.date == today and appt.time_slot >= now_hhmm))
            )
            results.append({
                'id': appt.id,
                'patient_name': (patient.full_name or patient.username) if patient else 'Unknown Patient',
                'patient_email': patient.email if patient else '',
                'patient_phone': (patient.phone or '') if patient else '',
                'department': appt.department or '',
                'date': appt.date.isoformat(),
                'time_slot': appt.time_slot,
                'time_label': format_time_label(appt.time_slot),
                'status': appt.status,
                'is_upcoming': is_upcoming,
                'created_at': appt.created_at.isoformat() if appt.created_at else None,
            })

        return jsonify({
            'success': True,
            'hospital_name': hospital.name,
            'appointments': results,
        })
    except Exception as e:
        print(f'[ERROR] staff_list_appointments failed: {e}')
        return jsonify({'success': False, 'message': 'Failed to load hospital appointments'}), 500


@staff_bp.route('/api/staff/appointments/<int:appointment_id>/status', methods=['PATCH'])
@role_required('staff')
def staff_update_appointment_status(appointment_id):
    """Allow hospital staff to Confirm/Approve, Reject, Complete, or Cancel an appointment."""
    from appointments import Appointment

    try:
        profile = StaffProfile.query.filter_by(user_id=session['user_id']).first()
        if not profile:
            return jsonify({'success': False, 'message': 'Staff profile not found'}), 404

        hospital = get_or_link_staff_hospital(profile)
        appt = Appointment.query.filter_by(id=appointment_id, hospital_id=hospital.id).first()
        if not appt:
            return jsonify({'success': False, 'message': 'Appointment not found for this hospital'}), 404

        data = request.get_json(silent=True) or {}
        raw_status = (data.get('status') or '').strip().capitalize()
        if raw_status == 'Approved':
            new_status = 'Confirmed'
        else:
            new_status = raw_status

        if new_status not in ('Pending', 'Confirmed', 'Rejected', 'Completed', 'Cancelled'):
            return jsonify({'success': False, 'message': 'Invalid status value'}), 400

        reason = (data.get('reason') or '').strip() or None
        prev_status = appt.status
        appt.status = new_status
        db.session.commit()

        # Dispatch email notifications after DB commit (only on meaningful status change)
        try:
            patient = User.query.get(appt.user_id)
            dept_label = appt.department or (appt.doctor.specialization if appt.doctor else 'General Consultation')
            if new_status == 'Confirmed' and prev_status != 'Confirmed':
                notify_appointment_approved(
                    user=patient,
                    hospital=hospital,
                    department=dept_label,
                    appointment=appt,
                    doctor=appt.doctor,
                    async_mode=True,
                )
            elif new_status == 'Rejected' and prev_status != 'Rejected':
                notify_appointment_rejected(
                    user=patient,
                    hospital=hospital,
                    department=dept_label,
                    appointment=appt,
                    reason=reason,
                    async_mode=True,
                )
            elif new_status == 'Cancelled' and prev_status != 'Cancelled':
                notify_appointment_cancelled(
                    user=patient,
                    hospital=hospital,
                    department=dept_label,
                    appointment=appt,
                    cancelled_by='Hospital Staff',
                    async_mode=True,
                )
        except Exception as notify_err:
            print(f'[WARN] Staff status notification skipped/failed: {notify_err}')

        return jsonify({
            'success': True,
            'message': f'Appointment #{appt.id} updated to {new_status}.',
            'status': new_status,
        })
    except Exception as e:
        db.session.rollback()
        print(f'[ERROR] staff_update_appointment_status failed: {e}')
        return jsonify({'success': False, 'message': 'Failed to update appointment status'}), 500


@staff_bp.route('/api/staff/appointments/<int:appointment_id>/assign-doctor', methods=['PATCH'])
@role_required('staff')
def staff_assign_doctor(appointment_id):
    """Assign an active doctor to a hospital appointment and notify the patient via Gmail SMTP."""
    from appointments import Appointment, Doctor

    try:
        profile = StaffProfile.query.filter_by(user_id=session['user_id']).first()
        if not profile:
            return jsonify({'success': False, 'message': 'Staff profile not found'}), 404

        hospital = get_or_link_staff_hospital(profile)
        appt = Appointment.query.filter_by(id=appointment_id, hospital_id=hospital.id).first()
        if not appt:
            return jsonify({'success': False, 'message': 'Appointment not found for this hospital'}), 404

        data = request.get_json(silent=True) or {}
        doctor_id_raw = data.get('doctor_id')
        try:
            doctor_id = int(doctor_id_raw)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'message': 'Valid doctor_id is required'}), 400

        doctor = Doctor.query.filter_by(id=doctor_id, is_active=True).first()
        if not doctor:
            return jsonify({'success': False, 'message': 'Active doctor not found'}), 404

        appt.doctor_id = doctor.id
        db.session.commit()

        try:
            patient = User.query.get(appt.user_id)
            dept_label = appt.department or doctor.specialization or 'General Consultation'
            notify_doctor_assigned(
                user=patient,
                hospital=hospital,
                department=dept_label,
                appointment=appt,
                doctor=doctor,
                async_mode=True,
            )
        except Exception as notify_err:
            print(f'[WARN] Doctor assignment notification skipped/failed: {notify_err}')

        return jsonify({
            'success': True,
            'message': f'Assigned {doctor.name} to appointment #{appt.id}.',
            'appointment': appt.to_dict(),
        })
    except Exception as e:
        db.session.rollback()
        print(f'[ERROR] staff_assign_doctor failed: {e}')
        return jsonify({'success': False, 'message': 'Failed to assign doctor'}), 500


@staff_bp.route('/api/staff/departments', methods=['GET', 'PUT'])
@role_required('staff')
def staff_departments():
    """List or configure OPD departments & timings for this hospital."""
    from sqlalchemy import func
    from appointments import DEPARTMENTS, HospitalDepartment

    profile = StaffProfile.query.filter_by(user_id=session['user_id']).first()
    if not profile:
        return jsonify({'success': False, 'message': 'Staff profile not found'}), 404

    hospital = get_or_link_staff_hospital(profile)

    if request.method == 'GET':
        rows = (
            HospitalDepartment.query
            .filter_by(hospital_id=hospital.id)
            .order_by(HospitalDepartment.department.asc())
            .all()
        )
        return jsonify({
            'success': True,
            'departments': [r.to_dict() for r in rows],
            'all_departments': DEPARTMENTS,
        })

    try:
        data = request.get_json(silent=True) or {}
        department = (data.get('department') or '').strip()
        if department not in DEPARTMENTS:
            return jsonify({'success': False, 'message': 'Invalid department selection'}), 400

        opd_days = (data.get('opd_days') or 'Mon,Tue,Wed,Thu,Fri,Sat').strip()
        opd_start_time = (data.get('opd_start_time') or '09:00').strip()
        opd_end_time = (data.get('opd_end_time') or '17:00').strip()
        slot_duration = int(data.get('slot_duration_minutes') or 30)
        max_per_slot = int(data.get('max_per_slot') or 3)

        # Validate HH:MM times
        start_dt = datetime.strptime(opd_start_time, '%H:%M')
        end_dt = datetime.strptime(opd_end_time, '%H:%M')
        if end_dt <= start_dt:
            return jsonify({'success': False, 'message': 'OPD end time must be after start time'}), 400
        if slot_duration < 10 or slot_duration > 120:
            return jsonify({'success': False, 'message': 'Slot duration must be between 10 and 120 minutes'}), 400
        if max_per_slot < 1 or max_per_slot > 50:
            return jsonify({'success': False, 'message': 'Max bookings per slot must be between 1 and 50'}), 400

        dept_cfg = HospitalDepartment.query.filter(
            HospitalDepartment.hospital_id == hospital.id,
            func.lower(HospitalDepartment.department) == department.lower(),
        ).first()

        if dept_cfg:
            dept_cfg.opd_days = opd_days
            dept_cfg.opd_start_time = opd_start_time
            dept_cfg.opd_end_time = opd_end_time
            dept_cfg.slot_duration_minutes = slot_duration
            dept_cfg.max_per_slot = max_per_slot
        else:
            dept_cfg = HospitalDepartment(
                hospital_id=hospital.id,
                department=department,
                opd_days=opd_days,
                opd_start_time=opd_start_time,
                opd_end_time=opd_end_time,
                slot_duration_minutes=slot_duration,
                max_per_slot=max_per_slot,
            )
            db.session.add(dept_cfg)

        db.session.commit()
        return jsonify({
            'success': True,
            'message': f'Saved OPD schedule for {department}.',
            'department': dept_cfg.to_dict(),
        })
    except ValueError:
        return jsonify({'success': False, 'message': 'Invalid time or numeric format'}), 400
    except Exception as e:
        db.session.rollback()
        print(f'[ERROR] staff_departments PUT failed: {e}')
        return jsonify({'success': False, 'message': 'Failed to save department schedule'}), 500


@staff_bp.route('/api/staff/slots', methods=['GET'])
@role_required('staff')
def staff_get_slots():
    """Return all OPD slots for a department and date so staff can enable/disable booking slots."""
    from datetime import date as date_cls
    from sqlalchemy import func
    from appointments import (
        Appointment,
        HospitalDepartment,
        HospitalSlotAvailability,
        format_time_label,
        generate_slots_from_window,
        is_day_allowed,
    )

    try:
        profile = StaffProfile.query.filter_by(user_id=session['user_id']).first()
        if not profile:
            return jsonify({'success': False, 'message': 'Staff profile not found'}), 404

        hospital = get_or_link_staff_hospital(profile)
        department = (request.args.get('department') or '').strip()
        date_str = (request.args.get('date') or '').strip()

        if not department or not date_str:
            return jsonify({'success': False, 'message': 'department and date are required'}), 400

        try:
            target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            return jsonify({'success': False, 'message': 'Invalid date format (expected YYYY-MM-DD)'}), 400

        dept_cfg = HospitalDepartment.query.filter(
            HospitalDepartment.hospital_id == hospital.id,
            func.lower(HospitalDepartment.department) == department.lower(),
        ).first()
        if not dept_cfg:
            return jsonify({
                'success': True,
                'configured': False,
                'message': f'{department} is not yet configured for {hospital.name}. Save an OPD schedule below to enable slots.',
                'slots': [],
            })

        opd_open = is_day_allowed(dept_cfg.opd_days, target_date)
        all_slots = generate_slots_from_window(
            dept_cfg.opd_start_time,
            dept_cfg.opd_end_time,
            dept_cfg.slot_duration_minutes,
        )

        counts_rows = (
            db.session.query(Appointment.time_slot, func.count(Appointment.id))
            .filter(
                Appointment.hospital_id == hospital.id,
                func.lower(Appointment.department) == dept_cfg.department.lower(),
                Appointment.date == target_date,
                Appointment.status != 'Cancelled',
            )
            .group_by(Appointment.time_slot)
            .all()
        )
        booked_counts = {slot: cnt for slot, cnt in counts_rows}

        override_rows = HospitalSlotAvailability.query.filter(
            HospitalSlotAvailability.hospital_id == hospital.id,
            func.lower(HospitalSlotAvailability.department) == dept_cfg.department.lower(),
            HospitalSlotAvailability.date == target_date,
        ).all()
        overrides = {row.time_slot: row.is_available for row in override_rows}

        today = date_cls.today()
        now_hhmm = datetime.now().strftime('%H:%M')
        is_past_date = target_date < today

        slot_items = []
        for slot in all_slots:
            is_past = is_past_date or (target_date == today and slot <= now_hhmm)
            is_avail = False if is_past else overrides.get(slot, True)
            slot_items.append({
                'time': slot,
                'label': format_time_label(slot),
                'is_available': is_avail,
                'booked_count': booked_counts.get(slot, 0),
                'max_per_slot': dept_cfg.max_per_slot,
                'past': is_past,
            })

        return jsonify({
            'success': True,
            'configured': True,
            'opd_open': opd_open,
            'department_config': dept_cfg.to_dict(),
            'date': date_str,
            'slots': slot_items,
        })
    except Exception as e:
        print(f'[ERROR] staff_get_slots failed: {e}')
        return jsonify({'success': False, 'message': 'Failed to load staff time slots'}), 500


@staff_bp.route('/api/staff/slots/availability', methods=['POST'])
@role_required('staff')
def staff_set_slot_availability():
    """Allow hospital staff to enable or disable specific booking slots for a department and date."""
    from sqlalchemy import func
    from appointments import (
        HospitalDepartment,
        HospitalSlotAvailability,
        generate_slots_from_window,
    )

    try:
        profile = StaffProfile.query.filter_by(user_id=session['user_id']).first()
        if not profile:
            return jsonify({'success': False, 'message': 'Staff profile not found'}), 404

        hospital = get_or_link_staff_hospital(profile)
        data = request.get_json(silent=True) or {}
        department = (data.get('department') or '').strip()
        date_str = (data.get('date') or '').strip()

        if not department or not date_str:
            return jsonify({'success': False, 'message': 'department and date are required'}), 400

        try:
            target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            return jsonify({'success': False, 'message': 'Invalid date format (expected YYYY-MM-DD)'}), 400

        from datetime import date as date_cls
        today = date_cls.today()
        now_hhmm = datetime.now().strftime('%H:%M')
        if target_date < today:
            return jsonify({'success': False, 'message': 'Cannot modify slots for past dates'}), 400

        dept_cfg = HospitalDepartment.query.filter(
            HospitalDepartment.hospital_id == hospital.id,
            func.lower(HospitalDepartment.department) == department.lower(),
        ).first()
        if not dept_cfg:
            return jsonify({'success': False, 'message': 'Department not configured for this hospital'}), 404

        valid_slots = set(generate_slots_from_window(
            dept_cfg.opd_start_time,
            dept_cfg.opd_end_time,
            dept_cfg.slot_duration_minutes,
        ))

        updates = data.get('slots')
        is_single_toggle = False
        if updates is None and data.get('time_slot') is not None:
            is_single_toggle = True
            updates = [{
                'time_slot': data.get('time_slot'),
                'is_available': bool(data.get('is_available', True)),
            }]

        if not isinstance(updates, list) or len(updates) == 0:
            return jsonify({'success': False, 'message': 'No slot updates provided'}), 400

        updated_count = 0
        for item in updates:
            slot_time = (item.get('time_slot') or '').strip()
            if slot_time not in valid_slots:
                continue
            is_avail = bool(item.get('is_available', True))
            if target_date == today and slot_time <= now_hhmm:
                if is_single_toggle:
                    return jsonify({
                        'success': False,
                        'message': 'Time slots that have already passed are automatically blocked.',
                    }), 400
                continue

            existing = HospitalSlotAvailability.query.filter(
                HospitalSlotAvailability.hospital_id == hospital.id,
                func.lower(HospitalSlotAvailability.department) == dept_cfg.department.lower(),
                HospitalSlotAvailability.date == target_date,
                HospitalSlotAvailability.time_slot == slot_time,
            ).first()

            if existing:
                existing.is_available = is_avail
                existing.updated_by = session['user_id']
                existing.updated_at = datetime.utcnow()
            else:
                db.session.add(HospitalSlotAvailability(
                    hospital_id=hospital.id,
                    department=dept_cfg.department,
                    date=target_date,
                    time_slot=slot_time,
                    is_available=is_avail,
                    updated_by=session['user_id'],
                ))
            updated_count += 1

        if updated_count == 0:
            return jsonify({
                'success': False,
                'message': 'No upcoming slots remain on this date to update.',
            }), 400

        db.session.commit()
        return jsonify({
            'success': True,
            'message': 'Booking slot availability updated.',
        })
    except Exception as e:
        db.session.rollback()
        print(f'[ERROR] staff_set_slot_availability failed: {e}')
        return jsonify({'success': False, 'message': 'Failed to update slot availability'}), 500


# ============ SUPER ADMIN VERIFICATION & MANAGEMENT PORTAL ============

@staff_bp.route('/api/admin/login', methods=['POST'])
def super_admin_login():
    """Authenticate a Super Admin / Admin account strictly into the Super Admin Portal."""
    from werkzeug.security import check_password_hash

    try:
        data = request.get_json(silent=True) or {}
        username = (data.get('username') or '').strip()
        password = data.get('password') or ''
        if not username or not password:
            return jsonify({'success': False, 'message': 'Username and password are required.'}), 400

        user = User.query.filter_by(username=username).first()
        if not user or not check_password_hash(user.password_hash, password):
            return jsonify({'success': False, 'message': 'Invalid admin credentials.'}), 401

        role = getattr(user, 'role', 'patient') or 'patient'
        if role not in ('admin', 'super_admin'):
            return jsonify({'success': False, 'message': 'This account does not have Super Admin privileges.'}), 403

        session.clear()
        session['user_id'] = user.id
        session['username'] = user.username
        session['role'] = role
        session.permanent = True

        return jsonify({
            'success': True,
            'message': 'Super Admin verified. Redirecting to portal...',
            'redirect': '/super-admin',
        })
    except Exception as e:
        print(f'[ERROR] super_admin_login failed: {e}')
        return jsonify({'success': False, 'message': 'Super Admin sign-in failed.'}), 500


@staff_bp.route('/super-admin')
@staff_bp.route('/admin/staff-verification')
@role_required('admin')
def admin_staff_verification_page():
    admin_user = User.query.get(session['user_id'])
    return render_template(
        'admin_staff_verification.html',
        admin_name=admin_user.full_name or admin_user.username,
    )


@staff_bp.route('/api/admin/staff-registrations', methods=['GET'])
@role_required('admin')
def list_staff_registrations():
    try:
        status_filter = (request.args.get('status') or '').strip().lower()
        search_q = (request.args.get('q') or '').strip().lower()

        status_order = db.case(
            (StaffProfile.status == 'pending', 0),
            (StaffProfile.status == 'approved', 1),
            else_=2,
        )
        all_rows = (
            StaffProfile.query
            .order_by(status_order, StaffProfile.created_at.desc())
            .all()
        )

        counts = {
            'total': len(all_rows),
            'pending': sum(1 for r in all_rows if r.status == 'pending'),
            'approved': sum(1 for r in all_rows if r.status == 'approved'),
            'rejected': sum(1 for r in all_rows if r.status == 'rejected'),
        }

        cert_dir = get_certificates_dir()
        results = []
        for r in all_rows:
            if status_filter and status_filter != 'all' and r.status != status_filter:
                continue
            if search_q:
                hay = f"{r.hospital_id} {r.hospital_name} {r.hospital_location}".lower()
                if search_q not in hay:
                    continue
            item = r.to_dict()
            ext = r.certificate_filename.rsplit('.', 1)[-1].lower() if '.' in (r.certificate_filename or '') else ''
            cert_path = os.path.join(cert_dir, r.certificate_filename or '')
            item['certificate_ext'] = ext
            item['has_certificate'] = bool(r.certificate_filename and os.path.isfile(cert_path))
            item['certificate_url'] = f'/admin/staff-certificates/{r.id}'
            results.append(item)

        return jsonify({
            'success': True,
            'counts': counts,
            'registrations': results,
        })
    except Exception as e:
        print(f'[ERROR] list_staff_registrations failed: {e}')
        return jsonify({'success': False, 'message': 'Failed to load staff registrations'}), 500


@staff_bp.route('/admin/staff-certificates/<int:profile_id>', methods=['GET'])
@role_required('admin')
def view_staff_certificate(profile_id):
    profile = StaffProfile.query.get_or_404(profile_id)
    cert_dir = get_certificates_dir()
    cert_path = os.path.join(cert_dir, profile.certificate_filename or '')
    if not profile.certificate_filename or not os.path.isfile(cert_path):
        return jsonify({'success': False, 'message': 'Certificate file not found on server.'}), 404

    ext = profile.certificate_filename.rsplit('.', 1)[-1].lower() if '.' in profile.certificate_filename else ''
    mime_map = {
        'pdf': 'application/pdf',
        'jpg': 'image/jpeg',
        'jpeg': 'image/jpeg',
        'png': 'image/png',
    }
    with open(cert_path, 'rb') as cert_file:
        cert_bytes = cert_file.read()
    return send_file(
        io.BytesIO(cert_bytes),
        mimetype=mime_map.get(ext, 'application/octet-stream'),
        as_attachment=False,
        download_name=profile.certificate_filename,
    )


@staff_bp.route('/api/admin/staff/<int:profile_id>/approve', methods=['POST'])
@role_required('admin')
def approve_staff_registration(profile_id):
    try:
        profile = StaffProfile.query.get(profile_id)
        if not profile:
            return jsonify({'success': False, 'message': 'Registration not found'}), 404

        profile.status = 'approved'
        profile.rejection_reason = None
        profile.reviewed_by = session['user_id']
        profile.reviewed_at = datetime.utcnow()
        db.session.commit()

        # Ensure a Hospital + default OPD record exists immediately for patients
        get_or_link_staff_hospital(profile)

        return jsonify({
            'success': True,
            'message': f'Approved hospital login {profile.hospital_id} for {profile.hospital_name} ({profile.hospital_location}).',
            'registration': profile.to_dict(),
        })
    except Exception as e:
        db.session.rollback()
        print(f'[ERROR] approve_staff_registration failed: {e}')
        return jsonify({'success': False, 'message': 'Failed to approve registration'}), 500


@staff_bp.route('/api/admin/staff/<int:profile_id>/reject', methods=['POST'])
@role_required('admin')
def reject_staff_registration(profile_id):
    try:
        profile = StaffProfile.query.get(profile_id)
        if not profile:
            return jsonify({'success': False, 'message': 'Registration not found'}), 404

        data = request.get_json(silent=True) or {}
        reason = (data.get('reason') or '').strip()
        if not reason:
            return jsonify({'success': False, 'message': 'Rejection reason is required.'}), 400

        profile.status = 'rejected'
        profile.rejection_reason = reason
        profile.reviewed_by = session['user_id']
        profile.reviewed_at = datetime.utcnow()
        db.session.commit()

        return jsonify({
            'success': True,
            'message': f'Rejected hospital login {profile.hospital_id} for {profile.hospital_name}.',
            'registration': profile.to_dict(),
        })
    except Exception as e:
        db.session.rollback()
        print(f'[ERROR] reject_staff_registration failed: {e}')
        return jsonify({'success': False, 'message': 'Failed to reject registration'}), 500


@staff_bp.route('/api/admin/staff/<int:profile_id>', methods=['DELETE'])
@role_required('admin')
def delete_staff_registration(profile_id):
    """Delete a hospital login, its stored certificate file, and clean up/deactivate its unbooked Hospital record."""
    from appointments import Appointment, Hospital, HospitalSlotAvailability

    try:
        profile = StaffProfile.query.get(profile_id)
        if not profile:
            return jsonify({'success': False, 'message': 'Hospital login not found'}), 404

        hosp_id_code = profile.hospital_id
        hosp_name = profile.hospital_name
        cert_filename = profile.certificate_filename
        linked_user = User.query.get(profile.user_id)

        # Clean up slot override FK references & delete/deactivate linked Hospital safely
        matched_hospital = Hospital.query.filter(
            db.func.lower(db.func.trim(Hospital.name)) == (profile.hospital_name or '').strip().lower()
        ).first()

        if linked_user:
            HospitalSlotAvailability.query.filter_by(updated_by=linked_user.id).update(
                {'updated_by': None},
                synchronize_session=False,
            )

        if matched_hospital:
            # Only act on this Hospital if no OTHER staff profile points to the same hospital name
            other_staff = StaffProfile.query.filter(
                StaffProfile.id != profile.id,
                StaffProfile.hospital_name_normalized == profile.hospital_name_normalized,
            ).first()
            if not other_staff:
                has_appts = Appointment.query.filter_by(hospital_id=matched_hospital.id).first() is not None
                if has_appts:
                    matched_hospital.is_active = False
                else:
                    HospitalSlotAvailability.query.filter_by(hospital_id=matched_hospital.id).delete(
                        synchronize_session=False
                    )
                    db.session.delete(matched_hospital)

        db.session.delete(profile)
        if linked_user and getattr(linked_user, 'role', '') == 'staff':
            db.session.delete(linked_user)

        db.session.commit()

        # Remove stored certificate file cleanly after DB commit
        if cert_filename:
            cert_path = os.path.join(get_certificates_dir(), cert_filename)
            if os.path.isfile(cert_path):
                try:
                    os.remove(cert_path)
                except OSError as file_err:
                    print(f'[WARN] Could not remove certificate file {cert_filename}: {file_err}')

        return jsonify({
            'success': True,
            'message': f'Deleted hospital login {hosp_id_code} ({hosp_name}) and removed its certificate.',
        })
    except Exception as e:
        db.session.rollback()
        print(f'[ERROR] delete_staff_registration failed: {e}')
        return jsonify({'success': False, 'message': 'Failed to delete hospital login'}), 500
