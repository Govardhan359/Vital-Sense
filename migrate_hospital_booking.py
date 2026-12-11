# ============================================
# VITAL SENSE - SAFE HOSPITAL BOOKING MIGRATION
# File: migrate_hospital_booking.py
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


def is_appointments_migrated(conn):
    cur = conn.cursor()
    tables = {row[0] for row in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if 'appointments' not in tables:
        return True

    cols = {row[1]: row for row in cur.execute('PRAGMA table_info(appointments)').fetchall()}
    # PRAGMA table_info returns: (cid, name, type, notnull, dflt_value, pk)
    has_hospital_id = 'hospital_id' in cols
    has_department = 'department' in cols
    doctor_nullable = ('doctor_id' in cols) and (cols['doctor_id'][3] == 0)
    reason_nullable = ('reason' in cols) and (cols['reason'][3] == 0)

    idx_names = {row[1] for row in cur.execute("PRAGMA index_list('appointments')").fetchall()}
    has_new_index = 'uq_user_hospital_dept_date_slot_active' in idx_names

    return has_hospital_id and has_department and doctor_nullable and reason_nullable and has_new_index


def ensure_hospital_tables(conn):
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS hospitals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name VARCHAR(160) NOT NULL,
            address VARCHAR(255) NOT NULL,
            city VARCHAR(100) NOT NULL,
            latitude FLOAT NOT NULL,
            longitude FLOAT NOT NULL,
            phone VARCHAR(30),
            is_active BOOLEAN NOT NULL DEFAULT 1
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS hospital_departments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            hospital_id INTEGER NOT NULL REFERENCES hospitals(id),
            department VARCHAR(80) NOT NULL,
            opd_days VARCHAR(120) NOT NULL DEFAULT 'Mon,Tue,Wed,Thu,Fri,Sat',
            opd_start_time VARCHAR(10) NOT NULL DEFAULT '09:00',
            opd_end_time VARCHAR(10) NOT NULL DEFAULT '17:00',
            slot_duration_minutes INTEGER NOT NULL DEFAULT 30,
            max_per_slot INTEGER NOT NULL DEFAULT 3,
            CONSTRAINT uq_hospital_department UNIQUE (hospital_id, department)
        )
    """)
    conn.commit()


def migrate_appointments_table(db_path):
    if not os.path.exists(db_path):
        print('ℹ️ Database file does not exist yet; db.create_all() will initialize all tables.')
        return

    conn = sqlite3.connect(db_path)
    try:
        ensure_hospital_tables(conn)

        if is_appointments_migrated(conn):
            print('ℹ️ appointments table is already migrated for hospital booking; nothing to change.')
            return

        cur = conn.cursor()
        cols = {row[1] for row in cur.execute('PRAGMA table_info(appointments)').fetchall()}
        tables = {row[0] for row in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}

        cur.execute('PRAGMA foreign_keys = OFF')
        cur.execute('BEGIN')

        cur.execute('DROP TABLE IF EXISTS appointments_new')
        cur.execute("""
            CREATE TABLE appointments_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                hospital_id INTEGER REFERENCES hospitals(id),
                department VARCHAR(80),
                doctor_id INTEGER REFERENCES doctors(id),
                date DATE NOT NULL,
                time_slot VARCHAR(10) NOT NULL,
                reason TEXT,
                status VARCHAR(20) NOT NULL DEFAULT 'Pending',
                created_at DATETIME
            )
        """)

        if 'hospital_id' in cols and 'department' in cols:
            cur.execute("""
                INSERT INTO appointments_new (id, user_id, hospital_id, department, doctor_id, date, time_slot, reason, status, created_at)
                SELECT id, user_id, hospital_id, department, doctor_id, date, time_slot, reason, status, created_at
                FROM appointments
            """)
        elif 'doctors' in tables:
            cur.execute("""
                INSERT INTO appointments_new (id, user_id, hospital_id, department, doctor_id, date, time_slot, reason, status, created_at)
                SELECT a.id, a.user_id, NULL, d.specialization, a.doctor_id, a.date, a.time_slot, a.reason, a.status, a.created_at
                FROM appointments a
                LEFT JOIN doctors d ON d.id = a.doctor_id
            """)
        else:
            cur.execute("""
                INSERT INTO appointments_new (id, user_id, hospital_id, department, doctor_id, date, time_slot, reason, status, created_at)
                SELECT id, user_id, NULL, NULL, doctor_id, date, time_slot, reason, status, created_at
                FROM appointments
            """)

        copied_count = cur.execute('SELECT COUNT(*) FROM appointments_new').fetchone()[0]
        cur.execute('DROP TABLE appointments')
        cur.execute('ALTER TABLE appointments_new RENAME TO appointments')
        cur.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_user_hospital_dept_date_slot_active
            ON appointments (user_id, hospital_id, department, date, time_slot)
            WHERE status != 'Cancelled' AND hospital_id IS NOT NULL
        """)

        conn.commit()
        cur.execute('PRAGMA foreign_keys = ON')
        print(f'✅ Rebuilt appointments table cleanly and copied {copied_count} existing row(s).')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main():
    db_path = resolve_sqlite_path(Config.SQLALCHEMY_DATABASE_URI)
    backup_database(db_path)
    migrate_appointments_table(db_path)

    from app import app, db
    import appointments  # noqa: F401

    with app.app_context():
        db.create_all()
        print('✅ Verified all database tables via db.create_all().')


if __name__ == '__main__':
    main()
