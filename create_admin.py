# ============================================
# VITAL SENSE - CREATE INITIAL ADMIN ACCOUNT
# File: create_admin.py
# ============================================

import os
import sys

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

from werkzeug.security import generate_password_hash
from app import app, db, User, NotificationSetting


def main():
    username = (os.getenv('ADMIN_USERNAME') or '').strip()
    email = (os.getenv('ADMIN_EMAIL') or '').strip()
    password = os.getenv('ADMIN_PASSWORD') or ''
    full_name = (os.getenv('ADMIN_FULL_NAME') or 'Hospital System Admin').strip()

    if not username or not email or not password:
        print('❌ Missing admin credentials in .env!')
        print('Please add the following variables to your .env file before running this script:')
        print('  ADMIN_USERNAME=admin')
        print('  ADMIN_EMAIL=admin@vitalsense.local')
        print('  ADMIN_PASSWORD=<strong-password>')
        sys.exit(1)

    if len(password) < 6:
        print('❌ ADMIN_PASSWORD must be at least 6 characters long.')
        sys.exit(1)

    with app.app_context():
        db.create_all()

        existing_user = User.query.filter(
            (User.username == username) | (User.email == email)
        ).first()

        if existing_user:
            if getattr(existing_user, 'role', 'patient') == 'admin':
                print(f"ℹ️ Admin account '{existing_user.username}' already exists.")
                return
            print(
                f"❌ A non-admin account already uses username '{existing_user.username}' "
                f"or email '{existing_user.email}'. Choose distinct ADMIN_USERNAME / ADMIN_EMAIL in .env."
            )
            sys.exit(1)

        admin_user = User(
            username=username,
            email=email,
            password_hash=generate_password_hash(password),
            full_name=full_name,
            role='admin',
        )
        db.session.add(admin_user)
        db.session.flush()

        db.session.add(NotificationSetting(user_id=admin_user.id))
        db.session.commit()
        print(f"✅ Admin account '{username}' created successfully (role='admin').")


if __name__ == '__main__':
    main()
