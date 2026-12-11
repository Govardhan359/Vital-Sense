# ============================================
# VITAL SENSE - SEED HOSPITALS FROM JSON
# File: seed_hospitals.py
# ============================================

import sys

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

from app import app, db
from appointments import Hospital, seed_hospitals_from_json


def main():
    with app.app_context():
        db.create_all()
        inserted = seed_hospitals_from_json()
        if inserted > 0:
            print(f'✅ Seeded {inserted} hospitals from data/hospitals_seed.json.')
        else:
            existing_count = Hospital.query.count()
            print(f'ℹ️ Hospitals table already has {existing_count} record(s); skipping seed.')


if __name__ == '__main__':
    main()
