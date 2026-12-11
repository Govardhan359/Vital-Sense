import os
from datetime import timedelta
# pyrefly: ignore [missing-import]
from dotenv import load_dotenv, find_dotenv

basedir = os.path.abspath(os.path.dirname(__file__))
# Use find_dotenv to locate a .env file in the project tree if present;
# fall back to the file next to this module for stricter environments.
dotenv_path = find_dotenv()
if dotenv_path:
	load_dotenv(dotenv_path)
else:
	load_dotenv(os.path.join(basedir, '.env'))

class Config:
	# Flask / SQLAlchemy
	SECRET_KEY = os.getenv('SECRET_KEY', 'vital-sense-secret-key-2024-secure-flask')
	SQLALCHEMY_DATABASE_URI = os.getenv('SQLALCHEMY_DATABASE_URI', f"sqlite:///{os.path.join(basedir, 'vital_sense.db')}")
	SQLALCHEMY_TRACK_MODIFICATIONS = False
	PERMANENT_SESSION_LIFETIME = timedelta(days=int(os.getenv('SESSION_DAYS', '1')))

	# Folders
	STATIC_FOLDER = os.getenv('STATIC_FOLDER', os.path.join(basedir, 'static'))
	TEMPLATES_FOLDER = os.getenv('TEMPLATES_FOLDER', os.path.join(basedir, 'templates'))

	# Email
	EMAIL_CONFIG = {
		'SMTP_SERVER': os.getenv('SMTP_SERVER', 'smtp.gmail.com'),
		'SMTP_PORT': int(os.getenv('SMTP_PORT', 587)),
		'SMTP_USERNAME': os.getenv('SMTP_USERNAME'),
		'SMTP_PASSWORD': os.getenv('SMTP_PASSWORD'),
		'FROM_EMAIL': os.getenv('FROM_EMAIL')
	}

	# Resend Email API (used automatically when RESEND_API_KEY is set)
	RESEND_CONFIG = {
		'API_URL': os.getenv('RESEND_API_URL', 'https://api.resend.com/emails'),
		'API_KEY': os.getenv('RESEND_API_KEY'),
		'FROM_EMAIL': os.getenv('RESEND_FROM_EMAIL') or os.getenv('FROM_EMAIL') or 'onboarding@resend.dev'
	}

	# Twilio
	TWILIO_CONFIG = {
		'ACCOUNT_SID': os.getenv('TWILIO_ACCOUNT_SID'),
		'AUTH_TOKEN': os.getenv('TWILIO_AUTH_TOKEN'),
		'PHONE_NUMBER': os.getenv('TWILIO_PHONE_NUMBER')
	}

	# Telegram
	TELEGRAM_CONFIG = {
		'BOT_TOKEN': os.getenv('TELEGRAM_BOT_TOKEN'),
		'CHAT_ID': os.getenv('TELEGRAM_CHAT_ID')
	}
