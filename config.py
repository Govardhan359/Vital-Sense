import os
from datetime import timedelta
# pyrefly: ignore [missing-import]
from dotenv import load_dotenv, find_dotenv

basedir = os.path.abspath(os.path.dirname(__file__))
_preset_db_uri = os.environ.get('SQLALCHEMY_DATABASE_URI')
# Reload .env with override=True so updated keys (e.g. OPENAI_API_KEY) take effect across Flask reloads
dotenv_path = find_dotenv()
if dotenv_path:
	load_dotenv(dotenv_path, override=True)
else:
	load_dotenv(os.path.join(basedir, '.env'), override=True)
if _preset_db_uri:
	os.environ['SQLALCHEMY_DATABASE_URI'] = _preset_db_uri

class Config:
	# Flask / SQLAlchemy
	SECRET_KEY = os.getenv('SECRET_KEY', 'vital-sense-secret-key-2024-secure-flask')
	SQLALCHEMY_DATABASE_URI = os.getenv('SQLALCHEMY_DATABASE_URI', f"sqlite:///{os.path.join(basedir, 'vital_sense.db')}")
	SQLALCHEMY_TRACK_MODIFICATIONS = False
	PERMANENT_SESSION_LIFETIME = timedelta(days=int(os.getenv('SESSION_DAYS', '1')))

	# Folders
	STATIC_FOLDER = os.getenv('STATIC_FOLDER', os.path.join(basedir, 'static'))
	TEMPLATES_FOLDER = os.getenv('TEMPLATES_FOLDER', os.path.join(basedir, 'templates'))

	# Email (Gmail SMTP using MAIL_USERNAME / MAIL_PASSWORD from .env)
	EMAIL_CONFIG = {
		'SMTP_SERVER': os.getenv('MAIL_SERVER') or os.getenv('SMTP_SERVER', 'smtp.gmail.com'),
		'SMTP_PORT': int(os.getenv('MAIL_PORT') or os.getenv('SMTP_PORT', 587)),
		'SMTP_USERNAME': os.getenv('MAIL_USERNAME') or os.getenv('SMTP_USERNAME'),
		'SMTP_PASSWORD': os.getenv('MAIL_PASSWORD') or os.getenv('SMTP_PASSWORD'),
		'FROM_EMAIL': os.getenv('MAIL_USERNAME') or os.getenv('FROM_EMAIL') or os.getenv('SMTP_USERNAME')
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
