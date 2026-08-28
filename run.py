import os
import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

from threading import Thread
from app import app, init_db, run_scheduler

def main():
	# Initialize DB (creates tables)
	init_db()

	# Start scheduler in background thread
	scheduler_thread = Thread(target=run_scheduler, daemon=True)
	scheduler_thread.start()

	port = int(os.getenv('PORT', 5001))
	print(f"💓 Starting Vital Sense (development server) on http://127.0.0.1:{port}")
	print("debug console running successfully")
	try:
		app.run(debug=True, port=port)
	except OSError as e:
		if "Address already in use" in str(e):
			print(f"⚠️ Port {port} is in use. Trying port {port + 1}...")
			app.run(debug=True, port=port + 1)
		else:
			raise e

if __name__ == '__main__':
	main()

