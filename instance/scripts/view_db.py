import os
import sys

# Prepend project root to sys.path so "from app import ..." works when running this script directly
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app import app, db
from sqlalchemy import inspect

def main():
    print("Using SQLALCHEMY_DATABASE_URI =", app.config.get('SQLALCHEMY_DATABASE_URI'))
    with app.app_context():
        inspector = inspect(db.engine)
        tables = inspector.get_table_names()
        if not tables:
            print("No tables found.")
            return
        print("Tables:", tables)
        for tbl in tables:
            print(f"\n--- {tbl} (up to 10 rows) ---")
            cols = [c['name'] for c in inspector.get_columns(tbl)]
            rows = db.session.execute(f"SELECT * FROM {tbl} LIMIT 10").fetchall()
            if not rows:
                print("(no rows)")
                continue
            for r in rows:
                # convert Row to mapping-safe dict
                try:
                    mapping = dict(r._mapping)
                except Exception:
                    mapping = dict(zip(cols, r))
                print(mapping)

if __name__ == '__main__':
    main()
