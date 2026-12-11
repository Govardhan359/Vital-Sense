# ============================================
# VITAL SENSE - SEED DUMMY HOSPITAL STAFF LOGINS (TESTING ONLY)
# File: seed_test_staff.py
# ============================================

import hashlib
import os
import secrets
import sys
import uuid
from datetime import datetime, timezone

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

from werkzeug.security import generate_password_hash
from werkzeug.utils import secure_filename

from app import app, db, User
from staff import StaffProfile, get_certificates_dir, normalize_text


def build_sample_pdf_bytes(hospital_name, hospital_location, cert_code):
    """Build a minimal valid PDF byte payload with unique content per hospital."""
    text = f"Vital Sense Test Certificate | {hospital_name} | {hospital_location} | {cert_code}"
    safe_text = text.replace('(', '[').replace(')', ']')
    stream = f"BT /F1 12 Tf 50 720 Td ({safe_text}) Tj ET".encode('latin-1', errors='replace')
    pdf = (
        b"%PDF-1.4\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n"
        b"4 0 obj\n<< /Length " + str(len(stream)).encode('ascii') + b" >>\nstream\n" + stream + b"\nendstream\nendobj\n"
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
        b"xref\n0 6\n0000000000 65535 f \n"
        b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n0\n%%EOF\n"
    )
    return pdf


TEST_HOSPITAL_ACCOUNTS = [
    {
        'hospital_id': 'HOSP-CITY01',
        'hospital_name': 'City Care Multispeciality Hospital',
        'hospital_location': 'Hyderabad',
        'status': 'approved',
        'cert_code': 'TEST-CERT-CITYCARE-001',
        'test_filename': 'city_care_certificate.pdf',
    },
    {
        'hospital_id': 'HOSP-SUNR02',
        'hospital_name': 'Sunrise Heart & Neuro Institute',
        'hospital_location': 'Hyderabad',
        'status': 'approved',
        'cert_code': 'TEST-CERT-SUNRISE-002',
        'test_filename': 'sunrise_heart_certificate.pdf',
    },
    {
        'hospital_id': 'HOSP-APEX03',
        'hospital_name': 'Apex Jubilee Medical Center',
        'hospital_location': 'Hyderabad',
        'status': 'pending',
        'cert_code': 'TEST-CERT-APEX-003',
        'test_filename': 'apex_jubilee_pending_certificate.pdf',
    },
]


def main():
    with app.app_context():
        db.create_all()

        private_cert_dir = get_certificates_dir()
        test_upload_dir = os.path.join(app.instance_path, 'test_certificates')
        os.makedirs(test_upload_dir, exist_ok=True)

        created_count = 0
        for item in TEST_HOSPITAL_ACCOUNTS:
            pdf_bytes = build_sample_pdf_bytes(
                item['hospital_name'],
                item['hospital_location'],
                item['cert_code'],
            )
            cert_hash = hashlib.sha256(pdf_bytes).hexdigest()

            upload_path = os.path.join(test_upload_dir, item['test_filename'])
            with open(upload_path, 'wb') as f:
                f.write(pdf_bytes)

            existing = StaffProfile.query.filter(
                (StaffProfile.certificate_hash == cert_hash) | (StaffProfile.hospital_id == item['hospital_id'])
            ).first()
            if existing:
                print(
                    f"ℹ️ Already exists ({existing.status}): "
                    f"{existing.hospital_id} | {existing.hospital_name} — {existing.hospital_location}"
                )
                continue

            stored_filename = secure_filename(f"{uuid.uuid4().hex}.pdf")
            with open(os.path.join(private_cert_dir, stored_filename), 'wb') as f:
                f.write(pdf_bytes)

            internal_id = uuid.uuid4().hex[:12]
            internal_user = User(
                username=f"staff_{internal_id}",
                email=f"staff_{internal_id}@internal.vitalsense.local",
                password_hash=generate_password_hash(secrets.token_urlsafe(32)),
                full_name=f"{item['hospital_name']} Staff",
                role='staff',
            )
            db.session.add(internal_user)
            db.session.flush()

            profile = StaffProfile(
                user_id=internal_user.id,
                hospital_id=item['hospital_id'],
                hospital_name=item['hospital_name'],
                hospital_location=item['hospital_location'],
                hospital_name_normalized=normalize_text(item['hospital_name']),
                hospital_location_normalized=normalize_text(item['hospital_location']),
                certificate_filename=stored_filename,
                certificate_hash=cert_hash,
                status=item['status'],
                reviewed_at=datetime.now(timezone.utc).replace(tzinfo=None) if item['status'] == 'approved' else None,
            )
            db.session.add(profile)
            created_count += 1
            print(
                f"✅ Created test staff ({item['status']}): "
                f"{item['hospital_id']} | {item['hospital_name']} | {item['hospital_location']}"
            )

        db.session.commit()
        print(f"\n📁 Sample certificates for adding/testing hospitals: {test_upload_dir}")
        print(f"✅ Added {created_count} new test staff login account(s).")


if __name__ == '__main__':
    main()
