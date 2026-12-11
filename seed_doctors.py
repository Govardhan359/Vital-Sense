# ============================================
# VITAL SENSE - SEED SAMPLE DOCTORS
# File: seed_doctors.py
# ============================================

import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

from app import app, db
from appointments import Doctor, seed_doctors


def main():
    with app.app_context():
        # Safely create any missing tables without modifying existing tables/data
        db.create_all()

        inserted = seed_doctors()
        if inserted > 0:
            print(f"✅ Seeded {inserted} sample doctors into the database.")
        else:
            existing_count = Doctor.query.count()
            print(f"ℹ️ Doctors table already has {existing_count} record(s); skipping seed.")


if __name__ == '__main__':
    main()
