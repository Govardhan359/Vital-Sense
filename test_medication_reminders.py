"""Automated test suite for Medication Reminders & n8n Cloud integration."""

import os
import sys
import tempfile
import shutil
from datetime import date, datetime, timedelta
from unittest.mock import patch
from werkzeug.security import generate_password_hash

WORKSPACE = os.path.abspath(os.path.dirname(__file__))
sys.path.insert(0, WORKSPACE)

temp_dir = tempfile.mkdtemp(prefix="vitalsense_medrem_test_")
temp_db = os.path.join(temp_dir, "test_vital_sense.db")
os.environ["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{temp_db}"
os.environ["N8N_REMINDER_API_TOKEN"] = "test_n8n_secret_token_for_suite_12345"

try:
    import app as app_mod
    import medication_reminders as mr_mod
    from medication_reminders import MedicationReminder, MedicationReminderOccurrence

    assert app_mod.app.config["SQLALCHEMY_DATABASE_URI"] == f"sqlite:///{temp_db}"
    app_mod.app.config["TESTING"] = True

    with app_mod.app.app_context():
        app_mod.db.create_all()

        patient_a = app_mod.User(
            username="mr_patient_a",
            email="mr_a@example.com",
            password_hash=generate_password_hash("Pass123!"),
            full_name="Aarav Sharma",
            role="patient",
        )
        patient_b = app_mod.User(
            username="mr_patient_b",
            email="mr_b@example.com",
            password_hash=generate_password_hash("Pass123!"),
            full_name="Diya Patel",
            role="patient",
        )
        staff_u = app_mod.User(
            username="mr_staff",
            email="mr_staff@internal.local",
            password_hash=generate_password_hash("Pass123!"),
            full_name="Nurse Test",
            role="staff",
        )
        app_mod.db.session.add_all([patient_a, patient_b, staff_u])
        app_mod.db.session.flush()
        app_mod.db.session.add(app_mod.NotificationSetting(user_id=patient_a.id, email_enabled=True))
        app_mod.db.session.add(app_mod.NotificationSetting(user_id=patient_b.id, email_enabled=True))
        app_mod.db.session.commit()

        uid_a = patient_a.id
        uid_b = patient_b.id
        uid_staff = staff_u.id

    client = app_mod.app.test_client()
    n8n_headers = {"Authorization": f"Bearer {os.environ['N8N_REMINDER_API_TOKEN']}"}

    # Fixed reference time: 2026-12-14 (Monday) at 14:15 UTC = 19:45 IST (Asia/Kolkata)
    monday_ist_1945_as_utc = datetime(2026, 12, 14, 14, 15, 0)
    monday_ist_1900_as_utc = datetime(2026, 12, 14, 13, 30, 0)  # 19:00 IST (1h before 8:00 PM)

    # 1. Unauthorized API access & production HTTPS enforcement
    assert client.post("/api/integrations/n8n/medication-reminders/claim").status_code == 401
    assert client.post(
        "/api/integrations/n8n/medication-reminders/claim",
        headers={"Authorization": "Bearer wrong-token"},
    ).status_code == 401
    with patch.dict(os.environ, {"FLASK_ENV": "production"}):
        assert client.post("/api/integrations/n8n/medication-reminders/claim", headers=n8n_headers).status_code == 403
        assert client.post(
            "/api/integrations/n8n/medication-reminders/claim",
            headers={**n8n_headers, "X-Forwarded-Proto": "https"},
        ).status_code == 200

    # Staff cannot access patient-facing reminder APIs
    with client.session_transaction() as sess:
        sess["user_id"] = uid_staff
        sess["username"] = "mr_staff"
        sess["role"] = "staff"
        import time
        sess["staff_expires_at"] = time.time() + 3600
    assert client.get("/api/medication-reminders").status_code == 403

    # Log in as Patient A
    with client.session_transaction() as sess:
        sess.clear()
        sess["user_id"] = uid_a
        sess["username"] = "mr_patient_a"
        sess["role"] = "patient"

    # Dashboard includes Medication Reminders section and JS asset loads
    dash_html = client.get("/").get_data(as_text=True)
    assert "Medication Reminders" in dash_html
    assert client.get("/static/medication_reminders.js").status_code == 200

    with patch.object(mr_mod, "_utc_now", return_value=monday_ist_1900_as_utc):
        # 2. Create reminder for 20:00 IST with default 15-min lead time -> notifies at 19:45 IST (14:15 UTC)
        r_create = client.post("/api/medication-reminders", json={
            "medication_name": "Metformin",
            "dosage": "500mg",
            "scheduled_time": "20:00",
            "lead_time_minutes": 15,
            "start_date": "2026-12-14",
            "repeat_type": "daily",
            "timezone": "Asia/Kolkata",
            "email_enabled": True,
        })
        assert r_create.status_code == 201, r_create.get_data(as_text=True)
        rem_data = r_create.get_json()["reminder"]
        rem_id = rem_data["id"]
        assert rem_data["scheduled_time_display"] == "8:00 PM"
        assert rem_data["reminder_time"] == "19:45"
        assert rem_data["reminder_time_display"] == "7:45 PM"
        assert rem_data["include_med_details_in_email"] is False
        assert rem_data["next_reminder_at"] == "2026-12-14T14:15:00Z"

        # 3. Edit reminder (lead time -> 20 min, dosage updated), then revert to 15 min
        r_edit = client.put(f"/api/medication-reminders/{rem_id}", json={
            "medication_name": "Metformin XR",
            "dosage": "500mg",
            "scheduled_time": "20:00",
            "lead_time_minutes": 20,
            "start_date": "2026-12-14",
            "repeat_type": "daily",
            "timezone": "Asia/Kolkata",
            "email_enabled": True,
        })
        assert r_edit.status_code == 200
        assert r_edit.get_json()["reminder"]["reminder_time"] == "19:40"

        r_revert = client.put(f"/api/medication-reminders/{rem_id}", json={
            "medication_name": "Metformin",
            "dosage": "500mg",
            "scheduled_time": "20:00",
            "lead_time_minutes": 15,
            "start_date": "2026-12-14",
            "repeat_type": "daily",
            "timezone": "Asia/Kolkata",
            "email_enabled": True,
        })
        assert r_revert.status_code == 200
        assert r_revert.get_json()["reminder"]["reminder_time"] == "19:45"

        # 4. Pause and resume
        r_pause = client.patch(f"/api/medication-reminders/{rem_id}/toggle", json={"is_active": False})
        assert r_pause.status_code == 200
        assert r_pause.get_json()["reminder"]["is_active"] is False

        r_resume = client.patch(f"/api/medication-reminders/{rem_id}/toggle", json={"is_active": True})
        assert r_resume.status_code == 200
        assert r_resume.get_json()["reminder"]["is_active"] is True

    # 5. Before 19:45 IST (at 19:00 IST), nothing is due yet
    with patch.object(mr_mod, "_utc_now", return_value=monday_ist_1900_as_utc):
        r_early = client.post("/api/integrations/n8n/medication-reminders/claim", headers=n8n_headers)
        assert r_early.status_code == 200
        assert r_early.get_json()["items"] == []

    # 6. At 19:45 IST (14:15 UTC), reminder becomes due & is atomically claimed
    with patch.object(mr_mod, "_utc_now", return_value=monday_ist_1945_as_utc):
        r_claim = client.post("/api/integrations/n8n/medication-reminders/claim", headers=n8n_headers)
        assert r_claim.status_code == 200
        items = r_claim.get_json()["items"]
        assert len(items) == 1
        item = items[0]
        assert item["patient_email"] == "mr_a@example.com"
        assert item["scheduled_time"] == "20:00"
        assert item["reminder_time"] == "19:45"
        assert item["timezone"] == "Asia/Kolkata"
        # Privacy check: med name & dosage NOT leaked by default!
        assert item["medication_name"] is None
        assert "Metformin" not in item["email_html"]
        assert "8:00 PM" in item["email_html"]

        # Duplicate prevention: second overlapping claim gets empty items!
        r_dup_claim = client.post("/api/integrations/n8n/medication-reminders/claim", headers=n8n_headers)
        assert r_dup_claim.status_code == 200
        assert r_dup_claim.get_json()["items"] == []

        # Wrong claim_token rejected
        assert client.post(
            "/api/integrations/n8n/medication-reminders/sent",
            headers=n8n_headers,
            json={"occurrence_id": item["occurrence_id"], "claim_token": "bad_token"},
        ).status_code == 401

        # 7. Simulate email failure callback -> records sanitized error & exponential backoff
        r_fail = client.post(
            "/api/integrations/n8n/medication-reminders/failed",
            headers=n8n_headers,
            json={
                "occurrence_id": item["occurrence_id"],
                "claim_token": item["claim_token"],
                "error": "SMTP temporary error password=supersecret",
            },
        )
        assert r_fail.status_code == 200
        d_fail = r_fail.get_json()
        assert d_fail["status"] == "failed"
        assert d_fail["attempt_count"] == 1
        with app_mod.app.app_context():
            occ_row = MedicationReminderOccurrence.query.filter_by(occurrence_uid=item["occurrence_id"]).first()
            assert "supersecret" not in (occ_row.error_details or "")
            assert "[REDACTED]" in (occ_row.error_details or "")

    # 8. Retry after 60s backoff -> claim succeeds again -> mark sent -> schedules Tuesday next!
    retry_utc = monday_ist_1945_as_utc + timedelta(seconds=65)
    with patch.object(mr_mod, "_utc_now", return_value=retry_utc):
        r_reclaim = client.post("/api/integrations/n8n/medication-reminders/claim", headers=n8n_headers)
        assert len(r_reclaim.get_json()["items"]) == 1
        item2 = r_reclaim.get_json()["items"][0]

        r_sent = client.post(
            "/api/integrations/n8n/medication-reminders/sent",
            headers=n8n_headers,
            json={"occurrence_id": item2["occurrence_id"], "claim_token": item2["claim_token"]},
        )
        assert r_sent.status_code == 200
        d_sent = r_sent.get_json()
        assert d_sent["status"] == "sent"
        assert d_sent["next_reminder_at"] == "2026-12-15T14:15:00Z"  # Tuesday 19:45 IST

        # Duplicate /sent completion safely rejected with 409!
        assert client.post(
            "/api/integrations/n8n/medication-reminders/sent",
            headers=n8n_headers,
            json={"occurrence_id": item2["occurrence_id"], "claim_token": item2["claim_token"]},
        ).status_code == 409

    # 9. Selected weekdays check: Mon + Wed reminder on Monday advances to Wednesday (skips Tuesday)
    with patch.object(mr_mod, "_utc_now", return_value=monday_ist_1900_as_utc):
        r_wd = client.post("/api/medication-reminders", json={
            "medication_name": "Vitamin D",
            "scheduled_time": "20:00",
            "lead_time_minutes": 15,
            "start_date": "2026-12-14",
            "repeat_type": "weekdays",
            "repeat_days": ["Mon", "Wed"],
            "timezone": "Asia/Kolkata",
            "include_med_details_in_email": True,
        })
        assert r_wd.status_code == 201
        wd_id = r_wd.get_json()["reminder"]["id"]

    with patch.object(mr_mod, "_utc_now", return_value=monday_ist_1945_as_utc):
        r_wd_claim = client.post("/api/integrations/n8n/medication-reminders/claim", headers=n8n_headers)
        wd_items = r_wd_claim.get_json()["items"]
        assert len(wd_items) == 1
        assert wd_items[0]["medication_name"] == "Vitamin D"
        assert "Vitamin D" in wd_items[0]["email_html"]

        r_wd_sent = client.post(
            "/api/integrations/n8n/medication-reminders/sent",
            headers=n8n_headers,
            json={"occurrence_id": wd_items[0]["occurrence_id"], "claim_token": wd_items[0]["claim_token"]},
        )
        assert r_wd_sent.status_code == 200
        # Next weekday is Wednesday Dec 16 14:15 UTC!
        assert r_wd_sent.get_json()["next_reminder_at"] == "2026-12-16T14:15:00Z"

    # 10. Missed execution recovery: advancing clock 2 days ahead marks missed & recovers cleanly
    thursday_utc = monday_ist_1945_as_utc + timedelta(days=3)
    with patch.object(mr_mod, "_utc_now", return_value=thursday_utc):
        r_missed = client.post("/api/integrations/n8n/medication-reminders/claim", headers=n8n_headers)
        assert r_missed.status_code == 200
        with app_mod.app.app_context():
            missed_count = MedicationReminderOccurrence.query.filter_by(status="missed").count()
            assert missed_count >= 1

    # 11. Patient data isolation: Patient B cannot edit/toggle/delete Patient A's reminder
    with client.session_transaction() as sess:
        sess["user_id"] = uid_b
        sess["username"] = "mr_patient_b"
        sess["role"] = "patient"
    assert client.put(f"/api/medication-reminders/{rem_id}", json={"medication_name": "Hack", "scheduled_time": "20:00"}).status_code == 404
    assert client.patch(f"/api/medication-reminders/{rem_id}/toggle", json={"is_active": False}).status_code == 404
    assert client.delete(f"/api/medication-reminders/{rem_id}").status_code == 404

    # 12. Patient A deletes their reminder
    with client.session_transaction() as sess:
        sess["user_id"] = uid_a
        sess["username"] = "mr_patient_a"
        sess["role"] = "patient"
    assert client.delete(f"/api/medication-reminders/{rem_id}").status_code == 200
    assert client.delete(f"/api/medication-reminders/{wd_id}").status_code == 200

    # Verify history & existing appointment route remain functional
    assert client.get("/api/medication-reminders").status_code == 200
    assert client.get("/appointments").status_code == 200

    print("ALL MEDICATION REMINDER & N8N AUTOMATION TESTS PASSED!")
finally:
    shutil.rmtree(temp_dir, ignore_errors=True)
