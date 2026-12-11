# ============================================
# VITAL SENSE - SAFE HOSPITAL ID MIGRATION
# File: migrate_add_hospital_id.py
# ============================================

import os
import secrets
import shutil
import sqlite3
import sys
from datetime import datetime

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

from config import Config

KNOWN_TEST_HOSPITAL_IDS = {
    'city care multispeciality hospital': 'HOSP-CITY01',
    'sunrise heart & neuro institute': 'HOSP-SUNR02',
    'apex jubilee medical center': 'HOSP-APEX03',
}


def resolve_sqlite_path(db_uri):
    if not db_uri or not db_uri.startswith('sqlite:///'):
        raise RuntimeError(f'Unsupported database URI for SQLite migration: {db_uri}')
    return db_uri.replace('sqlite:///', '', 1)


def backup_database(db_path):
    if not os.path.exists(db_path):
        print(f'ℹ️ Database file not found at {db_path}; skipping backup.')
        return None

    basedir = os.path.abspath(os.path.dirname(__file__))
    backup_dir = os.path.join(basedir, 'instance', 'backups')
    os.makedirs(backup_dir, exist_ok=True)
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_path = os.path.join(backup_dir, f'vital_sense_backup_{timestamp}.db')
    shutil.copy2(db_path, backup_path)
    print(f'✅ Database backed up to: {backup_path}')
    return backup_path


def migrate_staff_hospital_id(db_path):
    if not os.path.exists(db_path):
        return

    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        tables = {row[0] for row in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if 'staff_profiles' not in tables:
            print('ℹ️ staff_profiles table does not exist yet; db.create_all() will create it.')
            return

        cols = [row[1] for row in cur.execute('PRAGMA table_info(staff_profiles)').fetchall()]
        if 'hospital_id' not in cols:
            cur.execute('ALTER TABLE staff_profiles ADD COLUMN hospital_id VARCHAR(32)')
            print("✅ Added 'hospital_id' column to 'staff_profiles'.")
        else:
            print('ℹ️ staff_profiles.hospital_id column already exists.')

        # Backfill any rows missing hospital_id
        existing_ids = {
            row[0] for row in cur.execute(
                "SELECT hospital_id FROM staff_profiles WHERE hospital_id IS NOT NULL AND hospital_id != ''"
            ).fetchall()
        }
        missing_rows = cur.execute(
            "SELECT id, hospital_name_normalized FROM staff_profiles WHERE hospital_id IS NULL OR hospital_id = ''"
        ).fetchall()

        for row_id, norm_name in missing_rows:
            preferred = KNOWN_TEST_HOSPITAL_IDS.get((norm_name or '').strip().lower())
            if preferred and preferred not in existing_ids:
                hid = preferred
            else:
                hid = f"HOSP-{secrets.token_hex(3).upper()}"
                while hid in existing_ids:
                    hid = f"HOSP-{secrets.token_hex(3).upper()}"
            existing_ids.add(hid)
            cur.execute('UPDATE staff_profiles SET hospital_id = ? WHERE id = ?', (hid, row_id))
            print(f'✅ Assigned hospital_id {hid} to staff_profiles id={row_id}')

        cur.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS ix_staff_profiles_hospital_id
            ON staff_profiles (hospital_id)
        """)
        conn.commit()
    finally:
        conn.close()


def main():
    db_path = resolve_sqlite_path(Config.SQLALCHEMY_DATABASE_URI)
    backup_database(db_path)
    migrate_staff_hospital_id(db_path)

    from app import app, db
    import staff  # noqa: F401

    with app.app_context():
        db.create_all()
        print('✅ Verified all tables via db.create_all().')


if __name__ == '__main__':
    main()
