"""Automated test suite for Gemini AI Chatbot & Multilingual Voice Assistant."""

import io
import os
import sys
import tempfile
import shutil
import time
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
from werkzeug.security import generate_password_hash

WORKSPACE = os.path.abspath(os.path.dirname(__file__))
sys.path.insert(0, WORKSPACE)

temp_dir = tempfile.mkdtemp(prefix="vitalsense_gemini_test_")
temp_db = os.path.join(temp_dir, "test_vital_sense.db")
os.environ["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{temp_db}"

try:
    import app as app_mod
    import gemini_assistant as ga_mod

    assert app_mod.app.config["SQLALCHEMY_DATABASE_URI"] == f"sqlite:///{temp_db}"
    app_mod.app.config["TESTING"] = True

    with app_mod.app.app_context():
        app_mod.db.create_all()
        user_a = app_mod.User(
            username="gem_patient_a",
            email="gema@example.com",
            password_hash=generate_password_hash("Pass123!"),
            full_name="Patient A",
            role="patient",
        )
        user_b = app_mod.User(
            username="gem_patient_b",
            email="gemb@example.com",
            password_hash=generate_password_hash("Pass123!"),
            full_name="Patient B",
            role="patient",
        )
        staff_u = app_mod.User(
            username="gem_staff",
            email="gemstaff@internal.local",
            password_hash=generate_password_hash("Pass123!"),
            full_name="Staff User",
            role="staff",
        )
        app_mod.db.session.add_all([user_a, user_b, staff_u])
        app_mod.db.session.commit()
        uid_a = user_a.id
        uid_b = user_b.id
        uid_staff = staff_u.id

    client = app_mod.app.test_client()

    # 1. Unauthorized API access
    assert client.get("/api/ai/chat/config").status_code == 401
    assert client.post("/api/ai/chat", json={"message": "Hi"}).status_code == 401
    assert client.post("/api/ai/chat/clear").status_code == 401
    assert client.post("/api/ai/voice/transcribe").status_code == 401

    # Staff isolation (403 on /api/ai/*)
    with client.session_transaction() as sess:
        sess["user_id"] = uid_staff
        sess["username"] = "gem_staff"
        sess["role"] = "staff"
        sess["staff_expires_at"] = time.time() + 3600
    assert client.get("/api/ai/chat/config").status_code == 403
    assert client.post("/api/ai/chat", json={"message": "Hello"}).status_code == 403

    # Log in as Patient A
    with client.session_transaction() as sess:
        sess.clear()
        sess["user_id"] = uid_a
        sess["username"] = "gem_patient_a"
        sess["role"] = "patient"

    # 2. Frontend UI integration checks (all 4 languages, welcome message, suggested questions, floating CTA, mobile CSS)
    page_html = client.get("/").get_data(as_text=True)
    assert "Noto+Sans+Tamil" in page_html
    assert "Noto+Sans+Telugu" in page_html
    assert "Noto+Sans+Devanagari" in page_html
    assert "తెలుగు (Telugu)" in page_html
    assert "हिन्दी (Hindi)" in page_html
    assert "தமிழ் (Tamil)" in page_html
    assert "aiFloatingBtn" in page_html
    assert "How do I book an appointment?" in page_html
    assert "How do medication reminders work?" in page_html
    js_src = client.get("/static/wellness_chat.js?v=4").get_data(as_text=True)
    assert "/api/ai/chat" in js_src
    assert "/api/ai/voice/transcribe" in js_src
    assert "/api/ai/chat/clear" in js_src

    # 3. Missing API key handling
    with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
        cfg_missing = client.get("/api/ai/chat/config").get_json()
        assert cfg_missing["configured"] is False
        r_missing = client.post("/api/ai/chat", json={"message": "What is blood pressure?"})
        assert r_missing.status_code == 503
        assert r_missing.get_json()["code"] == "MISSING_API_KEY"

        r_tr_missing = client.post(
            "/api/ai/voice/transcribe",
            data={"audio": (io.BytesIO(b"webm"), "rec.webm", "audio/webm")},
            content_type="multipart/form-data",
        )
        assert r_tr_missing.status_code == 503

    # 4. Empty & malformed payloads
    assert client.post("/api/ai/chat", data="not json", content_type="application/json").status_code == 400
    assert client.post("/api/ai/chat", json={"message": "   "}).status_code == 400
    assert client.post("/api/ai/chat", json={"message": "x" * 2001}).status_code == 400

    # 5. Mock Gemini client for English, Telugu, Hindi, Tamil, Tanglish & Language Switching
    fake_client = MagicMock()

    def fake_generate_content(model, contents, config):
        if isinstance(contents, list) and len(contents) >= 2 and getattr(contents[0], "inline_data", None):
            return SimpleNamespace(text="నాకు మందులు గుర్తు చేసే reminder ఎలా పెట్టాలి?")

        sys_inst = getattr(config, "system_instruction", "") or ""
        # Enforce non-diagnostic safety prompt check on chat calls
        assert "NON-DIAGNOSTIC" in sys_inst
        assert "NEVER prescribe medications" in sys_inst

        last_user = contents[-1].parts[0].text
        if "తెలుగు" in sys_inst or "మందులు" in last_user:
            return SimpleNamespace(text="మీరు డ్యాష్‌బోర్డ్‌లోని Medication Reminders విభాగంలో సమయం మరియు ఫ్రీక్వెన్సీని సెట్ చేయవచ్చు.")
        if "हिन्दी" in sys_inst or "रक्तचाप" in last_user:
            return SimpleNamespace(text="सामान्य जानकारी के लिए अपने डॉक्टर से परामर्श करें।")
        if "தமிழ்" in sys_inst or "மருந்து" in last_user:
            return SimpleNamespace(text="உங்கள் மருந்து நினைவூட்டலை டாஷ்போர்டில் சேர்க்கலாம்.")
        return SimpleNamespace(text="You can book an appointment from the OP Appointments page and consult a qualified doctor.")

    fake_client.models.generate_content.side_effect = fake_generate_content

    with patch.dict(os.environ, {"GEMINI_API_KEY": "fake_test_gemini_key"}), \
         patch.object(ga_mod, "_get_gemini_client", return_value=(fake_client, "fake_test_gemini_key")):

        # English
        r_en = client.post("/api/ai/chat", json={"message": "How do I book an appointment?", "language": "en"})
        assert r_en.status_code == 200 and r_en.get_json()["language"] == "en"

        # Telugu
        r_te = client.post("/api/ai/chat", json={"message": "నాకు మందులు గుర్తు చేసే reminder ఎలా పెట్టాలి?", "language": "te"})
        assert r_te.status_code == 200 and r_te.get_json()["language"] == "te"
        assert "Medication Reminders" in r_te.get_json()["reply"]

        # Hindi
        r_hi = client.post("/api/ai/chat", json={"message": "रक्तचाप क्या है?", "language": "hi"})
        assert r_hi.status_code == 200 and r_hi.get_json()["language"] == "hi"

        # Tamil
        r_ta = client.post("/api/ai/chat", json={"message": "மருந்து நினைவூட்டல் எப்படி அமைப்பது?", "language": "ta"})
        assert r_ta.status_code == 200 and r_ta.get_json()["language"] == "ta"

        # Tanglish (mixed Telugu-English) + Auto mode preserving prior context
        r_mix = client.post("/api/ai/chat", json={"message": "nenu repu appointment ela book cheyali?", "language": "auto"})
        assert r_mix.status_code == 200
        # Verify conversation context grows across language switches (5 turns -> 10 messages)
        assert r_mix.get_json()["history_length"] == 10

        # Voice transcription via Gemini multimodal
        r_tr = client.post(
            "/api/ai/voice/transcribe",
            data={"audio": (io.BytesIO(b"\x1aE\xdf\xa3mockwebm"), "speech.webm", "audio/webm"), "language": "auto"},
            content_type="multipart/form-data",
        )
        assert r_tr.status_code == 200
        d_tr = r_tr.get_json()
        assert d_tr["language"] == "te"
        assert "మందులు" in d_tr["text"]

        # Conversation isolation: Patient B has empty history!
        with client.session_transaction() as sess:
            sess["user_id"] = uid_b
            sess["username"] = "gem_patient_b"
            sess["role"] = "patient"
        cfg_b = client.get("/api/ai/chat/config").get_json()
        assert cfg_b["history"] == []
        assert client.post("/api/ai/chat", json={"message": "Hello from B", "language": "en"}).status_code == 200
        assert len(client.get("/api/ai/chat/config").get_json()["history"]) == 2

        # Patient A still has 10 messages; clear clears ONLY Patient A!
        with client.session_transaction() as sess:
            sess["user_id"] = uid_a
            sess["username"] = "gem_patient_a"
            sess["role"] = "patient"
        assert len(client.get("/api/ai/chat/config").get_json()["history"]) == 10
        assert client.post("/api/ai/chat/clear").status_code == 200
        assert len(client.get("/api/ai/chat/config").get_json()["history"]) == 0

        with client.session_transaction() as sess:
            sess["user_id"] = uid_b
            sess["username"] = "gem_patient_b"
            sess["role"] = "patient"
        assert len(client.get("/api/ai/chat/config").get_json()["history"]) == 2

        # Gemini API failure handled gracefully (no stack trace, no key leaked)
        fake_client.models.generate_content.side_effect = RuntimeError("fake_test_gemini_key failure")
        r_err = client.post("/api/ai/chat", json={"message": "Hello"})
        assert r_err.status_code == 502
        err_json = r_err.get_json()
        assert "fake_test_gemini_key" not in str(err_json)

    print("ALL GEMINI AI CHATBOT & MULTILINGUAL VOICE TESTS PASSED!")
finally:
    shutil.rmtree(temp_dir, ignore_errors=True)
