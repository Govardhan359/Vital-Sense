# ============================================
# VITAL SENSE - COMPLETE FLASK BACKEND
# File: app.py
# ============================================

import sys
# Fix emoji/unicode print crashes on Windows terminals (cp1252 encoding)
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

from flask import Flask, request, jsonify, session, send_file, render_template
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta
from functools import wraps
import os
import requests
from openai import OpenAI
import re
import io
from concurrent.futures import ThreadPoolExecutor
from threading import Thread, Lock
import html as html_escape
import math
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from twilio.rest import Client
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
from reportlab.lib.units import inch
import schedule
import time

# ===== removed charting imports =====
# (matplotlib and RLImage imports removed — PDF will no longer embed trend charts)

# --- REPLACED CONFIG / APP INSTANTIATION ---
# Use centralized Config (created in config.py)
from config import Config

# Instantiate Flask with explicit folders from Config
app = Flask(__name__, static_folder=Config.STATIC_FOLDER, template_folder=Config.TEMPLATES_FOLDER)
app.config.update({
	'SECRET_KEY': Config.SECRET_KEY,
	'SQLALCHEMY_DATABASE_URI': Config.SQLALCHEMY_DATABASE_URI,
	'SQLALCHEMY_TRACK_MODIFICATIONS': Config.SQLALCHEMY_TRACK_MODIFICATIONS,
	'SESSION_COOKIE_HTTPONLY': True,
	'SESSION_COOKIE_SAMESITE': 'Lax',
	'PERMANENT_SESSION_LIFETIME': Config.PERMANENT_SESSION_LIFETIME
})

# Initialize extensions with the configured app
db = SQLAlchemy(app)
CORS(app, supports_credentials=True, origins=[
    'http://localhost:3000',
    'http://127.0.0.1:3000',
    'http://localhost:5000',
    'http://127.0.0.1:5000'
])

# Use Config values for email/Resend/Twilio/Telegram
EMAIL_CONFIG = Config.EMAIL_CONFIG
RESEND_CONFIG = Config.RESEND_CONFIG
TWILIO_CONFIG = Config.TWILIO_CONFIG
TELEGRAM_CONFIG = Config.TELEGRAM_CONFIG
# OpenAI config (read from environment) and client for v1 library
OPENAI_API_KEY = os.getenv('OPENAI_API_KEY')
if OPENAI_API_KEY:
    # ensure the environment var is set for any libraries that read it
    os.environ.setdefault('OPENAI_API_KEY', OPENAI_API_KEY)
    try:
        client = OpenAI(api_key=OPENAI_API_KEY)
    except Exception as e:
        print(f"❌ OpenAI client initialization error: {e}")
        client = None
else:
    # try to allow the default client to pick up env vars (if present)
    try:
        client = OpenAI()
    except Exception:
        client = None
# --- end replaced config ---

# ============ DATABASE MODELS ============

class User(db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    full_name = db.Column(db.String(120))
    phone = db.Column(db.String(20))
    age = db.Column(db.Integer)
    role = db.Column(db.String(20), nullable=False, default='patient')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Relationships
    vitals = db.relationship('Vital', backref='user', lazy=True, cascade='all, delete-orphan')
    medications = db.relationship('Medication', backref='user', lazy=True, cascade='all, delete-orphan')
    emergency_contacts = db.relationship('EmergencyContact', backref='user', lazy=True, cascade='all, delete-orphan')
    notification_settings = db.relationship('NotificationSetting', backref='user', uselist=False, cascade='all, delete-orphan')

class Vital(db.Model):
    __tablename__ = 'vitals'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    heart_rate = db.Column(db.Integer, nullable=False)
    spo2 = db.Column(db.Integer, nullable=False)
    stress_level = db.Column(db.Integer, nullable=False)
    stress_score = db.Column(db.Integer)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)

class Medication(db.Model):
    __tablename__ = 'medications'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    dosage = db.Column(db.String(80), nullable=False)
    time = db.Column(db.String(10), nullable=False)  # HH:MM format
    frequency = db.Column(db.String(50), default='daily')
    notes = db.Column(db.Text)
    status = db.Column(db.String(20), default='active')
    last_taken = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class EmergencyContact(db.Model):
    __tablename__ = 'emergency_contacts'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    email = db.Column(db.String(120))  # Doctor or family member email
    relation = db.Column(db.String(50))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class NotificationSetting(db.Model):
    __tablename__ = 'notification_settings'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    email_enabled = db.Column(db.Boolean, default=True)
    sms_enabled = db.Column(db.Boolean, default=True)
    emergency_enabled = db.Column(db.Boolean, default=True)

# ============ AUTHENTICATION DECORATOR ============

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'success': False, 'message': 'Authentication required'}), 401
        return f(*args, **kwargs)
    return decorated_function

# ============ EMAIL FUNCTIONS ============
from email_service import (
    get_hospital_notification_email,
    is_gmail_configured,
    notify_appointment_reminder,
    notify_patient_registered,
    send_hospital_email,
    send_hospital_email_async,
)

@app.route('/debug/email-config')
def debug_email():
    """Debug route to check Gmail SMTP configuration without exposing secrets."""
    return jsonify({
        "server": os.getenv('MAIL_SERVER') or EMAIL_CONFIG.get('SMTP_SERVER') or 'smtp.gmail.com',
        "port": int(os.getenv('MAIL_PORT') or EMAIL_CONFIG.get('SMTP_PORT') or 587),
        "tls": True,
        "mail_configured": is_gmail_configured(),
        "hospital_inbox_configured": bool(get_hospital_notification_email()),
    })

def send_email(to_email, subject, html_content):
    """Send email strictly via Gmail SMTP (email_service.send_hospital_email)."""
    return send_hospital_email(to_email, subject, html_content)

def is_resend_configured():
    """Disabled: application uses Gmail SMTP only."""
    return False

def is_email_configured():
    """Return True when Gmail SMTP credentials (MAIL_USERNAME / MAIL_PASSWORD) are configured."""
    return is_gmail_configured()

def send_email_async(to_email, subject, html_content):
    """Send email asynchronously via Gmail SMTP."""
    return send_hospital_email_async(to_email, subject, html_content)

# ============ SMS FUNCTIONS ============

def is_sms_configured():
    """Return True when Twilio credentials are configured in .env."""
    return bool(
        (TWILIO_CONFIG.get('ACCOUNT_SID') or '').strip()
        and (TWILIO_CONFIG.get('AUTH_TOKEN') or '').strip()
        and (TWILIO_CONFIG.get('PHONE_NUMBER') or '').strip()
    )

def send_sms(to_phone, message):
    """Send SMS using Twilio"""
    if not is_sms_configured():
        print(f"[ERROR] SMS NOT sent to {to_phone} — Twilio credentials missing in .env file!")
        return False
    try:
        twilio_client = Client(TWILIO_CONFIG['ACCOUNT_SID'], TWILIO_CONFIG['AUTH_TOKEN'])
        twilio_client.messages.create(
            body=message,
            from_=TWILIO_CONFIG['PHONE_NUMBER'],
            to=to_phone
        )
        print(f"[OK] SMS sent to {to_phone}")
        return True
    except Exception as e:
        print(f"[ERROR] SMS error: {str(e)}")
        return False

def send_sms_async(to_phone, message):
    """Send SMS asynchronously"""
    try:
        thread = Thread(target=send_sms, args=(to_phone, message), daemon=True)
        thread.start()
        print(f"[OK] SMS thread started for {to_phone}")
    except Exception as e:
        print(f"[ERROR] Error starting SMS thread: {str(e)}")

# ============ TELEGRAM FUNCTIONS ============

def _get_telegram_bot_token():
    """Return the configured Telegram bot token from config/env."""
    return (TELEGRAM_CONFIG.get('BOT_TOKEN') or os.getenv('TELEGRAM_BOT_TOKEN') or '').strip()

def is_telegram_configured():
    """Return True when TELEGRAM_BOT_TOKEN is configured."""
    return bool(_get_telegram_bot_token())

def _extract_telegram_chat_ids(bot_token):
    """Collect configured chat IDs and any chat IDs discovered from bot updates."""
    chat_ids = []
    seen = set()

    def _add_cid(val):
        s = str(val).strip()
        if s and s not in seen:
            seen.add(s)
            chat_ids.append(s)

    env_chat_id = (TELEGRAM_CONFIG.get('CHAT_ID') or os.getenv('TELEGRAM_CHAT_ID') or '').strip()
    if env_chat_id:
        for part in env_chat_id.split(','):
            _add_cid(part)

    try:
        url = f"https://api.telegram.org/bot{bot_token}/getUpdates"
        res = requests.get(url, timeout=5).json()
        if res.get('ok') and res.get('result'):
            for item in res['result']:
                for key in ('message', 'edited_message', 'channel_post'):
                    chat = (item.get(key) or {}).get('chat')
                    if chat and chat.get('id') is not None:
                        _add_cid(chat['id'])
                cb_msg = (item.get('callback_query') or {}).get('message') or {}
                if cb_msg.get('chat', {}).get('id') is not None:
                    _add_cid(cb_msg['chat']['id'])
                member_chat = (item.get('my_chat_member') or {}).get('chat') or {}
                if member_chat.get('id') is not None:
                    _add_cid(member_chat['id'])
    except Exception as e:
        print(f"⚠️ Telegram getUpdates check error: {e}")

    return chat_ids

def _get_telegram_bot_handle(bot_token):
    """Best-effort lookup of the Telegram bot @username for helpful guidance."""
    try:
        res = requests.get(f"https://api.telegram.org/bot{bot_token}/getMe", timeout=4).json()
        uname = (res.get('result') or {}).get('username')
        if uname:
            return f"@{uname}"
    except Exception:
        pass
    return "your Telegram bot"

def send_telegram_alert_detailed(message):
    """Send alert message via Telegram Bot API to all configured/discovered chats in parallel."""
    bot_token = _get_telegram_bot_token()
    if not bot_token:
        print("⚠️ Telegram bot token missing.")
        return {
            'success': False,
            'sent_count': 0,
            'chat_ids': [],
            'error': 'TELEGRAM_BOT_TOKEN is not configured in .env.',
        }

    try:
        chat_ids = _extract_telegram_chat_ids(bot_token)
        if not chat_ids:
            bot_handle = _get_telegram_bot_handle(bot_token)
            msg = f"No Telegram chat_id found. Send /start to {bot_handle} on Telegram or set TELEGRAM_CHAT_ID in .env."
            print(f"⚠️ {msg}")
            return {
                'success': False,
                'sent_count': 0,
                'chat_ids': [],
                'error': msg,
            }

        send_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"

        def _send_to_chat(cid):
            try:
                payload = {
                    'chat_id': cid,
                    'text': message,
                    'parse_mode': 'HTML'
                }
                res = requests.post(send_url, json=payload, timeout=8).json()
                if res.get('ok'):
                    print(f"✈️ Telegram alert message sent to chat_id: {cid}")
                    return True, cid, None
                err = res.get('description') or str(res)
                print(f"❌ Telegram sendMessage API response error for {cid}: {res}")
                return False, cid, err
            except Exception as ex:
                print(f"❌ Telegram send exception for {cid}: {ex}")
                return False, cid, str(ex)

        sent_cids = []
        last_err = None
        max_workers = min(len(chat_ids), 8)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            for ok, cid, err in pool.map(_send_to_chat, chat_ids):
                if ok:
                    sent_cids.append(cid)
                elif err:
                    last_err = err

        return {
            'success': len(sent_cids) > 0,
            'sent_count': len(sent_cids),
            'chat_ids': sent_cids,
            'error': None if sent_cids else (last_err or 'Telegram sendMessage failed.'),
        }
    except Exception as e:
        print(f"❌ Telegram alert error: {e}")
        return {
            'success': False,
            'sent_count': 0,
            'chat_ids': [],
            'error': str(e),
        }

def send_telegram_alert(message):
    """Send alert message via Telegram Bot API"""
    return send_telegram_alert_detailed(message)['success']

def send_telegram_alert_async(message):
    """Send Telegram alert asynchronously"""
    try:
        thread = Thread(target=send_telegram_alert, args=(message,), daemon=True)
        thread.start()
        print("✈️ Telegram alert thread started.")
    except Exception as e:
        print(f"❌ Error starting Telegram thread: {e}")

# ============ NOTIFICATION FUNCTIONS ============

def send_medicine_reminder(user, medication):
    """TYPE 1 ALERT: Send scheduled medicine reminder to patient"""
    settings = user.notification_settings
    
    # 1. Email notification to patient
    if not settings or settings.email_enabled:
        subject = f"💊 Scheduled Medicine Reminder: {medication.name}"
        html = f"""
        <html>
        <body style="font-family: Arial, sans-serif; padding: 20px; background-color: #f4f4f4;">
            <div style="max-width: 600px; margin: 0 auto; background-color: white; padding: 30px; border-radius: 10px; border-left: 5px solid #00D9FF;">
                <h2 style="color: #00D9FF; margin-top: 0;">💊 TIME TO TAKE YOUR MEDICINE</h2>
                <p>Hi <strong>{user.full_name or user.username}</strong>,</p>
                <p>This is your scheduled reminder to take your prescribed medication:</p>
                <div style="background-color: #f8f9fa; padding: 15px; border-radius: 8px; margin: 20px 0; border: 1px solid #e9ecef;">
                    <p style="margin: 5px 0;"><strong>Medicine:</strong> {medication.name}</p>
                    <p style="margin: 5px 0;"><strong>Dosage:</strong> {medication.dosage}</p>
                    <p style="margin: 5px 0;"><strong>Scheduled Time:</strong> {medication.time}</p>
                    {f'<p style="margin: 5px 0;"><strong>Notes:</strong> {medication.notes}</p>' if medication.notes else ''}
                </div>
                <p style="color: #666;">Don't forget to mark it as taken in your Vital Sense dashboard!</p>
                <hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;">
                <p style="color: #999; font-size: 12px; margin-bottom: 0;">Automated scheduled medicine reminder from Vital Sense Health Monitoring System.</p>
            </div>
        </body>
        </html>
        """
        send_email_async(user.email, subject, html)

    # 2. Telegram Bot notification to patient
    telegram_msg = f"💊 <b>SCHEDULED MEDICINE REMINDER</b> 💊\n\n"
    telegram_msg += f"Hi <b>{user.full_name or user.username}</b>,\n"
    telegram_msg += f"It's time to take your prescribed medication:\n\n"
    telegram_msg += f"• <b>Medicine:</b> {medication.name}\n"
    telegram_msg += f"• <b>Dosage:</b> {medication.dosage}\n"
    telegram_msg += f"• <b>Scheduled Time:</b> {medication.time}\n"
    if medication.notes:
        telegram_msg += f"• <b>Notes:</b> {medication.notes}\n"
    telegram_msg += f"\nPlease mark it as taken in your Vital Sense dashboard!"
    
    send_telegram_alert_async(telegram_msg)

    # 3. SMS notification to patient
    if (not settings or settings.sms_enabled) and user.phone:
        sms_message = f"💊 REMINDER: Take {medication.name} ({medication.dosage}) at {medication.time}"
        send_sms_async(user.phone, sms_message)

def send_emergency_alert(user, vitals, alerts):
    """Automatically send health alert notifications via Resend email and Telegram Bot in parallel."""
    if not user:
        print("❌ Cannot send health alert: User missing.")
        return

    timestamp_str = vitals.timestamp.strftime('%Y-%m-%d %H:%M:%S') if getattr(vitals, 'timestamp', None) else 'Just now'
    patient_name = html_escape.escape(user.full_name or user.username or 'Patient')

    # 1. Start Telegram Bot notification immediately in parallel thread
    telegram_msg = f"🚨 <b>VITAL SENSE HEALTH ALERT</b> 🚨\n\n"
    telegram_msg += f"Hi <b>{patient_name}</b>,\n"
    telegram_msg += f"Your logged health metrics are out of normal range:\n\n"
    telegram_msg += f"• <b>Heart Rate:</b> {vitals.heart_rate} bpm (Normal: 60-100 bpm)\n"
    telegram_msg += f"• <b>SpO2:</b> {vitals.spo2}% (Normal: 95-100%)\n"
    telegram_msg += f"• <b>Stress Level:</b> {vitals.stress_level}/10 (Normal: 1-5)\n\n"
    telegram_msg += f"<b>Detected Alerts:</b>\n"
    for alert in alerts:
        telegram_msg += f"• {html_escape.escape(alert['message'])}\n"
    telegram_msg += f"\n⚠️ Please take necessary precautions and consult a doctor if unwell."
    send_telegram_alert_async(telegram_msg)

    # 2. Send Resend / email alert to user's registered email + FROM_EMAIL
    target_emails = set()
    if user.email and user.email.strip():
        target_emails.add(user.email.strip())
    if EMAIL_CONFIG.get('FROM_EMAIL') and EMAIL_CONFIG['FROM_EMAIL'].strip():
        target_emails.add(EMAIL_CONFIG['FROM_EMAIL'].strip())

    if target_emails:
        subject = "🚨 Vital Sense: Health Alert Notification"
        alert_list_html = ''.join([
            f'<li style="margin-bottom: 8px; color: {"#d9534f" if alert["level"] == "CRITICAL" else "#f0ad4e"}; font-weight: bold;">{alert["message"]}</li>'
            for alert in alerts
        ])
        html = f"""
        <html>
        <body style="font-family: Arial, sans-serif; padding: 20px; background-color: #f4f4f4;">
            <div style="max-width: 600px; margin: 0 auto; background-color: white; padding: 30px; border-radius: 10px; border-left: 5px solid #FF4D4D;">
                <h2 style="color: #FF4D4D; margin-top: 0;">🚨 AUTOMATED HEALTH ALERT</h2>
                <p>Hi <strong>{patient_name}</strong>,</p>
                <p>Your logged health metrics are out of normal range. Here are the detected alerts:</p>
                
                <div style="background-color: #fff5f5; padding: 15px; border-radius: 8px; margin: 20px 0; border: 1px solid #ffe0e0;">
                    <ul style="padding-left: 20px; margin: 0;">
                        {alert_list_html}
                    </ul>
                </div>

                <div style="background-color: #f8f9fa; padding: 15px; border-radius: 8px; margin: 20px 0;">
                    <p style="margin: 4px 0;"><strong>Heart Rate:</strong> {vitals.heart_rate} bpm <span style="color: #888;">(Normal: 60-100 bpm)</span></p>
                    <p style="margin: 4px 0;"><strong>SpO2:</strong> {vitals.spo2}% <span style="color: #888;">(Normal: 95-100%)</span></p>
                    <p style="margin: 4px 0;"><strong>Stress Level:</strong> {vitals.stress_level}/10 <span style="color: #888;">(Normal: 1-5)</span></p>
                    <p style="margin: 4px 0; color: #777; font-size: 12px;"><strong>Logged At:</strong> {timestamp_str}</p>
                </div>

                <p style="color: #FF4D4D; font-weight: bold;">⚠️ Please take necessary precautions and consult a medical professional if you feel unwell.</p>
                <hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;">
                <p style="color: #999; font-size: 12px; margin-bottom: 0;">This is an automated health alert sent directly to your registered email address ({user.email or 'N/A'}).</p>
            </div>
        </body>
        </html>
        """
        for recipient in target_emails:
            send_email_async(recipient, subject, html)
            print(f"📧 Health alert email sent to: {recipient}")
    else:
        print("⚠️ No registered user email found for email alert.")

    # Optional Twilio SMS to user if configured
    settings = user.notification_settings
    if is_sms_configured() and (not settings or settings.sms_enabled) and user.phone:
        first_alert = alerts[0]['message'] if alerts else 'Vitals out of range'
        sms_message = f"🚨 HEALTH ALERT: HR={vitals.heart_rate}, SpO2={vitals.spo2}%. {first_alert}"
        send_sms_async(user.phone, sms_message)

    # Emergency contacts (Email + optional Twilio SMS)
    try:
        emergency_contacts = EmergencyContact.query.filter_by(user_id=user.id).all()
        for contact in emergency_contacts:
            if contact.email and contact.email.strip():
                contact_subject = f"🚨 URGENT: Health Alert for Patient {user.full_name or user.username}"
                contact_html = f"""
                <html>
                <body style="font-family: Arial, sans-serif; padding: 20px; background-color: #f4f4f4;">
                    <div style="max-width: 600px; margin: 0 auto; background-color: white; padding: 30px; border-radius: 10px; border-left: 5px solid #FF4D4D;">
                        <h2 style="color: #FF4D4D;">🚨 EMERGENCY HEALTH ALERT FOR PATIENT</h2>
                        <p>Dear <strong>{contact.name}</strong> ({contact.relation or 'Emergency Contact'}),</p>
                        <p>This is an automated emergency alert regarding patient <strong>{patient_name}</strong>.</p>
                        <p><strong>Critical health metrics have exceeded normal ranges:</strong></p>
                        <div style="background-color: #fff5f5; padding: 15px; border-radius: 5px; margin: 20px 0;">
                            <p><strong>Heart Rate:</strong> {vitals.heart_rate} bpm (Normal: 60-100 bpm)</p>
                            <p><strong>Oxygen Level (SpO2):</strong> {vitals.spo2}% (Normal: 95-100%)</p>
                            <p><strong>Stress Level:</strong> {vitals.stress_level}/10 (Normal: 1-5)</p>
                            <p><strong>Logged At:</strong> {timestamp_str}</p>
                        </div>
                        <p style="color: #FF4D4D; font-weight: bold;">⚠️ Please check on {patient_name} immediately and ensure appropriate medical assistance is provided.</p>
                        <hr style="border: 1px solid #eee; margin: 20px 0;">
                        <p style="color: #999; font-size: 12px;">Automated emergency alert sent to designated emergency contacts by Vital Sense Health Monitoring System.</p>
                    </div>
                </body>
                </html>
                """
                send_email_async(contact.email.strip(), contact_subject, contact_html)
                print(f"📧 Emergency alert email sent to Emergency Contact: {contact.name} ({contact.email})")

            if is_sms_configured() and contact.phone:
                contact_sms = f"🚨 EMERGENCY: Patient {user.full_name or user.username} has out-of-range vitals - HR:{vitals.heart_rate}, SpO2:{vitals.spo2}%. Please check on them."
                send_sms_async(contact.phone, contact_sms)
    except Exception as e:
        print(f"❌ Emergency contacts notification error: {e}")

# ============ HELPER FUNCTIONS ============

def calculate_stress_score(heart_rate, spo2, stress_level):
    """Calculate overall stress score"""
    score = 0
    
    if heart_rate < 60:
        score += 20
    elif heart_rate > 100:
        score += (heart_rate - 100) * 0.5
    
    if spo2 < 95:
        score += (95 - spo2) * 2
    
    score += stress_level * 10
    
    return min(round(score), 100)

def check_emergency_conditions(user, vital):
    """Check if vitals indicate emergency or out-of-range conditions"""
    alerts = []
    
    # Oxygen saturation (Normal: 95-100%)
    if vital.spo2 < 90:
        alerts.append({
            'level': 'CRITICAL',
            'message': f'🚨 CRITICAL: Very low oxygen level ({vital.spo2}%) - Seek immediate medical attention!'
        })
    elif vital.spo2 < 95:
        alerts.append({
            'level': 'WARNING',
            'message': f'⚠️ Low oxygen level detected ({vital.spo2}%) - Below normal range (95-100%)'
        })
    
    # Heart rate (Normal: 60-100 bpm)
    if vital.heart_rate > 150 or vital.heart_rate < 40:
        alerts.append({
            'level': 'CRITICAL',
            'message': f'🚨 CRITICAL: Severe abnormal heart rate ({vital.heart_rate} bpm) - Seek immediate medical help!'
        })
    elif vital.heart_rate > 100:
        alerts.append({
            'level': 'WARNING',
            'message': f'⚠️ High heart rate detected ({vital.heart_rate} bpm) - Rest and hydrate'
        })
    elif vital.heart_rate < 60:
        alerts.append({
            'level': 'WARNING',
            'message': f'⚠️ Low heart rate detected ({vital.heart_rate} bpm) - Consult your doctor'
        })
    
    # Stress level (Normal: 1-5)
    if vital.stress_level > 8:
        alerts.append({
            'level': 'CRITICAL',
            'message': f'⚠️ Very high stress level ({vital.stress_level}/10) - Take immediate steps to relax'
        })
    elif vital.stress_level > 5:
        alerts.append({
            'level': 'WARNING',
            'message': f'⚠️ Elevated stress level ({vital.stress_level}/10) - Take time to rest and destress'
        })
    
    if alerts:
        send_emergency_alert(user, vital, alerts)
    
    return alerts

# ============ PDF GENERATION ============

def generate_health_report_pdf(user_id):
    """Generate comprehensive health report PDF"""
    user = User.query.get(user_id)
    if not user:
        return None
    
    # Create PDF buffer
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=0.5*inch, bottomMargin=0.5*inch)
    
    # Container for PDF elements
    elements = []
    styles = getSampleStyleSheet()
    
    # Custom styles
    title_style = ParagraphStyle(
        'CustomTitle',
        parent=styles['Heading1'],
        fontSize=24,
        textColor=colors.HexColor('#00D9FF'),
        spaceAfter=30,
        alignment=1  # Center
    )
    
    heading_style = ParagraphStyle(
        'CustomHeading',
        parent=styles['Heading2'],
        fontSize=16,
        textColor=colors.HexColor('#00D9FF'),
        spaceAfter=12,
        spaceBefore=12
    )
    
    # Title
    elements.append(Paragraph("💓 Vital Sense Health Report", title_style))
    elements.append(Spacer(1, 0.2*inch))
    
    # User Information
    elements.append(Paragraph("Patient Information", heading_style))
    user_data = [
        ['Name:', user.full_name or user.username],
        ['Email:', user.email],
        ['Phone:', user.phone or 'Not provided'],
        ['Age:', str(user.age) if user.age else 'Not provided'],
        ['Report Date:', datetime.now().strftime('%Y-%m-%d %H:%M:%S')]
    ]
    user_table = Table(user_data, colWidths=[2*inch, 4*inch])
    user_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#E8F4F8')),
        ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 10),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ('GRID', (0, 0), (-1, -1), 1, colors.grey)
    ]))
    elements.append(user_table)
    elements.append(Spacer(1, 0.3*inch))
    
    # Vitals History & Analytics
    elements.append(Paragraph("Health Trends & Analytics", heading_style))
    vitals = Vital.query.filter_by(user_id=user_id).order_by(Vital.timestamp.desc()).limit(20).all()
    
    if vitals:
        # Calculate averages
        avg_hr = sum(v.heart_rate for v in vitals) / len(vitals)
        avg_spo2 = sum(v.spo2 for v in vitals) / len(vitals)
        avg_stress = sum(v.stress_level for v in vitals) / len(vitals)
        avg_health_score = 100 - (sum((v.stress_score or 0) for v in vitals) / len(vitals))
        
        latest_stress_score = vitals[0].stress_score or 0
        analytics_data = [
            ['Metric', 'Average', 'Latest', 'Status'],
            ['Heart Rate (bpm)', f'{avg_hr:.1f}', str(vitals[0].heart_rate), 
             'Normal' if 60 <= vitals[0].heart_rate <= 100 else 'Abnormal'],
            ['SpO2 (%)', f'{avg_spo2:.1f}', str(vitals[0].spo2),
             'Normal' if vitals[0].spo2 >= 95 else 'Low'],
            ['Stress Level', f'{avg_stress:.1f}', str(vitals[0].stress_level),
             'Low' if vitals[0].stress_level <= 5 else 'Elevated'],
            ['Health Score', f'{avg_health_score:.1f}', str(100 - latest_stress_score),
             'Good' if latest_stress_score < 40 else 'Needs Attention']
        ]
        
        analytics_table = Table(analytics_data, colWidths=[1.5*inch, 1.5*inch, 1.5*inch, 1.5*inch])
        analytics_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#00D9FF')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 11),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
            ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        elements.append(analytics_table)
        elements.append(Spacer(1, 0.2*inch))
        
        # Recent vitals history
        elements.append(Paragraph("Recent Vitals History (Last 10 Readings)", heading_style))
        vitals_data = [['Date & Time', 'Heart Rate', 'SpO2', 'Stress', 'Score']]
        for v in vitals[:10]:
            vitals_data.append([
                v.timestamp.strftime('%Y-%m-%d %H:%M'),
                str(v.heart_rate),
                str(v.spo2),
                str(v.stress_level),
                str(100 - (v.stress_score or 0))
            ])
        
        vitals_table = Table(vitals_data, colWidths=[1.8*inch, 1.2*inch, 1.2*inch, 1.2*inch, 1.2*inch])
        vitals_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#00D9FF')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.lightgrey]),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        elements.append(vitals_table)
    else:
        elements.append(Paragraph("No vital signs data recorded yet.", styles['Normal']))
    
    elements.append(PageBreak())
    
    # Medications
    elements.append(Paragraph("Medicine Reminders", heading_style))
    medications = Medication.query.filter_by(user_id=user_id, status='active').all()
    
    if medications:
        med_data = [['Medicine', 'Dosage', 'Time', 'Frequency', 'Notes']]
        for med in medications:
            med_data.append([
                med.name,
                med.dosage,
                med.time,
                (med.frequency or 'daily').capitalize(),
                med.notes[:30] + '...' if med.notes and len(med.notes) > 30 else (med.notes or '-')
            ])
        
        med_table = Table(med_data, colWidths=[1.5*inch, 1.2*inch, 1*inch, 1*inch, 1.8*inch])
        med_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#00FF88')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.black),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.lightgrey]),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        elements.append(med_table)
    else:
        elements.append(Paragraph("No active medicine reminders.", styles['Normal']))
    
    elements.append(Spacer(1, 0.3*inch))
    
    # Weekly Summary
    elements.append(Paragraph("Weekly Summary", heading_style))
    week_ago = datetime.now() - timedelta(days=7)
    weekly_vitals = Vital.query.filter(
        Vital.user_id == user_id,
        Vital.timestamp >= week_ago
    ).all()
    
    if weekly_vitals:
        summary_text = f"""
        <para>
        • Total readings this week: {len(weekly_vitals)}<br/>
        • Average Heart Rate: {sum(v.heart_rate for v in weekly_vitals) / len(weekly_vitals):.1f} bpm<br/>
        • Average SpO2: {sum(v.spo2 for v in weekly_vitals) / len(weekly_vitals):.1f}%<br/>
        • Average Stress Level: {sum(v.stress_level for v in weekly_vitals) / len(weekly_vitals):.1f}/10<br/>
        • Health Score Trend: {'Improving' if len(weekly_vitals) > 1 and (weekly_vitals[0].stress_score or 0) < (weekly_vitals[-1].stress_score or 0) else 'Monitor'}<br/>
        </para>
        """
        elements.append(Paragraph(summary_text, styles['Normal']))
    else:
        elements.append(Paragraph("No data recorded this week.", styles['Normal']))
    
    elements.append(Spacer(1, 0.3*inch))
    
    # Health Goals (placeholder - you can customize)
    elements.append(Paragraph("Health Goals & Recommendations", heading_style))
    latest_vital = vitals[0] if vitals else None
    
    if latest_vital:
        goals = []
        if latest_vital.heart_rate > 100:
            goals.append("• Maintain heart rate between 60-100 bpm through regular exercise and relaxation")
        if latest_vital.spo2 < 95:
            goals.append("• Improve oxygen saturation through breathing exercises and consultation with doctor")
        if latest_vital.stress_level > 5:
            goals.append("• Reduce stress through meditation, yoga, or counseling")
        goals.append("• Log vitals daily for consistent monitoring")
        goals.append("• Take medications on time as prescribed")
        goals.append("• Maintain healthy diet and exercise routine")
        
        for goal in goals:
            elements.append(Paragraph(goal, styles['Normal']))
    
    elements.append(Spacer(1, 0.3*inch))
    
    # Emergency Contacts
    elements.append(Paragraph("Emergency Contacts", heading_style))
    emergency_contacts = EmergencyContact.query.filter_by(user_id=user_id).all()
    
    if emergency_contacts:
        contact_data = [['Name', 'Phone', 'Relationship']]
        for contact in emergency_contacts:
            contact_data.append([contact.name, contact.phone, contact.relation or 'Other'])
        
        contact_table = Table(contact_data, colWidths=[2*inch, 2*inch, 2*inch])
        contact_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#FF006E')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.lightgrey]),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        elements.append(contact_table)
    else:
        elements.append(Paragraph("No emergency contacts added.", styles['Normal']))
    
    # Footer
    elements.append(Spacer(1, 0.5*inch))
    footer_text = """
    <para align=center>
    <font size=8 color=grey>
    This report was generated by Vital Sense Health Monitoring System<br/>
    For questions or concerns, please consult with your healthcare provider<br/>
    Generated on: {}<br/>
    </font>
    </para>
    """.format(datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
    elements.append(Paragraph(footer_text, styles['Normal']))
    
    # Build PDF
    doc.build(elements)
    buffer.seek(0)
    return buffer

# ============ ROUTES ============

@app.route('/api/auth/register', methods=['POST'])
def register():
    try:
        data = request.json
        username = data.get('username')
        email = data.get('email')
        password = data.get('password')
        full_name = data.get('fullName')
        phone = data.get('phone', '')
        
        if not username or not email or not password:
            return jsonify({'success': False, 'message': 'Username, email, and password are required'}), 400
        
        if len(password) < 6:
            return jsonify({'success': False, 'message': 'Password must be at least 6 characters'}), 400
        
        # Check existing user
        if User.query.filter_by(username=username).first():
            return jsonify({'success': False, 'message': 'Username already exists'}), 400
        
        if User.query.filter_by(email=email).first():
            return jsonify({'success': False, 'message': 'Email already exists'}), 400
        
        # Create new user
        new_user = User(
            username=username,
            email=email,
            password_hash=generate_password_hash(password),
            full_name=full_name or username,
            phone=phone or ''
        )
        db.session.add(new_user)
        db.session.commit()
        
        # Create default notification settings
        settings = NotificationSetting(user_id=new_user.id)
        db.session.add(settings)
        db.session.commit()
        
        print(f"✅ New user registered: {username}")

        # Send patient welcome email & hospital registration alert via Gmail SMTP (after DB commit)
        try:
            notify_patient_registered(new_user, async_mode=True)
        except Exception as notify_err:
            print(f"[WARN] Post-registration notification error: {notify_err}")

        return jsonify({
            'success': True,
            'message': 'Registration successful',
            'user': {
                'id': new_user.id,
                'username': new_user.username,
                'email': new_user.email,
                'full_name': new_user.full_name
            }
        })
    except Exception as e:
        db.session.rollback()
        print(f"Registration error: {str(e)}")
        return jsonify({'success': False, 'message': 'Registration failed'}), 500

@app.route('/api/auth/login', methods=['POST'])
def login():
    try:
        data = request.json
        username = data.get('username')
        password = data.get('password')
        
        if not username or not password:
            return jsonify({'success': False, 'message': 'Username and password required'}), 400
        
        user = User.query.filter_by(username=username).first()
        
        if not user or not check_password_hash(user.password_hash, password):
            return jsonify({'success': False, 'message': 'Invalid credentials'}), 401
        
        session['user_id'] = user.id
        session['username'] = user.username
        session.permanent = True
        
        print(f"✅ User logged in: {username}")
        
        return jsonify({
            'success': True,
            'message': 'Login successful',
            'user': {
                'id': user.id,
                'username': user.username,
                'email': user.email,
                'full_name': user.full_name
            }
        })
    except Exception as e:
        print(f"Login error: {str(e)}")
        return jsonify({'success': False, 'message': 'Login failed'}), 500

@app.route('/api/auth/logout', methods=['POST'])
def logout():
    username = session.get('username')
    session.clear()
    print(f"✅ User logged out: {username}")
    return jsonify({'success': True, 'message': 'Logged out successfully'})

@app.route('/api/auth/status', methods=['GET'])
def auth_status():
    if 'user_id' in session:
        user = User.query.get(session['user_id'])
        if user:
            return jsonify({
                'authenticated': True,
                'user': {
                    'id': user.id,
                    'username': user.username,
                    'email': user.email,
                    'full_name': user.full_name
                }
            })
    return jsonify({'authenticated': False})

# ============ VITALS ROUTES ============

@app.route('/api/vitals', methods=['POST'])
@login_required
def add_vital():
    try:
        data = request.json
        heart_rate = int(data.get('heartRate'))
        spo2 = int(data.get('spo2'))
        stress_level = int(data.get('stressLevel'))
        
        stress_score = calculate_stress_score(heart_rate, spo2, stress_level)
        
        vital = Vital(
            user_id=session['user_id'],
            heart_rate=heart_rate,
            spo2=spo2,
            stress_level=stress_level,
            stress_score=stress_score
        )
        db.session.add(vital)
        db.session.commit()
        
        # Check for emergency conditions
        user = User.query.get(session['user_id'])
        alerts = check_emergency_conditions(user, vital)

        email_recipients = set()
        if user and user.email and user.email.strip():
            email_recipients.add(user.email.strip())
        if EMAIL_CONFIG.get('FROM_EMAIL') and EMAIL_CONFIG['FROM_EMAIL'].strip():
            email_recipients.add(EMAIL_CONFIG['FROM_EMAIL'].strip())
        if alerts:
            for c in EmergencyContact.query.filter_by(user_id=user.id).all():
                if c.email and c.email.strip():
                    email_recipients.add(c.email.strip())
        
        print(f"📊 Vitals logged: User {session['username']} - HR={heart_rate}, SpO2={spo2}, Stress={stress_level}")

        email_ready = is_email_configured() and len(email_recipients) > 0
        telegram_ready = is_telegram_configured()
        
        return jsonify({
            'success': True,
            'alerts': alerts,
            'alertTriggered': bool(alerts and (email_ready or telegram_ready)),
            'resendConfigured': is_resend_configured(),
            'emailConfigured': is_email_configured(),
            'telegramConfigured': telegram_ready,
            'recipientsCount': len(email_recipients) if alerts else 0,
            'data': {
                'heartRate': vital.heart_rate,
                'spo2': vital.spo2,
                'stressLevel': vital.stress_level,
                'stressScore': vital.stress_score,
                'timestamp': vital.timestamp.isoformat()
            }
        })
    except Exception as e:
        db.session.rollback()
        print(f"Vitals error: {str(e)}")
        return jsonify({'success': False, 'message': 'Failed to log vitals'}), 500

SOS_COOLDOWN_SECONDS = 60
_sos_cooldown_lock = Lock()
_sos_last_sent_at = {}


@app.route('/api/sos', methods=['POST'])
@login_required
def trigger_sos_alert():
    """Send immediate SOS emergency alert strictly to the user's Emergency Contacts (never the user)."""
    try:
        user = User.query.get(session['user_id'])
        if not user:
            return jsonify({'success': False, 'sent': 0, 'failed': 0, 'recipients': [], 'message': 'User not found'}), 404

        # Respect existing notification settings (do not invent new settings)
        settings = user.notification_settings
        if settings:
            if not settings.emergency_enabled:
                return jsonify({
                    'success': False,
                    'sent': 0,
                    'failed': 0,
                    'recipients': [],
                    'message': 'Emergency Priority Broadcasts are disabled in your Notification Settings.',
                }), 400
            if not settings.email_enabled:
                return jsonify({
                    'success': False,
                    'sent': 0,
                    'failed': 0,
                    'recipients': [],
                    'message': 'Email Alerts are disabled in your Notification Settings.',
                }), 400

        # Fetch ONLY this user's emergency contacts; exclude user's own email & duplicates
        contacts = EmergencyContact.query.filter_by(user_id=user.id).all()
        user_email_lower = (user.email or '').strip().lower()

        contact_targets = []
        seen_emails = set()
        for c in contacts:
            em = (c.email or '').strip()
            if not em:
                continue
            em_lower = em.lower()
            if user_email_lower and em_lower == user_email_lower:
                print(f"[SKIP] Excluding logged-in user's own email from SOS recipients: {em}")
                continue
            if em_lower in seen_emails:
                continue
            seen_emails.add(em_lower)
            contact_targets.append({
                'email': em,
                'name': (c.name or 'Emergency Contact').strip(),
                'relation': (c.relation or '').strip(),
            })

        if not contact_targets:
            return jsonify({
                'success': False,
                'sent': 0,
                'failed': 0,
                'recipients': [],
                'message': 'Add at least one emergency contact with an email address first.',
            }), 400

        # Per-user 60-second cooldown checked atomically to prevent double clicks / spam
        now_mono = time.monotonic()
        with _sos_cooldown_lock:
            last_ts = _sos_last_sent_at.get(user.id)
            if last_ts is not None:
                elapsed = now_mono - last_ts
                if elapsed < SOS_COOLDOWN_SECONDS:
                    remaining = max(1, int(math.ceil(SOS_COOLDOWN_SECONDS - elapsed)))
                    return jsonify({
                        'success': False,
                        'sent': 0,
                        'failed': 0,
                        'recipients': [],
                        'cooldownRemaining': remaining,
                        'message': f'Please wait {remaining}s before sending another SOS alert.',
                    }), 429
            _sos_last_sent_at[user.id] = now_mono

        patient_full_name = (user.full_name or user.username or 'Patient').strip()
        patient_name_safe = html_escape.escape(patient_full_name)
        patient_phone = (user.phone or '').strip() or 'Not provided'
        patient_phone_safe = html_escape.escape(patient_phone)
        alert_time_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        latest_vital = Vital.query.filter_by(user_id=user.id).order_by(Vital.timestamp.desc()).first()
        if latest_vital:
            vital_time_str = latest_vital.timestamp.strftime('%Y-%m-%d %H:%M:%S')
            vitals_html = f"""
            <div style="background-color: #fff5f5; padding: 15px; border-radius: 8px; margin: 16px 0; border: 1px solid #ffe0e0;">
                <p style="margin: 4px 0;"><strong>Heart Rate:</strong> {latest_vital.heart_rate} bpm</p>
                <p style="margin: 4px 0;"><strong>SpO2:</strong> {latest_vital.spo2}%</p>
                <p style="margin: 4px 0; color: #777; font-size: 12px;"><strong>Recorded At:</strong> {vital_time_str}</p>
            </div>
            """
        else:
            vitals_html = """
            <div style="background-color: #f8f9fa; padding: 12px 15px; border-radius: 8px; margin: 16px 0; border: 1px solid #e9ecef;">
                <p style="margin: 0; color: #555;">No recent vitals recorded</p>
            </div>
            """

        # Optional location passed only for this SOS click (never stored)
        payload = request.get_json(silent=True) or {}
        location_html = ''
        location_row_html = ''
        location_included = False
        try:
            raw_lat = payload.get('lat')
            raw_lng = payload.get('lng')
            raw_acc = payload.get('accuracy')
            if raw_lat is not None and raw_lng is not None:
                lat = float(raw_lat)
                lng = float(raw_lng)
                if math.isfinite(lat) and math.isfinite(lng) and -90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0:
                    location_included = True
                    maps_url = f"https://www.google.com/maps?q={lat:.6f},{lng:.6f}"
                    acc_note = ''
                    try:
                        if raw_acc is not None and math.isfinite(float(raw_acc)) and float(raw_acc) > 0:
                            acc_note = f" (&plusmn;{int(round(float(raw_acc)))} m)"
                    except (TypeError, ValueError):
                        acc_note = ''
                    location_row_html = f'<p style="margin: 4px 0;"><strong>Live Location:</strong> <a href="{maps_url}" target="_blank" rel="noopener noreferrer">{lat:.6f}, {lng:.6f}</a>{acc_note}</p>'
                    location_html = f"""
                    <div style="background-color: #EFF6FF; padding: 14px 16px; border-radius: 8px; margin: 16px 0; border: 1px solid #BFDBFE;">
                        <p style="margin: 0 0 6px; font-weight: bold; color: #1E3A8A;">📍 Patient Live Location</p>
                        <p style="margin: 0 0 10px; font-size: 13px; color: #334155;">
                            <strong>Coordinates:</strong> {lat:.6f}, {lng:.6f}{acc_note}
                        </p>
                        <a href="{maps_url}" target="_blank" rel="noopener noreferrer"
                           style="display: inline-block; padding: 10px 16px; background-color: #0284c7; color: #ffffff; text-decoration: none; border-radius: 6px; font-weight: bold;">
                           View Patient Location on Google Maps
                        </a>
                        <p style="margin: 8px 0 0; font-size: 11px; color: #64748B; word-break: break-all;">{maps_url}</p>
                    </div>
                    """
        except (TypeError, ValueError):
            location_html = ''
            location_row_html = ''
            location_included = False

        subject = f"SOS Emergency Alert: {patient_full_name} needs help"

        def _build_contact_html(target):
            contact_name_safe = html_escape.escape(target['name'])
            rel_text = f" ({html_escape.escape(target['relation'])})" if target['relation'] else ''
            return f"""
            <html>
            <body style="font-family: Arial, sans-serif; padding: 20px; background-color: #f4f4f4;">
                <div style="max-width: 600px; margin: 0 auto; background-color: white; padding: 30px; border-radius: 10px; border-left: 5px solid #FF006E;">
                    <h2 style="color: #DC2626; margin-top: 0;">🚨 SOS EMERGENCY ALERT</h2>
                    <p>Dear <strong>{contact_name_safe}</strong>{rel_text},</p>
                    <p><strong>{patient_name_safe}</strong> has triggered an emergency SOS alert and may need immediate assistance.</p>
                    <div style="background-color: #f8f9fa; padding: 14px 16px; border-radius: 8px; margin: 16px 0; border: 1px solid #e9ecef;">
                        <p style="margin: 4px 0;"><strong>Patient Name:</strong> {patient_name_safe}</p>
                        <p style="margin: 4px 0;"><strong>Phone Number:</strong> {patient_phone_safe}</p>
                        <p style="margin: 4px 0;"><strong>Alert Time:</strong> {alert_time_str}</p>
                        {location_row_html}
                    </div>
                    {vitals_html}
                    {location_html}
                    <p style="color: #DC2626; font-weight: bold;">Please contact {patient_name_safe} immediately or alert local emergency services if unreachable.</p>
                    <hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;">
                    <p style="color: #999; font-size: 12px; margin-bottom: 0;">Sent to your registered Emergency Contact email via Vital Sense SOS System.</p>
                </div>
            </body>
            </html>
            """

        def _send_one_contact(target):
            try:
                ok = bool(send_email(target['email'], subject, _build_contact_html(target)))
                return target['email'], ok
            except Exception as ex:
                print(f"[ERROR] SOS email failed for {target['email']}: {ex}")
                return target['email'], False

        sent_recipients = []
        failed_count = 0
        with ThreadPoolExecutor(max_workers=min(len(contact_targets), 8)) as pool:
            for em, ok in pool.map(_send_one_contact, contact_targets):
                if ok:
                    sent_recipients.append(em)
                else:
                    failed_count += 1

        sent_count = len(sent_recipients)
        if sent_count == 0:
            return jsonify({
                'success': False,
                'sent': 0,
                'failed': failed_count,
                'recipients': [],
                'message': f'Sent to 0, failed for {failed_count}.',
            }), 502

        if failed_count > 0:
            msg = f'Sent to {sent_count}, failed for {failed_count}.'
        elif location_included:
            msg = f'SOS alert with location sent to {sent_count} emergency contact(s).'
        else:
            msg = f'SOS alert sent to {sent_count} emergency contact(s) (location unavailable).'
        return jsonify({
            'success': True,
            'sent': sent_count,
            'failed': failed_count,
            'recipients': sent_recipients,
            'locationIncluded': location_included,
            'message': msg,
        })
    except Exception as e:
        print(f"❌ SOS trigger error: {e}")
        return jsonify({'success': False, 'sent': 0, 'failed': 0, 'recipients': [], 'message': 'Failed to process SOS request'}), 500


@app.route('/api/vitals', methods=['GET'])
@login_required
def get_vitals():
    vitals = Vital.query.filter_by(user_id=session['user_id']).order_by(Vital.timestamp.desc()).limit(50).all()
    return jsonify([{
        'heartRate': v.heart_rate,
        'spo2': v.spo2,
        'stressLevel': v.stress_level,
        'stressScore': v.stress_score,
        'timestamp': v.timestamp.isoformat()
    } for v in vitals])

# ============ MEDICATIONS ROUTES ============

@app.route('/api/medications', methods=['POST'])
@login_required
def add_medication():
    try:
        data = request.json
        medication = Medication(
            user_id=session['user_id'],
            name=data.get('name'),
            dosage=data.get('dosage'),
            time=data.get('time'),
            frequency=data.get('frequency', 'daily'),
            notes=data.get('notes', '')  # Default to empty string
        )
        db.session.add(medication)
        db.session.commit()
        
        print(f"💊 Medication added: {medication.name} at {medication.time}")
        
        # Send confirmation email
        user = User.query.get(session['user_id'])
        if user.notification_settings and user.notification_settings.email_enabled:
            subject = "Medicine Reminder Added"
            html = f"""
            <html>
            <body style="font-family: Arial, sans-serif;">
                <h3 style="color: #00D9FF;">Medicine Reminder Set</h3>
                <p>You've successfully added a medicine reminder:</p>
                <p><strong>{medication.name}</strong> - {medication.dosage} at {medication.time}</p>
                <p>We'll remind you when it's time to take your medication.</p>
            </body>
            </html>
            """
            send_email_async(user.email, subject, html)
        
        return jsonify({
            'success': True,
            'data': {
                'id': medication.id,
                'name': medication.name,
                'dosage': medication.dosage,
                'time': medication.time,
                'frequency': medication.frequency,
                'notes': medication.notes
            }
        })
    except Exception as e:
        db.session.rollback()  # Rollback on error
        print(f"❌ Medication error: {str(e)}")
        return jsonify({'success': False, 'message': 'Failed to add medication'}), 500

@app.route('/api/medications', methods=['GET'])
@login_required
def get_medications():
    medications = Medication.query.filter_by(user_id=session['user_id'], status='active').all()
    return jsonify([{
        'id': m.id,
        'name': m.name,
        'dosage': m.dosage,
        'time': m.time,
        'frequency': m.frequency,
        'notes': m.notes,
        'lastTaken': m.last_taken.isoformat() if m.last_taken else None
    } for m in medications])

@app.route('/api/medications/<int:med_id>', methods=['DELETE'])
@login_required
def delete_medication(med_id):
    try:
        medication = Medication.query.filter_by(id=med_id, user_id=session['user_id']).first()
        if medication:
            db.session.delete(medication)
            db.session.commit()
            return jsonify({'success': True})
        return jsonify({'success': False, 'message': 'Medication not found'}), 404
    except Exception as e:
        db.session.rollback()
        print(f"❌ Delete medication error: {e}")
        return jsonify({'success': False, 'message': 'Failed to delete medication'}), 500

# ============ EMERGENCY CONTACTS ============

@app.route('/api/emergency-contacts', methods=['POST'])
@login_required
def add_emergency_contact():
    try:
        data = request.json
        contact = EmergencyContact(
            user_id=session['user_id'],
            name=data.get('name'),
            phone=data.get('phone'),
            email=data.get('email', ''),
            relation=data.get('relation', '')
        )
        db.session.add(contact)
        db.session.commit()

        # --- Notify the emergency contact that they have been registered ---
        user = User.query.get(session['user_id'])
        patient_name = user.full_name or user.username if user else 'a Vital Sense user'

        # Email confirmation to the emergency contact
        if contact.email and contact.email.strip():
            confirm_subject = f"You are now an Emergency Contact for {patient_name} on Vital Sense"
            confirm_html = f"""
            <html>
            <body style="font-family: Arial, sans-serif; padding: 20px; background-color: #f4f4f4;">
                <div style="max-width: 600px; margin: 0 auto; background-color: white; padding: 30px;
                            border-radius: 10px; border-left: 5px solid #FF4D4D;">
                    <h2 style="color: #FF4D4D; margin-top: 0;">🚨 Emergency Contact Registration</h2>
                    <p>Dear <strong>{contact.name}</strong>,</p>
                    <p>You have been added as an <strong>Emergency Contact</strong> ({contact.relation or 'Emergency Contact'})
                    for <strong>{patient_name}</strong> on the Vital Sense Health Monitoring platform.</p>
                    <div style="background-color: #fff5f5; padding: 15px; border-radius: 8px;
                                margin: 20px 0; border: 1px solid #ffe0e0;">
                        <p style="margin: 5px 0;">📋 <strong>What this means:</strong></p>
                        <p style="margin: 5px 0; color: #555;">If {patient_name}'s health vitals (heart rate, SpO2, or
                        stress levels) exceed safe thresholds, you will automatically receive an alert
                        via email and SMS so you can take immediate action.</p>
                    </div>
                    <p style="color: #555;">If you believe this was added in error, please contact {patient_name} directly.</p>
                    <hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;">
                    <p style="color: #999; font-size: 12px; margin-bottom: 0;">Automated notification from
                    Vital Sense Health Monitoring System.</p>
                </div>
            </body>
            </html>
            """
            send_email_async(contact.email.strip(), confirm_subject, confirm_html)
            print(f"📧 Emergency contact confirmation email sent to: {contact.email}")

        # SMS confirmation to the emergency contact's phone
        if contact.phone:
            confirm_sms = (
                f"Hi {contact.name}, you've been added as emergency contact "
                f"({contact.relation or 'Emergency Contact'}) for {patient_name} on Vital Sense. "
                f"You'll be alerted via SMS if their health vitals go critical."
            )
            send_sms_async(contact.phone, confirm_sms)
            print(f"📱 Emergency contact confirmation SMS sent to: {contact.phone}")

        return jsonify({
            'success': True,
            'data': {
                'id': contact.id,
                'name': contact.name,
                'phone': contact.phone,
                'email': contact.email or '',
                'relation': contact.relation
            }
        })
    except Exception as e:
        db.session.rollback()
        print(f"❌ Add emergency contact error: {e}")
        return jsonify({'success': False}), 500

@app.route('/api/emergency-contacts', methods=['GET'])
@login_required
def get_emergency_contacts():
    contacts = EmergencyContact.query.filter_by(user_id=session['user_id']).all()
    return jsonify([{
        'id': c.id,
        'name': c.name,
        'phone': c.phone,
        'email': c.email or '',
        'relation': c.relation
    } for c in contacts])

@app.route('/api/emergency-contacts/<int:contact_id>', methods=['DELETE'])
@login_required
def delete_emergency_contact(contact_id):
    try:
        contact = EmergencyContact.query.filter_by(id=contact_id, user_id=session['user_id']).first()
        if contact:
            db.session.delete(contact)
            db.session.commit()
            return jsonify({'success': True})
        return jsonify({'success': False, 'message': 'Contact not found'}), 404
    except Exception as e:
        db.session.rollback()
        print(f"❌ Delete emergency contact error: {e}")
        return jsonify({'success': False, 'message': 'Failed to delete contact'}), 500

# ============ PROFILE ============

@app.route('/api/profile', methods=['GET', 'PUT'])
@login_required
def profile():
    user = User.query.get(session['user_id'])
    
    if request.method == 'GET':
        return jsonify({
            'success': True,
            'profile': {
                'username': user.username,
                'email': user.email,
                'fullName': user.full_name,
                'phone': user.phone,
                'age': user.age
            }
        })
    
    elif request.method == 'PUT':
        try:
            data = request.json
            user.full_name = data.get('fullName', user.full_name)
            user.email = data.get('email', user.email)
            user.phone = data.get('phone', user.phone)
            user.age = data.get('age', user.age)
            db.session.commit()
            return jsonify({'success': True, 'message': 'Profile updated'})
        except:
            db.session.rollback()
            return jsonify({'success': False}), 500

# ============ NOTIFICATION SETTINGS ============

@app.route('/api/notifications/settings', methods=['GET', 'PUT'])
@login_required
def notification_settings():
    settings = NotificationSetting.query.filter_by(user_id=session['user_id']).first()
    
    if not settings:
        settings = NotificationSetting(user_id=session['user_id'])
        db.session.add(settings)
        db.session.commit()
    
    if request.method == 'GET':
        return jsonify({
            'email': settings.email_enabled,
            'sms': settings.sms_enabled,
            'emergency': settings.emergency_enabled
        })
    
    elif request.method == 'PUT':
        try:
            data = request.json
            settings.email_enabled = data.get('email', True)
            settings.sms_enabled = data.get('sms', True)
            settings.emergency_enabled = data.get('emergency', True)
            db.session.commit()
            return jsonify({'success': True})
        except:
            db.session.rollback()
            return jsonify({'success': False}), 500

# ============ PDF EXPORT ============

@app.route('/api/export/pdf', methods=['GET'])
@login_required
def export_pdf():
    try:
        pdf_buffer = generate_health_report_pdf(session['user_id'])
        if pdf_buffer:
            user = User.query.get(session['user_id'])
            filename = f"vital_sense_report_{user.username}_{datetime.now().strftime('%Y%m%d')}.pdf"
            return send_file(
                pdf_buffer,
                mimetype='application/pdf',
                as_attachment=True,
                download_name=filename  # Updated for Flask 2.0+
            )
        return jsonify({'success': False, 'message': 'Failed to generate PDF'}), 500
    except Exception as e:
        print(f"❌ PDF generation error: {str(e)}")
        return jsonify({'success': False, 'message': str(e)}), 500

# ============ SCHEDULED TASKS ============

def check_medication_reminders():
    """Check and send medication reminders"""
    with app.app_context():
        try:
            current_time = datetime.now().strftime('%H:%M')
            medications = Medication.query.filter_by(time=current_time, status='active').all()
            
            for medication in medications:
                user = User.query.get(medication.user_id)
                if user:
                    send_medicine_reminder(user, medication)
        except Exception as e:
            print(f"❌ Error in medication reminders: {str(e)}")

_sent_appointment_reminder_keys = set()


def send_upcoming_appointment_reminders(async_mode=True):
    """Send reminder emails for upcoming appointments (today or tomorrow) using existing scheduler."""
    with app.app_context():
        try:
            from appointments import Appointment
            today_date = datetime.now().date()
            tomorrow_date = today_date + timedelta(days=1)
            now_hhmm = datetime.now().strftime('%H:%M')

            upcoming = (
                Appointment.query
                .filter(
                    Appointment.status.in_(['Pending', 'Confirmed']),
                    Appointment.date.in_([today_date, tomorrow_date]),
                )
                .all()
            )

            sent_now = 0
            for appt in upcoming:
                if appt.date == today_date and (appt.time_slot or '') <= now_hhmm:
                    continue
                rem_key = (appt.id, appt.date.isoformat())
                if rem_key in _sent_appointment_reminder_keys:
                    continue
                user = User.query.get(appt.user_id)
                if not user:
                    continue
                dept_label = appt.department or (appt.doctor.specialization if appt.doctor else 'General Consultation')
                ok = notify_appointment_reminder(
                    user=user,
                    hospital=appt.hospital,
                    department=dept_label,
                    appointment=appt,
                    doctor=appt.doctor,
                    async_mode=async_mode,
                )
                if ok:
                    _sent_appointment_reminder_keys.add(rem_key)
                    sent_now += 1
            return sent_now
        except Exception as e:
            print(f"❌ Error in upcoming appointment reminders: {e}")
            return 0


# Schedule medication checks every minute and upcoming appointment reminders every hour
schedule.every(1).minute.do(check_medication_reminders)
schedule.every(60).minutes.do(send_upcoming_appointment_reminders)

def run_scheduler():
    """Run scheduled tasks in background"""
    while True:
        try:
            schedule.run_pending()
        except Exception as e:
            print(f"❌ Scheduler error: {str(e)}")
        time.sleep(60)

# ============ INITIALIZATION ============

def init_db():
    """Initialize database"""
    with app.app_context():
        db.create_all()
        print("✅ Database initialized")

# ============ MAIN ============

# NOTE: removed the "__main__" runtime block that started the scheduler and called app.run.
# Initialization and server start are now handled by run.py
# ====== Frontend routes — always render templates from templates/ ======
@app.route('/')
def index():
	# If user authenticated, render dashboard; otherwise render login
	if 'user_id' in session:
		try:
			return render_template('index.html')
		except Exception:
			return app.send_static_file('index.html')
	else:
		try:
			return render_template('auth.html')
		except Exception:
			return app.send_static_file('auth.html')

@app.route('/auth.html')
def auth():
	# If already logged in, send to dashboard
	if 'user_id' in session:
		try:
			return render_template('index.html')
		except Exception:
			return app.send_static_file('index.html')
	try:
		return render_template('auth.html')
	except Exception:
		return app.send_static_file('auth.html')

@app.route('/index.html')
def dashboard():
	# protect direct index.html access by checking session; if not authenticated send login
	if 'user_id' in session:
		try:
			return render_template('index.html')
		except Exception:
			return app.send_static_file('index.html')
	return render_template('auth.html') if app.template_folder else app.send_static_file('auth.html')


# ============ ANALYTICS / REMINDERS ENDPOINTS ============

@app.route('/api/analytics/weekly', methods=['GET'])
@login_required
def analytics_weekly():
    """Return weekly summary and generated health goals for the logged-in user."""
    try:
        user_id = session['user_id']
        week_ago = datetime.now() - timedelta(days=7)
        weekly_vitals = Vital.query.filter(
            Vital.user_id == user_id,
            Vital.timestamp >= week_ago
        ).order_by(Vital.timestamp.desc()).all()

        if not weekly_vitals:
            return jsonify({'totalReadings': 0, 'goals': [], 'averages': {}})

        total = len(weekly_vitals)
        avg_hr = sum(v.heart_rate for v in weekly_vitals) / total
        avg_spo2 = sum(v.spo2 for v in weekly_vitals) / total
        avg_stress = sum(v.stress_level for v in weekly_vitals) / total

        # Determine trend (compare newest vs oldest stress_score)
        trend = 'Monitor'
        if total > 1:
            newest = weekly_vitals[0]
            oldest = weekly_vitals[-1]
            if (newest.stress_score or 0) < (oldest.stress_score or 0):
                trend = 'Improving'
            else:
                trend = 'Monitor'

        # Generate simple actionable goals based on latest metrics
        latest = weekly_vitals[0]
        goals = []
        if latest.heart_rate > 100:
            goals.append('Maintain heart rate between 60-100 bpm via exercise and relaxation')
        if latest.spo2 < 95:
            goals.append('Practice breathing exercises and consult a healthcare provider if low SpO2 persists')
        if latest.stress_level > 5:
            goals.append('Reduce stress: try meditation, short walks, or breathing breaks daily')
        if not goals:
            goals.append('Keep logging vitals daily and maintain current routine')

        return jsonify({
            'totalReadings': total,
            'averages': {
                'heartRate': round(avg_hr, 1),
                'spo2': round(avg_spo2, 1),
                'stress': round(avg_stress, 1),
                'trend': trend
            },
            'goals': goals
        })
    except Exception as e:
        print(f"❌ analytics_weekly error: {e}")
        return jsonify({'error': 'Failed to compute weekly analytics'}), 500

@app.route('/api/reminders/weekly', methods=['GET'])
@login_required
def reminders_weekly():
    """Return upcoming medication reminders for the next 7 days for the logged-in user."""
    try:
        user_id = session['user_id']
        meds = Medication.query.filter_by(user_id=user_id, status='active').all()
        today = datetime.now().date()
        next_days = [today + timedelta(days=i) for i in range(7)]
        occurrences = []

        for med in meds:
            freq = (med.frequency or 'daily').lower()
            # assume med.time stored as "HH:MM"
            for day in next_days:
                include = False
                if freq in ('daily', 'twice', 'thrice'):
                    include = True
                elif freq == 'weekly':
                    # include if same weekday as created_at (fallback to today if missing)
                    created_weekday = med.created_at.weekday() if med.created_at else today.weekday()
                    if day.weekday() == created_weekday:
                        include = True

                if include:
                    occurrences.append({
                        'date': day.isoformat(),
                        'time': med.time,
                        'name': med.name,
                        'dosage': med.dosage,
                        'frequency': med.frequency
                    })

        # sort occurrences by date/time
        def keyfn(o):
            return (o['date'], o['time'] or '')
        occurrences.sort(key=keyfn)

        return jsonify({'upcoming': occurrences})
    except Exception as e:
        print(f"❌ reminders_weekly error: {e}")
        return jsonify({'error': 'Failed to compute reminders'}), 500

# ============ ADD: ROUTES TO RENDER PAGES ============
@app.route('/health-goals')
def health_goals_page():
    if 'user_id' in session:
        try:
            return render_template('health_goals.html')
        except Exception:
            return app.send_static_file('health_goals.html')
    return render_template('auth.html') if app.template_folder else app.send_static_file('auth.html')


def _get_runtime_openai_client():
    """Return active (client, api_key), hot-reloading .env when not in test mode."""
    global OPENAI_API_KEY, client
    if not app.config.get('TESTING'):
        try:
            from dotenv import load_dotenv
            env_file = os.path.join(os.path.abspath(os.path.dirname(__file__)), '.env')
            if os.path.isfile(env_file):
                load_dotenv(env_file, override=True)
        except Exception:
            pass
        fresh_key = (os.getenv('OPENAI_API_KEY') or '').strip()
        if fresh_key and fresh_key != (OPENAI_API_KEY or '').strip():
            OPENAI_API_KEY = fresh_key
            try:
                client = OpenAI(api_key=fresh_key)
            except Exception as exc:
                print(f"❌ OpenAI client initialization error: {exc.__class__.__name__}")
                client = None
        elif not fresh_key:
            OPENAI_API_KEY = ''
            client = None
    return client, (OPENAI_API_KEY or '').strip()


@app.route('/api/chat', methods=['POST'])
def ai_chat():
    """Multilingual AI wellness chatbot endpoint.
    Accepts JSON: { message: str, target_lang?: 'en'|'es'|'fr'|'hi'|... }
    """
    try:
        active_client, active_key = _get_runtime_openai_client()
        # If OpenAI key/client not configured, return a mock fallback for testing
        if not active_key or not active_client:
            mock_reply = (
                "Hello — this is a mock Vital Sense response because the OpenAI API key is not configured. "
                "Quick wellness tip: keep a consistent sleep schedule, stay hydrated, and take short walks every hour."
            )
            return jsonify({'reply': mock_reply, 'mock': True})

        data = request.get_json(force=True) or {}
        message = (data.get('message') or '').strip()
        target_lang = (data.get('target_lang') or '').strip().lower()
        via_voice = bool(data.get('via_voice'))
        if not message:
            return jsonify({'error': 'message is required'}), 400

        # Optionally include latest vitals for personalization if user is logged in
        user_context = ''
        if 'user_id' in session:
            user = User.query.get(session['user_id'])
            latest = Vital.query.filter_by(user_id=session['user_id']).order_by(Vital.timestamp.desc()).first()
            if user:
                user_context += f"User name: {user.full_name or user.username}. "
            if latest:
                user_context += f"Latest vitals — HR: {latest.heart_rate} bpm, SpO2: {latest.spo2}%, Stress: {latest.stress_level}/10."

        system_prompt = (
            "You are Vital Sense, an empathetic AI wellness assistant that provides concise, evidence-based wellness recommendations, "
            "safely and non-diagnostically. Never give definitive medical diagnoses and remind users to consult a healthcare professional for medical decisions. "
            "When asked, provide actionable tips about sleep, stress, exercise, medication adherence, and healthy habits."
        )
        if target_lang == 'te':
            system_prompt += " Always reply strictly in Telugu using native Telugu script (తెలుగు), never English transliteration."
        elif target_lang == 'hi':
            system_prompt += " Always reply strictly in Hindi using native Devanagari script (हिन्दी), never Romanized Hindi."
        elif target_lang == 'en':
            system_prompt += " Always reply in clear English."
        elif target_lang:
            system_prompt += f" Always respond in the language code '{target_lang}' using its native script."
        else:
            system_prompt += " Detect the user's language and reply in the exact same language and native script (such as English, Telugu తెలుగు, or Hindi हिन्दी) that the user wrote or spoke in."

        if via_voice:
            system_prompt += " The user asked via voice: keep your reply brief (2 to 4 short, conversational sentences) so it is easy to listen to aloud."

        # Build messages for chat completion
        messages = [
            { 'role': 'system', 'content': system_prompt },
        ]
        if user_context:
            messages.append({ 'role': 'system', 'content': f'Personalization context: {user_context}' })
        messages.append({ 'role': 'user', 'content': message })

        # Call OpenAI using the v1 `OpenAI` client with automatic fallback away from deprecated models
        import traceback
        try:
            primary_model = (os.getenv('OPENAI_MODEL') or 'gpt-4o-mini').strip() or 'gpt-4o-mini'
            candidate_models = []
            for m in (primary_model, 'gpt-4o-mini', 'gpt-4.1-mini', 'gpt-4o'):
                if m and m not in candidate_models:
                    candidate_models.append(m)

            resp = None
            last_not_found = None
            for idx, model_name in enumerate(candidate_models):
                try:
                    resp = active_client.chat.completions.create(
                        model=model_name,
                        messages=messages,
                        max_tokens=500,
                        temperature=0.7
                    )
                    break
                except Exception as model_err:
                    err_str = str(model_err).lower()
                    is_missing_model = (
                        model_err.__class__.__name__ == 'NotFoundError'
                        or getattr(model_err, 'status_code', None) == 404
                        or 'deprecated' in err_str
                        or 'model_not_found' in err_str
                    )
                    if is_missing_model and idx < len(candidate_models) - 1:
                        last_not_found = model_err
                        print(f"⚠️ Model {model_name} unavailable/deprecated; trying next fallback model...")
                        continue
                    raise

            if resp is None and last_not_found is not None:
                raise last_not_found

            reply = ''
            if resp and getattr(resp, 'choices', None):
                first = resp.choices[0]
                content = None
                try:
                    # try attribute-style access
                    content = first.message.content
                except Exception:
                    try:
                        # fallback to dict-style
                        content = first['message']['content']
                    except Exception:
                        content = None
                if content:
                    reply = content.strip()

            # If we got an empty reply, surface a clear message
            if not reply:
                print("❌ ai_chat: OpenAI returned no reply (empty content). Full response:", repr(resp))
                return jsonify({'error': 'AI chat returned no content from model.'}), 502

            return jsonify({'reply': reply})
        except Exception as e:
            tb = traceback.format_exc()
            print(f"❌ ai_chat exception: {e}\n{tb}")
            # Redact potential API keys from the error message before returning
            err_type = e.__class__.__name__
            err_msg = str(e)
            err_msg = re.sub(r"(sk-[A-Za-z0-9\-_]+|gsk_[A-Za-z0-9\-_]+)", "<REDACTED_API_KEY>", err_msg)
            status_code = getattr(e, 'status_code', None) or 500
            if status_code == 401 or 'authentication' in err_type.lower():
                guidance = "OpenAI authentication failed. Ensure a valid OPENAI_API_KEY is set in your .env and restart the app."
                http_status = 401
            elif status_code == 429 or 'ratelimit' in err_type.lower() or 'credit' in err_msg.lower() or 'quota' in err_msg.lower():
                guidance = "OpenAI API credits/quota exhausted (no credits remaining). Add billing credits at platform.openai.com/settings/organization/billing/ to enable live AI responses."
                http_status = 429
            else:
                guidance = f"AI chat failed ({err_type}). Check your OPENAI_MODEL and OpenAI account status."
                http_status = 500
            return jsonify({'error': 'AI chat failed to generate a response', 'detail': f"{err_type}: {err_msg}", 'guidance': guidance}), http_status
    except Exception as e:
        print(f"❌ ai_chat error: {e}")
        return jsonify({'error': 'AI chat failed to generate a response'}), 500


# ============ MISSING ENDPOINTS ============

@app.route('/api/analytics/goals', methods=['GET'])
@login_required
def analytics_goals():
    """Return personalized health goals based on latest vitals."""
    try:
        user_id = session['user_id']
        latest = Vital.query.filter_by(user_id=user_id).order_by(Vital.timestamp.desc()).first()

        goals = []
        if latest:
            if latest.heart_rate > 100:
                goals.append('Maintain heart rate between 60-100 bpm via exercise and relaxation')
            if latest.spo2 < 95:
                goals.append('Practice breathing exercises and consult a healthcare provider if low SpO2 persists')
            if latest.stress_level > 5:
                goals.append('Reduce stress: try meditation, short walks, or breathing breaks daily')
        if not goals:
            goals.append('Keep logging vitals daily and maintain current routine')
        goals.append('Log vitals daily for consistent monitoring')
        goals.append('Take medications on time as prescribed')
        goals.append('Maintain healthy diet and exercise routine')

        return jsonify({'goals': goals})
    except Exception as e:
        print(f"❌ analytics_goals error: {e}")
        return jsonify({'error': 'Failed to compute goals'}), 500


@app.route('/api/reminders/today', methods=['GET'])
@login_required
def reminders_today():
    """Return medication reminders for today for the logged-in user."""
    try:
        user_id = session['user_id']
        meds = Medication.query.filter_by(user_id=user_id, status='active').all()
        today_list = []

        for med in meds:
            freq = (med.frequency or 'daily').lower()
            # Daily, twice, thrice all happen today; weekly only on matching day
            if freq in ('daily', 'twice', 'thrice'):
                today_list.append({
                    'time': med.time,
                    'name': med.name,
                    'dosage': med.dosage,
                    'frequency': med.frequency
                })
            elif freq == 'weekly':
                today_weekday = datetime.now().weekday()
                created_weekday = med.created_at.weekday() if med.created_at else today_weekday
                if today_weekday == created_weekday:
                    today_list.append({
                        'time': med.time,
                        'name': med.name,
                        'dosage': med.dosage,
                        'frequency': med.frequency
                    })

        today_list.sort(key=lambda o: o['time'] or '')
        return jsonify({'today': today_list})
    except Exception as e:
        print(f"❌ reminders_today error: {e}")
        return jsonify({'error': 'Failed to compute today reminders'}), 500


@app.route('/today-reminders')
def today_reminders_page():
    if 'user_id' in session:
        try:
            return render_template('today_reminders.html')
        except Exception:
            return app.send_static_file('today_reminders.html')
    return render_template('auth.html') if app.template_folder else app.send_static_file('auth.html')


from appointments import appointments_bp; app.register_blueprint(appointments_bp)
from staff import staff_bp; app.register_blueprint(staff_bp)
from medication_reminders import medication_reminders_bp; app.register_blueprint(medication_reminders_bp)
from voice import voice_bp; app.register_blueprint(voice_bp)
from gemini_assistant import gemini_ai_bp; app.register_blueprint(gemini_ai_bp)

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    port = int(os.getenv('PORT', 5001))
    print(f"Starting Vital Sense on http://127.0.0.1:{port}")
    app.run(debug=True, port=port)
