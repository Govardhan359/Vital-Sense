# ============================================
# VITAL SENSE - OP APPOINTMENTS BLUEPRINT
# File: appointments.py
# ============================================

import json
import math
import os
import sys
import threading
from datetime import datetime, date, timedelta

from flask import Blueprint, request, jsonify, session, render_template, redirect
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from email_service import (
    notify_appointment_booked,
    notify_appointment_cancelled,
    notify_appointment_rescheduled,
)

# Resolve the main app module safely whether started via run.py or app.py
_main = sys.modules.get('__main__')
if _main is not None and hasattr(_main, 'db') and hasattr(_main, 'User'):
    _app_module = _main
else:
    import app as _app_module

db = _app_module.db
User = _app_module.User
login_required = _app_module.login_required
send_email_async = _app_module.send_email_async
send_sms_async = _app_module.send_sms_async
send_telegram_alert_async = getattr(_app_module, 'send_telegram_alert_async', None)

appointments_bp = Blueprint('appointments', __name__)

DEPARTMENTS = [
    'General Medicine',
    'Cardiology',
    'Neurology',
    'Orthopedics',
    'Pediatrics',
    'Dermatology',
    'ENT',
    'Gynecology',
]

WEEKDAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

_booking_lock = threading.Lock()


# ============ DATABASE MODELS ============

class Doctor(db.Model):
    __tablename__ = 'doctors'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    specialization = db.Column(db.String(80), nullable=False)
    experience_years = db.Column(db.Integer, nullable=False, default=5)
    available_days = db.Column(db.String(120), nullable=False, default='Mon,Tue,Wed,Thu,Fri')
    start_time = db.Column(db.String(10), nullable=False, default='09:00')
    end_time = db.Column(db.String(10), nullable=False, default='17:00')
    slot_duration_minutes = db.Column(db.Integer, nullable=False, default=30)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    appointments = db.relationship('Appointment', backref='doctor', lazy=True)

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'specialization': self.specialization,
            'experience_years': self.experience_years,
            'available_days': self.available_days,
            'start_time': self.start_time,
            'end_time': self.end_time,
            'slot_duration_minutes': self.slot_duration_minutes,
            'is_active': self.is_active,
        }


class Hospital(db.Model):
    __tablename__ = 'hospitals'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), nullable=False)
    address = db.Column(db.String(255), nullable=False)
    city = db.Column(db.String(100), nullable=False)
    latitude = db.Column(db.Float, nullable=False)
    longitude = db.Column(db.Float, nullable=False)
    phone = db.Column(db.String(30))
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    departments = db.relationship(
        'HospitalDepartment',
        backref='hospital',
        lazy=True,
        cascade='all, delete-orphan',
    )
    appointments = db.relationship('Appointment', backref='hospital', lazy=True)

    def to_dict(self, distance_km=None):
        data = {
            'id': self.id,
            'name': self.name,
            'address': self.address,
            'city': self.city,
            'latitude': self.latitude,
            'longitude': self.longitude,
            'phone': self.phone or '',
            'is_active': self.is_active,
        }
        if distance_km is not None:
            data['distance_km'] = round(distance_km, 1)
        return data


class HospitalDepartment(db.Model):
    __tablename__ = 'hospital_departments'
    __table_args__ = (
        db.UniqueConstraint('hospital_id', 'department', name='uq_hospital_department'),
    )

    id = db.Column(db.Integer, primary_key=True)
    hospital_id = db.Column(db.Integer, db.ForeignKey('hospitals.id'), nullable=False)
    department = db.Column(db.String(80), nullable=False)
    opd_days = db.Column(db.String(120), nullable=False, default='Mon,Tue,Wed,Thu,Fri,Sat')
    opd_start_time = db.Column(db.String(10), nullable=False, default='09:00')
    opd_end_time = db.Column(db.String(10), nullable=False, default='17:00')
    slot_duration_minutes = db.Column(db.Integer, nullable=False, default=30)
    max_per_slot = db.Column(db.Integer, nullable=False, default=3)

    def to_dict(self):
        return {
            'id': self.id,
            'hospital_id': self.hospital_id,
            'department': self.department,
            'opd_days': self.opd_days,
            'opd_start_time': self.opd_start_time,
            'opd_end_time': self.opd_end_time,
            'slot_duration_minutes': self.slot_duration_minutes,
            'max_per_slot': self.max_per_slot,
        }


class HospitalSlotAvailability(db.Model):
    __tablename__ = 'hospital_slot_availability'
    __table_args__ = (
        db.UniqueConstraint(
            'hospital_id',
            'department',
            'date',
            'time_slot',
            name='uq_hosp_dept_date_slot_avail',
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    hospital_id = db.Column(db.Integer, db.ForeignKey('hospitals.id'), nullable=False)
    department = db.Column(db.String(80), nullable=False)
    date = db.Column(db.Date, nullable=False)
    time_slot = db.Column(db.String(10), nullable=False)
    is_available = db.Column(db.Boolean, nullable=False, default=True)
    updated_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow)


class Appointment(db.Model):
    __tablename__ = 'appointments'
    __table_args__ = (
        db.Index(
            'uq_user_hospital_dept_date_slot_active',
            'user_id',
            'hospital_id',
            'department',
            'date',
            'time_slot',
            unique=True,
            sqlite_where=db.text("status != 'Cancelled' AND hospital_id IS NOT NULL"),
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    hospital_id = db.Column(db.Integer, db.ForeignKey('hospitals.id'), nullable=True)
    department = db.Column(db.String(80), nullable=True)
    doctor_id = db.Column(db.Integer, db.ForeignKey('doctors.id'), nullable=True)
    date = db.Column(db.Date, nullable=False)
    time_slot = db.Column(db.String(10), nullable=False)
    reason = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), nullable=False, default='Pending')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('appointments', lazy=True))

    def to_dict(self):
        today = date.today()
        now_time = datetime.now().strftime('%H:%M')
        is_upcoming = (
            self.status in ('Pending', 'Confirmed')
            and (self.date > today or (self.date == today and self.time_slot >= now_time))
        )
        dept_label = self.department or (self.doctor.specialization if self.doctor else '')
        return {
            'id': self.id,
            'user_id': self.user_id,
            'hospital_id': self.hospital_id,
            'hospital_name': self.hospital.name if self.hospital else None,
            'hospital_address': self.hospital.address if self.hospital else None,
            'hospital_city': self.hospital.city if self.hospital else None,
            'doctor_id': self.doctor_id,
            'doctor_name': self.doctor.name if self.doctor else None,
            'department': dept_label,
            'date': self.date.isoformat(),
            'time_slot': self.time_slot,
            'time_label': format_time_label(self.time_slot),
            'reason': self.reason,
            'status': self.status,
            'can_cancel': is_upcoming,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


# ============ HELPER FUNCTIONS ============

def haversine_km(lat1, lng1, lat2, lng2):
    """Calculate straight-line great-circle distance in kilometers using math only."""
    earth_radius_km = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)

    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(d_lambda / 2.0) ** 2)
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return earth_radius_km * c


def format_time_label(hhmm):
    """Convert 24-hour HH:MM string to 12-hour display label."""
    try:
        return datetime.strptime(hhmm, '%H:%M').strftime('%I:%M %p')
    except Exception:
        return hhmm


def generate_slots_from_window(start_time, end_time, duration_minutes):
    """Generate list of HH:MM slot strings within an OPD window."""
    slots = []
    start_dt = datetime.strptime(start_time, '%H:%M')
    end_dt = datetime.strptime(end_time, '%H:%M')
    step = timedelta(minutes=duration_minutes or 30)

    current = start_dt
    while current + step <= end_dt:
        slots.append(current.strftime('%H:%M'))
        current += step
    return slots


def is_day_allowed(days_csv, target_date):
    """Check whether target_date weekday is present in a comma-separated day string."""
    day_abbr = WEEKDAY_NAMES[target_date.weekday()]
    allowed = [d.strip()[:3].lower() for d in (days_csv or '').split(',') if d.strip()]
    return day_abbr.lower() in allowed


def send_hospital_appointment_confirmation(user, hospital, department, appointment):
    """Send booking confirmation email to patient and alert to hospital via Gmail SMTP."""
    try:
        notify_appointment_booked(
            user=user,
            hospital=hospital,
            department=department,
            appointment=appointment,
            doctor=getattr(appointment, 'doctor', None),
            async_mode=True,
        )
    except Exception as e:
        print(f"[WARN] Appointment Gmail notification skipped/failed: {e}")


def seed_hospitals_from_json(json_path=None):
    """Load sample hospitals and departments from JSON only if both tables are empty."""
    if Hospital.query.first() is not None or HospitalDepartment.query.first() is not None:
        return 0

    if json_path is None:
        basedir = os.path.abspath(os.path.dirname(__file__))
        json_path = os.path.join(basedir, 'data', 'hospitals_seed.json')

    if not os.path.exists(json_path):
        raise FileNotFoundError(f'Seed JSON not found at {json_path}')

    with open(json_path, 'r', encoding='utf-8') as f:
        records = json.load(f)

    inserted = 0
    for item in records:
        hospital = Hospital(
            name=item['name'],
            address=item['address'],
            city=item['city'],
            latitude=float(item['latitude']),
            longitude=float(item['longitude']),
            phone=item.get('phone', ''),
            is_active=bool(item.get('is_active', True)),
        )
        db.session.add(hospital)
        db.session.flush()

        for dept_item in item.get('departments', []):
            dept_row = HospitalDepartment(
                hospital_id=hospital.id,
                department=dept_item['department'],
                opd_days=dept_item.get('opd_days', 'Mon,Tue,Wed,Thu,Fri,Sat'),
                opd_start_time=dept_item.get('opd_start_time', '09:00'),
                opd_end_time=dept_item.get('opd_end_time', '17:00'),
                slot_duration_minutes=int(dept_item.get('slot_duration_minutes', 30)),
                max_per_slot=int(dept_item.get('max_per_slot', 3)),
            )
            db.session.add(dept_row)

        inserted += 1

    db.session.commit()
    return inserted


def seed_doctors():
    """Populate sample doctors only if the doctors table is currently empty (kept for compatibility)."""
    if Doctor.query.first() is not None:
        return 0

    sample_doctors = [
        Doctor(
            name='Dr. Aarav Sharma',
            specialization='General Medicine',
            experience_years=12,
            available_days='Mon,Tue,Wed,Thu,Fri,Sat',
            start_time='09:00',
            end_time='17:00',
            slot_duration_minutes=30,
            is_active=True,
        ),
        Doctor(
            name='Dr. Priya Nair',
            specialization='General Medicine',
            experience_years=8,
            available_days='Mon,Tue,Wed,Thu,Fri',
            start_time='10:00',
            end_time='18:00',
            slot_duration_minutes=30,
            is_active=True,
        ),
        Doctor(
            name='Dr. Rajesh Verma',
            specialization='Cardiology',
            experience_years=16,
            available_days='Mon,Tue,Wed,Thu,Fri',
            start_time='09:00',
            end_time='16:00',
            slot_duration_minutes=30,
            is_active=True,
        ),
        Doctor(
            name='Dr. Elena Rostova',
            specialization='Cardiology',
            experience_years=11,
            available_days='Tue,Wed,Thu,Fri,Sat',
            start_time='10:00',
            end_time='17:00',
            slot_duration_minutes=30,
            is_active=True,
        ),
        Doctor(
            name='Dr. Vikram Malhotra',
            specialization='Neurology',
            experience_years=14,
            available_days='Mon,Tue,Wed,Thu,Fri',
            start_time='09:30',
            end_time='16:30',
            slot_duration_minutes=30,
            is_active=True,
        ),
        Doctor(
            name='Dr. Arjun Reddy',
            specialization='Orthopedics',
            experience_years=10,
            available_days='Mon,Tue,Wed,Thu,Fri,Sat',
            start_time='09:00',
            end_time='17:00',
            slot_duration_minutes=30,
            is_active=True,
        ),
        Doctor(
            name='Dr. Meera Iyer',
            specialization='Pediatrics',
            experience_years=9,
            available_days='Mon,Tue,Wed,Thu,Fri,Sat',
            start_time='09:00',
            end_time='15:00',
            slot_duration_minutes=20,
            is_active=True,
        ),
        Doctor(
            name='Dr. Ananya Kulkarni',
            specialization='Dermatology',
            experience_years=7,
            available_days='Tue,Wed,Thu,Fri,Sat',
            start_time='11:00',
            end_time='18:00',
            slot_duration_minutes=20,
            is_active=True,
        ),
        Doctor(
            name='Dr. Karthik Menon',
            specialization='ENT',
            experience_years=13,
            available_days='Mon,Tue,Wed,Thu,Fri',
            start_time='10:00',
            end_time='17:00',
            slot_duration_minutes=30,
            is_active=True,
        ),
        Doctor(
            name='Dr. Sneha Deshmukh',
            specialization='Gynecology',
            experience_years=15,
            available_days='Mon,Tue,Wed,Thu,Fri,Sat',
            start_time='09:00',
            end_time='16:00',
            slot_duration_minutes=30,
            is_active=True,
        ),
    ]

    db.session.add_all(sample_doctors)
    db.session.commit()
    return len(sample_doctors)


# ============ PAGE ROUTE ============

@appointments_bp.route('/appointments')
def appointments_page():
    if 'user_id' not in session:
        return redirect('/auth.html')

    user = User.query.get(session['user_id'])
    if not user:
        session.clear()
        return redirect('/auth.html')

    patient_name = user.full_name or user.username
    return render_template(
        'appointments.html',
        patient_name=patient_name,
        departments=DEPARTMENTS,
    )


# ============ API ENDPOINTS ============

@appointments_bp.route('/api/appointments/doctors', methods=['GET'])
@login_required
def get_doctors():
    """Kept intact for backward compatibility."""
    try:
        specialization = (request.args.get('specialization') or '').strip()
        query = Doctor.query.filter_by(is_active=True)
        if specialization and specialization.lower() != 'all':
            query = query.filter(func.lower(Doctor.specialization) == specialization.lower())

        doctors = query.order_by(Doctor.name.asc()).all()
        return jsonify({
            'success': True,
            'doctors': [doc.to_dict() for doc in doctors],
        })
    except Exception as e:
        print(f"[ERROR] get_doctors failed: {e}")
        return jsonify({'success': False, 'message': 'Failed to load doctors'}), 500


@appointments_bp.route('/api/appointments/hospitals', methods=['GET'])
@login_required
def get_hospitals():
    try:
        department = (request.args.get('department') or '').strip()
        lat_raw = (request.args.get('lat') or '').strip()
        lng_raw = (request.args.get('lng') or '').strip()

        if not department:
            return jsonify({'success': False, 'message': 'department parameter is required'}), 400

        user_lat = None
        user_lng = None
        if lat_raw or lng_raw:
            if not lat_raw or not lng_raw:
                return jsonify({'success': False, 'message': 'Both lat and lng must be provided together'}), 400
            try:
                user_lat = float(lat_raw)
                user_lng = float(lng_raw)
            except ValueError:
                return jsonify({'success': False, 'message': 'Invalid latitude or longitude value'}), 400

            if not (-90.0 <= user_lat <= 90.0) or not (-180.0 <= user_lng <= 180.0):
                return jsonify({'success': False, 'message': 'Coordinates out of valid range'}), 400

        rows = (
            db.session.query(Hospital, HospitalDepartment)
            .join(HospitalDepartment, Hospital.id == HospitalDepartment.hospital_id)
            .filter(
                Hospital.is_active.is_(True),
                func.lower(HospitalDepartment.department) == department.lower(),
            )
            .all()
        )

        results = []
        for hospital, dept_cfg in rows:
            dist = None
            if user_lat is not None and user_lng is not None:
                dist = haversine_km(user_lat, user_lng, hospital.latitude, hospital.longitude)

            item = hospital.to_dict(distance_km=dist)
            item['department'] = dept_cfg.department
            item['opd_days'] = dept_cfg.opd_days
            item['opd_start_time'] = dept_cfg.opd_start_time
            item['opd_end_time'] = dept_cfg.opd_end_time
            item['_sort_dist'] = dist
            results.append(item)

        if user_lat is not None and user_lng is not None:
            results.sort(key=lambda h: (h['_sort_dist'], h['name'].lower()))
        else:
            results.sort(key=lambda h: h['name'].lower())

        for item in results:
            item.pop('_sort_dist', None)

        return jsonify({
            'success': True,
            'has_location': user_lat is not None and user_lng is not None,
            'hospitals': results,
        })
    except Exception as e:
        print(f"[ERROR] get_hospitals failed: {e}")
        return jsonify({'success': False, 'message': 'Failed to load hospitals'}), 500


@appointments_bp.route('/api/appointments/slots', methods=['GET'])
@login_required
def get_slots():
    try:
        hospital_id_raw = (request.args.get('hospital_id') or '').strip()
        department = (request.args.get('department') or '').strip()
        date_str = (request.args.get('date') or '').strip()

        if not hospital_id_raw or not department or not date_str:
            return jsonify({
                'success': False,
                'message': 'hospital_id, department, and date are required',
            }), 400

        try:
            hospital_id = int(hospital_id_raw)
        except ValueError:
            return jsonify({'success': False, 'message': 'Invalid hospital_id'}), 400

        try:
            target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            return jsonify({'success': False, 'message': 'Invalid date format (expected YYYY-MM-DD)'}), 400

        today = date.today()
        if target_date < today:
            return jsonify({
                'success': True,
                'available': False,
                'message': 'No slots available for past dates.',
                'date': date_str,
                'slots': [],
            })

        hospital = Hospital.query.filter_by(id=hospital_id, is_active=True).first()
        if not hospital:
            return jsonify({'success': False, 'message': 'Hospital not found'}), 404

        dept_cfg = HospitalDepartment.query.filter(
            HospitalDepartment.hospital_id == hospital.id,
            func.lower(HospitalDepartment.department) == department.lower(),
        ).first()
        if not dept_cfg:
            return jsonify({'success': False, 'message': 'Selected hospital does not offer this department'}), 404

        if not is_day_allowed(dept_cfg.opd_days, target_date):
            day_name = target_date.strftime('%A')
            return jsonify({
                'success': True,
                'available': False,
                'message': f'{hospital.name} ({dept_cfg.department}) OPD is closed on {day_name}s ({dept_cfg.opd_days}).',
                'hospital': hospital.to_dict(),
                'department': dept_cfg.department,
                'date': date_str,
                'slots': [],
            })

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
        booked_counts = {slot: count for slot, count in counts_rows}

        user_booked_rows = Appointment.query.filter(
            Appointment.user_id == session['user_id'],
            Appointment.hospital_id == hospital.id,
            func.lower(Appointment.department) == dept_cfg.department.lower(),
            Appointment.date == target_date,
            Appointment.status != 'Cancelled',
        ).all()
        user_booked_slots = {row.time_slot for row in user_booked_rows}

        now_hhmm = datetime.now().strftime('%H:%M')
        is_today = (target_date == today)

        override_rows = HospitalSlotAvailability.query.filter(
            HospitalSlotAvailability.hospital_id == hospital.id,
            func.lower(HospitalSlotAvailability.department) == dept_cfg.department.lower(),
            HospitalSlotAvailability.date == target_date,
        ).all()
        staff_overrides = {row.time_slot: row.is_available for row in override_rows}

        slot_items = []
        for slot in all_slots:
            count = booked_counts.get(slot, 0)
            is_full = count >= dept_cfg.max_per_slot
            is_past = is_today and slot <= now_hhmm
            already_booked = slot in user_booked_slots
            staff_open = staff_overrides.get(slot, True)
            closed_by_staff = not staff_open
            slot_items.append({
                'time': slot,
                'label': format_time_label(slot),
                'available': (not is_full) and (not is_past) and (not already_booked) and staff_open,
                'full': is_full,
                'past': is_past,
                'already_booked': already_booked,
                'closed_by_staff': closed_by_staff,
                'booked_count': count,
                'max_per_slot': dept_cfg.max_per_slot,
            })

        return jsonify({
            'success': True,
            'available': True,
            'hospital': hospital.to_dict(),
            'department': dept_cfg.department,
            'date': date_str,
            'slots': slot_items,
        })
    except Exception as e:
        print(f"[ERROR] get_slots failed: {e}")
        return jsonify({'success': False, 'message': 'Failed to load time slots'}), 500


@appointments_bp.route('/api/appointments/book', methods=['POST'])
@login_required
def book_appointment():
    try:
        data = request.get_json(silent=True) or {}
        hospital_id_raw = data.get('hospital_id')
        department_raw = (data.get('department') or '').strip()
        date_str = (data.get('date') or '').strip()
        time_slot = (data.get('time_slot') or '').strip()

        if not hospital_id_raw or not department_raw or not date_str or not time_slot:
            return jsonify({
                'success': False,
                'message': 'Department, hospital, date, and time slot are required.',
            }), 400

        try:
            hospital_id = int(hospital_id_raw)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'message': 'Invalid hospital selection'}), 400

        try:
            appt_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            return jsonify({'success': False, 'message': 'Invalid date format (expected YYYY-MM-DD)'}), 400

        today = date.today()
        if appt_date < today:
            return jsonify({'success': False, 'message': 'Cannot book appointments in the past'}), 400

        if appt_date == today and time_slot <= datetime.now().strftime('%H:%M'):
            return jsonify({'success': False, 'message': 'Selected time slot has already passed'}), 400

        with _booking_lock:
            hospital = Hospital.query.filter_by(id=hospital_id, is_active=True).first()
            if not hospital:
                return jsonify({'success': False, 'message': 'Selected hospital not found'}), 404

            dept_cfg = HospitalDepartment.query.filter(
                HospitalDepartment.hospital_id == hospital.id,
                func.lower(HospitalDepartment.department) == department_raw.lower(),
            ).first()
            if not dept_cfg:
                return jsonify({'success': False, 'message': 'Selected hospital does not offer this department'}), 404

            if not is_day_allowed(dept_cfg.opd_days, appt_date):
                return jsonify({'success': False, 'message': 'Hospital OPD is closed on the selected date'}), 400

            valid_slots = generate_slots_from_window(
                dept_cfg.opd_start_time,
                dept_cfg.opd_end_time,
                dept_cfg.slot_duration_minutes,
            )
            if time_slot not in valid_slots:
                return jsonify({'success': False, 'message': 'Invalid time slot for this hospital department'}), 400

            slot_override = HospitalSlotAvailability.query.filter(
                HospitalSlotAvailability.hospital_id == hospital.id,
                func.lower(HospitalSlotAvailability.department) == dept_cfg.department.lower(),
                HospitalSlotAvailability.date == appt_date,
                HospitalSlotAvailability.time_slot == time_slot,
            ).first()
            if slot_override and not slot_override.is_available:
                return jsonify({
                    'success': False,
                    'message': 'This time slot has been marked unavailable by hospital staff. Please choose another slot.',
                }), 409

            # Prevent duplicate active booking by the same user for same hospital + department + date + time_slot
            existing_user_booking = Appointment.query.filter(
                Appointment.user_id == session['user_id'],
                Appointment.hospital_id == hospital.id,
                func.lower(Appointment.department) == dept_cfg.department.lower(),
                Appointment.date == appt_date,
                Appointment.time_slot == time_slot,
                Appointment.status != 'Cancelled',
            ).first()
            if existing_user_booking:
                return jsonify({
                    'success': False,
                    'message': 'You have already booked this hospital, department, date, and time slot.',
                }), 409

            # Enforce slot capacity inside the transaction
            active_count = Appointment.query.filter(
                Appointment.hospital_id == hospital.id,
                func.lower(Appointment.department) == dept_cfg.department.lower(),
                Appointment.date == appt_date,
                Appointment.time_slot == time_slot,
                Appointment.status != 'Cancelled',
            ).count()
            if active_count >= dept_cfg.max_per_slot:
                return jsonify({
                    'success': False,
                    'message': 'This time slot is full. Please choose another slot.',
                }), 409

            appointment = Appointment(
                user_id=session['user_id'],
                hospital_id=hospital.id,
                department=dept_cfg.department,
                doctor_id=None,
                date=appt_date,
                time_slot=time_slot,
                reason=None,
                status='Confirmed',
            )
            db.session.add(appointment)
            db.session.commit()

        user = User.query.get(session['user_id'])
        try:
            send_hospital_appointment_confirmation(user, hospital, dept_cfg.department, appointment)
        except Exception as notify_err:
            print(f"[WARN] Post-booking notification error: {notify_err}")

        time_label = format_time_label(time_slot)
        return jsonify({
            'success': True,
            'message': f'Appointment booked at {hospital.name} on {appt_date.isoformat()} at {time_label}',
            'appointment': appointment.to_dict(),
        }), 201

    except IntegrityError:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': 'You have already booked this hospital, department, date, and time slot.',
        }), 409
    except Exception as e:
        db.session.rollback()
        print(f"[ERROR] book_appointment failed: {e}")
        return jsonify({'success': False, 'message': 'Failed to book appointment'}), 500


@appointments_bp.route('/api/appointments/my', methods=['GET'])
@login_required
def my_appointments():
    try:
        appts = (
            Appointment.query
            .filter_by(user_id=session['user_id'])
            .order_by(Appointment.date.desc(), Appointment.time_slot.desc())
            .all()
        )
        return jsonify({
            'success': True,
            'appointments': [a.to_dict() for a in appts],
        })
    except Exception as e:
        print(f"[ERROR] my_appointments failed: {e}")
        return jsonify({'success': False, 'message': 'Failed to load appointments'}), 500


@appointments_bp.route('/api/appointments/<int:appointment_id>/cancel', methods=['PATCH'])
@login_required
def cancel_appointment(appointment_id):
    try:
        appointment = Appointment.query.filter_by(
            id=appointment_id,
            user_id=session['user_id'],
        ).first()

        if not appointment:
            return jsonify({'success': False, 'message': 'Appointment not found'}), 404

        if appointment.status == 'Cancelled':
            return jsonify({'success': False, 'message': 'Appointment is already cancelled'}), 400

        if appointment.status == 'Completed':
            return jsonify({'success': False, 'message': 'Completed appointments cannot be cancelled'}), 400

        appointment.status = 'Cancelled'
        db.session.commit()

        try:
            user = User.query.get(session['user_id'])
            dept_label = appointment.department or (appointment.doctor.specialization if appointment.doctor else 'General Consultation')
            notify_appointment_cancelled(
                user=user,
                hospital=appointment.hospital,
                department=dept_label,
                appointment=appointment,
                cancelled_by='Patient',
                async_mode=True,
            )
        except Exception as notify_err:
            print(f"[WARN] Post-cancellation notification error: {notify_err}")

        return jsonify({
            'success': True,
            'message': 'Appointment cancelled successfully.',
            'appointment': appointment.to_dict(),
        })
    except Exception as e:
        db.session.rollback()
        print(f"[ERROR] cancel_appointment failed: {e}")
        return jsonify({'success': False, 'message': 'Failed to cancel appointment'}), 500


@appointments_bp.route('/api/appointments/<int:appointment_id>/reschedule', methods=['PATCH'])
@login_required
def reschedule_appointment(appointment_id):
    """Allow a patient to reschedule an upcoming appointment and notify patient + hospital via Gmail SMTP."""
    try:
        data = request.get_json(silent=True) or {}
        new_date_str = (data.get('date') or '').strip()
        new_time_slot = (data.get('time_slot') or '').strip()

        if not new_date_str or not new_time_slot:
            return jsonify({'success': False, 'message': 'New date and time_slot are required.'}), 400

        try:
            new_date = datetime.strptime(new_date_str, '%Y-%m-%d').date()
        except ValueError:
            return jsonify({'success': False, 'message': 'Invalid date format (expected YYYY-MM-DD)'}), 400

        today = date.today()
        if new_date < today:
            return jsonify({'success': False, 'message': 'Cannot reschedule to a past date'}), 400

        if new_date == today and new_time_slot <= datetime.now().strftime('%H:%M'):
            return jsonify({'success': False, 'message': 'Selected time slot has already passed'}), 400

        with _booking_lock:
            appointment = Appointment.query.filter_by(
                id=appointment_id,
                user_id=session['user_id'],
            ).first()
            if not appointment:
                return jsonify({'success': False, 'message': 'Appointment not found'}), 404

            if appointment.status in ('Cancelled', 'Completed', 'Rejected'):
                return jsonify({
                    'success': False,
                    'message': f'{appointment.status} appointments cannot be rescheduled.',
                }), 400

            if appointment.date == new_date and appointment.time_slot == new_time_slot:
                return jsonify({
                    'success': False,
                    'message': 'Please select a different date or time slot.',
                }), 400

            hospital = appointment.hospital
            dept_label = appointment.department or (appointment.doctor.specialization if appointment.doctor else '')

            if hospital and dept_label:
                dept_cfg = HospitalDepartment.query.filter(
                    HospitalDepartment.hospital_id == hospital.id,
                    func.lower(HospitalDepartment.department) == dept_label.lower(),
                ).first()
                if not dept_cfg:
                    return jsonify({'success': False, 'message': 'Hospital department configuration not found'}), 404

                if not is_day_allowed(dept_cfg.opd_days, new_date):
                    return jsonify({'success': False, 'message': 'Hospital OPD is closed on the selected date'}), 400

                valid_slots = generate_slots_from_window(
                    dept_cfg.opd_start_time,
                    dept_cfg.opd_end_time,
                    dept_cfg.slot_duration_minutes,
                )
                if new_time_slot not in valid_slots:
                    return jsonify({'success': False, 'message': 'Invalid time slot for this hospital department'}), 400

                slot_override = HospitalSlotAvailability.query.filter(
                    HospitalSlotAvailability.hospital_id == hospital.id,
                    func.lower(HospitalSlotAvailability.department) == dept_cfg.department.lower(),
                    HospitalSlotAvailability.date == new_date,
                    HospitalSlotAvailability.time_slot == new_time_slot,
                ).first()
                if slot_override and not slot_override.is_available:
                    return jsonify({
                        'success': False,
                        'message': 'This time slot has been marked unavailable by hospital staff.',
                    }), 409

                active_count = Appointment.query.filter(
                    Appointment.id != appointment.id,
                    Appointment.hospital_id == hospital.id,
                    func.lower(Appointment.department) == dept_cfg.department.lower(),
                    Appointment.date == new_date,
                    Appointment.time_slot == new_time_slot,
                    Appointment.status != 'Cancelled',
                ).count()
                if active_count >= dept_cfg.max_per_slot:
                    return jsonify({
                        'success': False,
                        'message': 'This time slot is full. Please choose another slot.',
                    }), 409

            old_date_str = appointment.date.strftime('%B %d, %Y')
            old_time_label = format_time_label(appointment.time_slot)

            appointment.date = new_date
            appointment.time_slot = new_time_slot
            db.session.commit()

        try:
            user = User.query.get(session['user_id'])
            notify_appointment_rescheduled(
                user=user,
                hospital=appointment.hospital,
                department=dept_label or 'General Consultation',
                appointment=appointment,
                old_date_str=old_date_str,
                old_time_label=old_time_label,
                doctor=appointment.doctor,
                async_mode=True,
            )
        except Exception as notify_err:
            print(f"[WARN] Post-reschedule notification error: {notify_err}")

        return jsonify({
            'success': True,
            'message': f'Appointment rescheduled to {new_date.isoformat()} at {format_time_label(new_time_slot)}.',
            'appointment': appointment.to_dict(),
        })
    except IntegrityError:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': 'You already have an appointment for that date and time slot.',
        }), 409
    except Exception as e:
        db.session.rollback()
        print(f"[ERROR] reschedule_appointment failed: {e}")
        return jsonify({'success': False, 'message': 'Failed to reschedule appointment'}), 500
