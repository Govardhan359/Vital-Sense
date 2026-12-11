# ============================================
# VITAL SENSE - SAFE ROLE MIGRATION SCRIPT
# File: migrate_add_roles.py
# ============================================

import os
import shutil
import sqlite3
import sys
from datetime import datetime

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

from config import Config


def resolve_sqlite_path(db_uri):
    if not db_uri or not db_uri.startswith('sqlite:///'):
        raise RuntimeError(f'Unsupported database URI for SQLite migration: {db_uri}')
    return db_uri.replace('sqlite:///', '', 1)


def backup_database(db_path):
    if not os.path.exists(db_path):
        print(f'ℹ️ Database file not found at {db_path}; skipping backup (will be created).')
        return None

    basedir = os.path.abspath(os.path.dirname(__file__))
    backup_dir = os.path.join(basedir, 'instance', 'backups')
    os.makedirs(backup_dir, exist_ok=True)
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_path = os.path.join(backup_dir, f'vital_sense_backup_{timestamp}.db')
    shutil.copy2(db_path, backup_path)
    print(f'✅ Database backed up to: {backup_path}')
    return backup_path


def ensure_role_column(db_path):
    if not os.path.exists(db_path):
        return

    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        tables = {row[0] for row in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if 'users' not in tables:
            print('ℹ️ users table does not exist yet; db.create_all() will create it with role column.')
            return

        cols = [row[1] for row in cur.execute('PRAGMA table_info(users)').fetchall()]
        if 'role' in cols:
            print('ℹ️ users.role column already exists; skipping ALTER TABLE.')
        else:
            cur.execute("ALTER TABLE users ADD COLUMN role VARCHAR(20) NOT NULL DEFAULT 'patient'")
            cur.execute("UPDATE users SET role = 'patient' WHERE role IS NULL OR role = ''")
            conn.commit()
            print("✅ Added 'role' column to 'users' table (existing users set to 'patient').")
    finally:
        conn.close()


def main():
    db_path = resolve_sqlite_path(Config.SQLALCHEMY_DATABASE_URI)
    backup_database(db_path)
    ensure_role_column(db_path)

    # Import app & staff after column exists so db.create_all() safely creates staff_profiles
    from app import app, db
    import staff  # noqa: F401

    with app.app_context():
        db.create_all()
        print('✅ Verified all tables (including staff_profiles) via db.create_all().')


if __name__ == '__main__':
    main()
