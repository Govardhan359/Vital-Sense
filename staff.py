# ============================================
# VITAL SENSE - STAFF & ADMIN AUTH BLUEPRINT
# File: staff.py
# ============================================

import hashlib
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
    send_from_directory,
    session,
)
from werkzeug.security import generate_password_hash
from werkzeug.utils import secure_filename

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
    '/api/emergency-contacts',
    '/api/profile',
    '/api/notifications/settings',
    '/api/export/pdf',
    '/api/analytics/',
    '/api/reminders/',
    '/api/chat',
    '/api/appointments/',
)


# ============ DATABASE MODEL ============

class StaffProfile(db.Model):
    __tablename__ = 'staff_profiles'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, unique=True)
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

    elif role == 'admin':
        if path == '/auth.html':
            return redirect('/admin/staff-verification')

    return None


# ============ HELPERS & DECORATORS ============

def normalize_text(value):
    """Trim, lowercase, and collapse repeated whitespace."""
    return re.sub(r'\s+', ' ', (value or '').strip()).lower()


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
    if role == 'admin':
        return '/admin/staff-verification'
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

            if user_role not in allowed_roles:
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
            'message': 'Staff registration submitted! Your account is awaiting verification by the hospital admin.',
        }), 201

    except Exception as e:
        db.session.rollback()
        print(f'[ERROR] staff_register failed: {e}')
        return jsonify({'success': False, 'message': 'Staff registration failed.'}), 500


@staff_bp.route('/api/staff/login', methods=['POST'])
def staff_login():
    ip_addr = get_client_ip()
    if is_rate_limited(ip_addr):
        return jsonify({
            'success': False,
            'message': 'Too many failed login attempts. Please try again in 15 minutes.',
        }), 429

    try:
        hospital_name = (request.form.get('hospital_name') or '').strip()
        hospital_location = (request.form.get('hospital_location') or '').strip()
        cert_file = request.files.get('certificate')

        if not hospital_name or not hospital_location or not cert_file or not cert_file.filename:
            record_failed_attempt(ip_addr)
            return jsonify({
                'success': False,
                'message': 'Details do not match any approved staff account.',
            }), 401

        _, _, cert_hash, err = validate_and_read_certificate(cert_file)
        if err:
            record_failed_attempt(ip_addr)
            return jsonify({
                'success': False,
                'message': 'Details do not match any approved staff account.',
            }), 401

        norm_name = normalize_text(hospital_name)
        norm_location = normalize_text(hospital_location)

        profile = StaffProfile.query.filter_by(
            hospital_name_normalized=norm_name,
            hospital_location_normalized=norm_location,
            certificate_hash=cert_hash,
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
        session['staff_expires_at'] = int(time.time()) + STAFF_SESSION_DURATION_SECONDS
        session.permanent = False

        return jsonify({
            'success': True,
            'message': 'Staff portal authentication verified.',
            'redirect': '/staff/dashboard',
        })
    except Exception as e:
        print(f'[ERROR] staff_login failed: {e}')
        return jsonify({
            'success': False,
            'message': 'Authentication failed. Please try again.',
        }), 500


# ============ STAFF PORTAL PAGES ============

@staff_bp.route('/staff/dashboard')
@role_required('staff')
def staff_dashboard():
    user = User.query.get(session['user_id'])
    profile = StaffProfile.query.filter_by(user_id=user.id).first()
    return render_template('staff_dashboard.html', staff_profile=profile)


# ============ ADMIN VERIFICATION WORKFLOW ============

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
        status_order = db.case(
            (StaffProfile.status == 'pending', 0),
            (StaffProfile.status == 'approved', 1),
            else_=2,
        )
        rows = (
            StaffProfile.query
            .order_by(status_order, StaffProfile.created_at.desc())
            .all()
        )
        return jsonify({
            'success': True,
            'registrations': [r.to_dict() for r in rows],
        })
    except Exception as e:
        print(f'[ERROR] list_staff_registrations failed: {e}')
        return jsonify({'success': False, 'message': 'Failed to load staff registrations'}), 500


@staff_bp.route('/admin/staff-certificates/<int:profile_id>', methods=['GET'])
@role_required('admin')
def view_staff_certificate(profile_id):
    profile = StaffProfile.query.get_or_404(profile_id)
    cert_dir = get_certificates_dir()
    ext = profile.certificate_filename.rsplit('.', 1)[-1].lower()
    mime_map = {
        'pdf': 'application/pdf',
        'jpg': 'image/jpeg',
        'jpeg': 'image/jpeg',
        'png': 'image/png',
    }
    return send_from_directory(
        cert_dir,
        profile.certificate_filename,
        mimetype=mime_map.get(ext, 'application/octet-stream'),
        as_attachment=False,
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

        return jsonify({
            'success': True,
            'message': f'Approved staff account for {profile.hospital_name} ({profile.hospital_location}).',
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
            'message': f'Rejected registration for {profile.hospital_name}.',
            'registration': profile.to_dict(),
        })
    except Exception as e:
        db.session.rollback()
        print(f'[ERROR] reject_staff_registration failed: {e}')
        return jsonify({'success': False, 'message': 'Failed to reject registration'}), 500
