"""Simple Gmail SMTP test utility and offline verification harness for Vital Sense."""

import argparse
import os
import smtplib
import sys
from unittest.mock import MagicMock, patch

from dotenv import find_dotenv, load_dotenv

import email_service
import email_templates

_dotenv_path = find_dotenv()
if _dotenv_path:
    load_dotenv(_dotenv_path)


def run_mock_verification():
    """Verify SMTP TLS flow, credential guards, error handling, and template escaping offline."""
    print("Running offline Gmail SMTP verification checks...")

    # 1. Invalid email validation
    assert email_service.is_valid_email("patient@example.com") is True
    assert email_service.is_valid_email("bad-email") is False
    assert email_service.is_valid_email("a@b.com\r\nBcc:evil@x.com") is False
    assert email_service.send_hospital_email("not-an-email", "Test", "<p>Hi</p>") is False

    # 2. Missing credentials handling (must fail gracefully without raising)
    with patch.dict(os.environ, {"MAIL_USERNAME": "", "MAIL_PASSWORD": "", "SMTP_USERNAME": "", "SMTP_PASSWORD": ""}, clear=False):
        assert email_service.is_gmail_configured() is False
        assert email_service.send_hospital_email("patient@example.com", "Test", "<p>Hi</p>") is False

    # 3. Valid SMTP TLS delivery + App Password whitespace normalization
    fake_server = MagicMock()
    fake_smtp_cm = MagicMock()
    fake_smtp_cm.__enter__.return_value = fake_server
    fake_smtp_cm.__exit__.return_value = False

    with patch.dict(os.environ, {"MAIL_USERNAME": "hospital@example.com", "MAIL_PASSWORD": "abcd efgh ijkl mnop"}, clear=False):
        with patch("email_service.smtplib.SMTP", return_value=fake_smtp_cm) as smtp_cls:
            subj, html_body = email_templates.render_booking_confirmation_email(
                patient_name="<script>alert(1)</script> Jane",
                appointment_id=42,
                hospital_name="City Care Hospital",
                department="Cardiology",
                date_str="December 15, 2026",
                time_label="10:30 AM",
                status="Confirmed",
                doctor_name="Dr. Meera Nair",
            )
            ok = email_service.send_hospital_email("patient@example.com", subj, html_body)
            assert ok is True
            smtp_cls.assert_called_once_with("smtp.gmail.com", 587, timeout=15)
            fake_server.starttls.assert_called_once()
            fake_server.login.assert_called_once_with("hospital@example.com", "abcdefghijklmnop")
            fake_server.send_message.assert_called_once()
            assert "<script>" not in html_body
            assert "&lt;script&gt;" in html_body

    # 4. SMTP Authentication failure handled gracefully
    bad_auth_server = MagicMock()
    bad_auth_cm = MagicMock()
    bad_auth_cm.__enter__.return_value = bad_auth_server
    bad_auth_cm.__exit__.return_value = False
    bad_auth_server.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Bad credentials")

    with patch.dict(os.environ, {"MAIL_USERNAME": "hospital@example.com", "MAIL_PASSWORD": "wrong"}, clear=False):
        with patch("email_service.smtplib.SMTP", return_value=bad_auth_cm):
            assert email_service.send_hospital_email("patient@example.com", "Test", "<p>Hi</p>") is False

    # 5. SMTP connection failure handled gracefully
    with patch.dict(os.environ, {"MAIL_USERNAME": "hospital@example.com", "MAIL_PASSWORD": "abcdefghijklmnop"}, clear=False):
        with patch("email_service.smtplib.SMTP", side_effect=smtplib.SMTPConnectError(421, "Service unavailable")):
            assert email_service.send_hospital_email("patient@example.com", "Test", "<p>Hi</p>") is False

    print("PASS: All offline Gmail SMTP checks succeeded!")
    return 0


def send_live_test_email(recipient):
    """Send a single test email using Gmail SMTP settings from .env."""
    if not email_service.is_gmail_configured():
        print("FAIL: Gmail SMTP credentials (MAIL_USERNAME / MAIL_PASSWORD) are not configured in .env.")
        return 1

    target = (recipient or os.getenv("TEST_EMAIL_RECIPIENT") or email_service.get_hospital_notification_email()).strip()
    if not email_service.is_valid_email(target):
        print("FAIL: No valid recipient email supplied. Pass --to <email> or set TEST_EMAIL_RECIPIENT.")
        return 1

    subj, html_body = email_templates.render_booking_confirmation_email(
        patient_name="Test Recipient",
        appointment_id=99999,
        hospital_name="Vital Sense Diagnostic Center",
        department="General Medicine",
        date_str="Test Date",
        time_label="10:00 AM",
        status="Confirmed",
        doctor_name="Dr. Sample Physician",
    )
    print(f"Sending Gmail SMTP test email to {target}...")
    ok = email_service.send_hospital_email(target, f"[Test] {subj}", html_body)
    if ok:
        print(f"SUCCESS: Test email delivered to {target}.")
        return 0
    print(f"FAILURE: Could not deliver test email to {target}. See error output above.")
    return 1


def main():
    parser = argparse.ArgumentParser(description="Vital Sense Gmail SMTP email test tool")
    parser.add_argument("--to", dest="recipient", default="", help="Recipient email address (defaults to TEST_EMAIL_RECIPIENT or MAIL_USERNAME)")
    parser.add_argument("--verify", action="store_true", help="Run offline SMTP mock verification checks without sending real mail")
    args = parser.parse_args()

    if args.verify:
        sys.exit(run_mock_verification())
    sys.exit(send_live_test_email(args.recipient))


if __name__ == "__main__":
    main()
