"""Reusable, HTML-escaped email templates for Vital Sense Gmail SMTP notifications."""

import html


def _esc(value, default=''):
    """Safely HTML-escape dynamic values so user inputs cannot inject markup."""
    if value is None:
        return html.escape(default)
    text = str(value).strip()
    return html.escape(text if text else default)


def _format_ref(appointment_id):
    return f"VS-{int(appointment_id):05d}" if appointment_id is not None else "Pending"


def _status_badge(label, tone='info'):
    palette = {
        'success': ('#065F46', '#D1FAE5', '#10B981'),
        'warning': ('#92400E', '#FEF3C7', '#F59E0B'),
        'danger': ('#991B1B', '#FEE2E2', '#EF4444'),
        'info': ('#075985', '#E0F2FE', '#0284C7'),
    }
    fg, bg, border = palette.get(tone, palette['info'])
    return (
        f'<span style="display:inline-block;padding:4px 12px;border-radius:999px;'
        f'font-size:12px;font-weight:700;letter-spacing:0.3px;color:{fg};'
        f'background-color:{bg};border:1px solid {border};">{_esc(label)}</span>'
    )


def _detail_rows(rows):
    """Build structured two-column table rows for appointment/event details."""
    html_rows = []
    for label, value in rows:
        if value is None or str(value).strip() == '':
            continue
        html_rows.append(
            f'<tr>'
            f'<td style="padding:8px 12px;border-bottom:1px solid #E2E8F0;color:#475569;'
            f'font-size:13px;font-weight:600;width:38%;">{_esc(label)}</td>'
            f'<td style="padding:8px 12px;border-bottom:1px solid #E2E8F0;color:#0F172A;'
            f'font-size:13px;">{value}</td>'
            f'</tr>'
        )
    return (
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
        'style="border-collapse:collapse;margin:18px 0;background-color:#F8FAFC;'
        'border:1px solid #E2E8F0;border-radius:8px;">'
        + ''.join(html_rows)
        + '</table>'
    )


def _wrap_layout(title, subtitle, body_html, badge_html='', accent_color='#0284C7', hospital_contact=None):
    """Wrap email content in the standard Vital Sense responsive hospital template."""
    contact_block = ''
    if hospital_contact:
        parts = []
        if hospital_contact.get('name'):
            parts.append(f"<strong>{_esc(hospital_contact['name'])}</strong>")
        if hospital_contact.get('address'):
            parts.append(_esc(hospital_contact['address']))
        if hospital_contact.get('phone'):
            parts.append(f"Phone: {_esc(hospital_contact['phone'])}")
        if parts:
            contact_block = (
                '<p style="margin:8px 0 0;color:#64748B;font-size:12px;line-height:1.5;">'
                + ' | '.join(parts)
                + '</p>'
            )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{_esc(title)}</title>
</head>
<body style="margin:0;padding:0;background-color:#F1F5F9;font-family:'Segoe UI',Arial,Helvetica,sans-serif;color:#1E293B;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="600" cellspacing="0" cellpadding="0" style="max-width:600px;width:100%;background-color:#FFFFFF;border-radius:12px;overflow:hidden;border:1px solid #E2E8F0;box-shadow:0 4px 16px rgba(15,23,42,0.06);">
          <tr>
            <td style="background:linear-gradient(135deg,#0F172A 0%,#0369A1 100%);padding:24px 28px;border-bottom:4px solid {accent_color};">
              <div style="font-size:12px;font-weight:700;letter-spacing:1.2px;text-transform:uppercase;color:#38BDF8;margin-bottom:6px;">Vital Sense Healthcare</div>
              <h1 style="margin:0;font-size:21px;line-height:1.3;color:#FFFFFF;font-weight:700;">{_esc(title)}</h1>
              {f'<p style="margin:6px 0 0;font-size:13px;color:#CBD5E1;">{_esc(subtitle)}</p>' if subtitle else ''}
            </td>
          </tr>
          <tr>
            <td style="padding:26px 28px;font-size:14px;line-height:1.6;color:#334155;">
              {f'<div style="margin-bottom:14px;">{badge_html}</div>' if badge_html else ''}
              {body_html}
            </td>
          </tr>
          <tr>
            <td style="background-color:#F8FAFC;padding:18px 28px;border-top:1px solid #E2E8F0;">
              <p style="margin:0;color:#475569;font-size:12px;font-weight:600;">Vital Sense Appointment &amp; Care Coordination</p>
              {contact_block}
              <p style="margin:8px 0 0;color:#94A3B8;font-size:11px;">This is an automated service notification. Please do not share sensitive medical information via unencrypted email.</p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def render_welcome_email(patient_name, username):
    """Patient welcome email on successful registration."""
    subject = "Welcome to Vital Sense Healthcare"
    badge = _status_badge("Account Active", "success")
    rows = _detail_rows([
        ("Account Name", _esc(patient_name)),
        ("Username", _esc(username)),
        ("Portal Access", "OP Appointments &amp; Care Dashboard"),
    ])
    body = f"""
    <p style="margin-top:0;">Hello <strong>{_esc(patient_name)}</strong>,</p>
    <p>Welcome to <strong>Vital Sense</strong>. Your patient account has been created successfully.</p>
    {rows}
    <p>You can now sign in to book outpatient appointments, review schedules, and receive timely care updates.</p>
    """
    return subject, _wrap_layout(
        "Welcome to Vital Sense",
        "Your patient portal account is ready",
        body,
        badge_html=badge,
        accent_color="#0EA5E9",
    )


def render_booking_confirmation_email(
    patient_name,
    appointment_id,
    hospital_name,
    department,
    date_str,
    time_label,
    status='Confirmed',
    doctor_name=None,
    hospital_contact=None,
):
    """Patient appointment booking confirmation email."""
    ref = _format_ref(appointment_id)
    subject = f"Appointment Confirmed ({ref}) - {hospital_name}"
    badge = _status_badge(status or "Confirmed", "success")
    rows = _detail_rows([
        ("Appointment Reference", f"<strong>{_esc(ref)}</strong>"),
        ("Hospital", _esc(hospital_name)),
        ("Department", _esc(department)),
        ("Assigned Doctor", _esc(doctor_name) if doctor_name else None),
        ("Date", _esc(date_str)),
        ("Time", _esc(time_label)),
        ("Status", _esc(status)),
    ])
    body = f"""
    <p style="margin-top:0;">Hello <strong>{_esc(patient_name)}</strong>,</p>
    <p>Your outpatient appointment has been scheduled successfully. Please review your booking details below:</p>
    {rows}
    <p style="margin-bottom:0;">Please arrive 10 minutes before your scheduled time slot with your appointment reference.</p>
    """
    return subject, _wrap_layout(
        "Appointment Booking Confirmation",
        f"Reference: {ref}",
        body,
        badge_html=badge,
        accent_color="#10B981",
        hospital_contact=hospital_contact,
    )


def render_appointment_approved_email(
    patient_name,
    appointment_id,
    hospital_name,
    department,
    date_str,
    time_label,
    doctor_name=None,
    hospital_contact=None,
):
    """Patient notification when an appointment is approved/confirmed by hospital staff."""
    ref = _format_ref(appointment_id)
    subject = f"Appointment Approved ({ref}) - {hospital_name}"
    badge = _status_badge("Approved & Confirmed", "success")
    rows = _detail_rows([
        ("Appointment Reference", f"<strong>{_esc(ref)}</strong>"),
        ("Hospital", _esc(hospital_name)),
        ("Department", _esc(department)),
        ("Assigned Doctor", _esc(doctor_name) if doctor_name else None),
        ("Date", _esc(date_str)),
        ("Time", _esc(time_label)),
    ])
    body = f"""
    <p style="margin-top:0;">Hello <strong>{_esc(patient_name)}</strong>,</p>
    <p>Good news — your appointment has been approved and confirmed by the hospital team.</p>
    {rows}
    <p style="margin-bottom:0;">Please keep your reference number handy at check-in.</p>
    """
    return subject, _wrap_layout(
        "Appointment Approved",
        f"Reference: {ref}",
        body,
        badge_html=badge,
        accent_color="#10B981",
        hospital_contact=hospital_contact,
    )


def render_appointment_rejected_email(
    patient_name,
    appointment_id,
    hospital_name,
    department,
    date_str,
    time_label,
    reason=None,
    hospital_contact=None,
):
    """Patient notification when an appointment request is declined/rejected."""
    ref = _format_ref(appointment_id)
    subject = f"Appointment Update ({ref}) - Unable to Accommodate Slot"
    badge = _status_badge("Declined", "danger")
    rows = _detail_rows([
        ("Appointment Reference", f"<strong>{_esc(ref)}</strong>"),
        ("Hospital", _esc(hospital_name)),
        ("Department", _esc(department)),
        ("Requested Date", _esc(date_str)),
        ("Requested Time", _esc(time_label)),
        ("Reason / Note", _esc(reason) if reason else None),
    ])
    body = f"""
    <p style="margin-top:0;">Hello <strong>{_esc(patient_name)}</strong>,</p>
    <p>We regret to inform you that your appointment request could not be accommodated for the selected slot.</p>
    {rows}
    <p style="margin-bottom:0;">Please visit the OP Appointments page in Vital Sense to choose another available time slot or hospital.</p>
    """
    return subject, _wrap_layout(
        "Appointment Request Declined",
        f"Reference: {ref}",
        body,
        badge_html=badge,
        accent_color="#EF4444",
        hospital_contact=hospital_contact,
    )


def render_appointment_cancelled_email(
    patient_name,
    appointment_id,
    hospital_name,
    department,
    date_str,
    time_label,
    cancelled_by='Patient',
    hospital_contact=None,
):
    """Patient notification confirming appointment cancellation."""
    ref = _format_ref(appointment_id)
    subject = f"Appointment Cancelled ({ref}) - {hospital_name}"
    badge = _status_badge("Cancelled", "danger")
    rows = _detail_rows([
        ("Appointment Reference", f"<strong>{_esc(ref)}</strong>"),
        ("Hospital", _esc(hospital_name)),
        ("Department", _esc(department)),
        ("Original Date", _esc(date_str)),
        ("Original Time", _esc(time_label)),
        ("Cancelled By", _esc(cancelled_by)),
    ])
    body = f"""
    <p style="margin-top:0;">Hello <strong>{_esc(patient_name)}</strong>,</p>
    <p>This confirms that your outpatient appointment below has been cancelled.</p>
    {rows}
    <p style="margin-bottom:0;">If you still need a consultation, you can book a new slot anytime in Vital Sense.</p>
    """
    return subject, _wrap_layout(
        "Appointment Cancellation Confirmation",
        f"Reference: {ref}",
        body,
        badge_html=badge,
        accent_color="#EF4444",
        hospital_contact=hospital_contact,
    )


def render_appointment_rescheduled_email(
    patient_name,
    appointment_id,
    hospital_name,
    department,
    new_date_str,
    new_time_label,
    old_date_str=None,
    old_time_label=None,
    doctor_name=None,
    hospital_contact=None,
):
    """Patient notification showing updated date/time after rescheduling."""
    ref = _format_ref(appointment_id)
    subject = f"Appointment Rescheduled ({ref}) - {new_date_str} at {new_time_label}"
    badge = _status_badge("Rescheduled", "warning")
    prev_slot = f"{old_date_str} at {old_time_label}" if (old_date_str and old_time_label) else None
    rows = _detail_rows([
        ("Appointment Reference", f"<strong>{_esc(ref)}</strong>"),
        ("Hospital", _esc(hospital_name)),
        ("Department", _esc(department)),
        ("Assigned Doctor", _esc(doctor_name) if doctor_name else None),
        ("Previous Slot", _esc(prev_slot) if prev_slot else None),
        ("Updated Date", f"<strong>{_esc(new_date_str)}</strong>"),
        ("Updated Time", f"<strong>{_esc(new_time_label)}</strong>"),
    ])
    body = f"""
    <p style="margin-top:0;">Hello <strong>{_esc(patient_name)}</strong>,</p>
    <p>Your appointment schedule has been updated. Please note the new date and time below:</p>
    {rows}
    <p style="margin-bottom:0;">Please arrive 10 minutes before your updated time slot.</p>
    """
    return subject, _wrap_layout(
        "Appointment Rescheduled",
        f"Reference: {ref}",
        body,
        badge_html=badge,
        accent_color="#F59E0B",
        hospital_contact=hospital_contact,
    )


def render_doctor_assigned_email(
    patient_name,
    appointment_id,
    hospital_name,
    department,
    doctor_name,
    specialization,
    date_str,
    time_label,
    hospital_contact=None,
):
    """Patient notification when a doctor is assigned to their appointment."""
    ref = _format_ref(appointment_id)
    subject = f"Doctor Assigned ({ref}) - {doctor_name}"
    badge = _status_badge("Doctor Assigned", "info")
    rows = _detail_rows([
        ("Appointment Reference", f"<strong>{_esc(ref)}</strong>"),
        ("Assigned Doctor", f"<strong>{_esc(doctor_name)}</strong>"),
        ("Specialization", _esc(specialization) if specialization else None),
        ("Hospital", _esc(hospital_name)),
        ("Department", _esc(department)),
        ("Date", _esc(date_str)),
        ("Time", _esc(time_label)),
    ])
    body = f"""
    <p style="margin-top:0;">Hello <strong>{_esc(patient_name)}</strong>,</p>
    <p>A consulting doctor has been assigned to your upcoming appointment.</p>
    {rows}
    <p style="margin-bottom:0;">Please arrive on time for your consultation.</p>
    """
    return subject, _wrap_layout(
        "Doctor Assignment Update",
        f"Reference: {ref}",
        body,
        badge_html=badge,
        accent_color="#0284C7",
        hospital_contact=hospital_contact,
    )


def render_appointment_reminder_email(
    patient_name,
    appointment_id,
    hospital_name,
    department,
    date_str,
    time_label,
    doctor_name=None,
    hospital_contact=None,
):
    """Patient upcoming appointment reminder email."""
    ref = _format_ref(appointment_id)
    subject = f"Appointment Reminder ({ref}) - {date_str} at {time_label}"
    badge = _status_badge("Upcoming Reminder", "info")
    rows = _detail_rows([
        ("Appointment Reference", f"<strong>{_esc(ref)}</strong>"),
        ("Hospital", _esc(hospital_name)),
        ("Department", _esc(department)),
        ("Assigned Doctor", _esc(doctor_name) if doctor_name else None),
        ("Date", _esc(date_str)),
        ("Time", _esc(time_label)),
    ])
    body = f"""
    <p style="margin-top:0;">Hello <strong>{_esc(patient_name)}</strong>,</p>
    <p>This is a friendly reminder regarding your upcoming outpatient appointment:</p>
    {rows}
    <p style="margin-bottom:0;">If you need to reschedule or cancel, please update your booking in Vital Sense ahead of time.</p>
    """
    return subject, _wrap_layout(
        "Upcoming Appointment Reminder",
        f"Reference: {ref}",
        body,
        badge_html=badge,
        accent_color="#0EA5E9",
        hospital_contact=hospital_contact,
    )


# ============ HOSPITAL ADMIN NOTIFICATION TEMPLATES ============


def render_hospital_new_patient_email(patient_name, username, patient_email, registered_at):
    """Hospital alert when a new patient registers."""
    subject = f"[Hospital Alert] New Patient Registered: {patient_name}"
    badge = _status_badge("New Patient", "info")
    rows = _detail_rows([
        ("Patient Name", _esc(patient_name)),
        ("Username", _esc(username)),
        ("Contact Email", _esc(patient_email)),
        ("Registered At", _esc(registered_at)),
    ])
    body = f"""
    <p style="margin-top:0;">Hello Hospital Administration,</p>
    <p>A new patient account has been registered on <strong>Vital Sense</strong>:</p>
    {rows}
    """
    return subject, _wrap_layout(
        "New Patient Registration",
        "Vital Sense Administrative Notice",
        body,
        badge_html=badge,
        accent_color="#0284C7",
    )


def render_hospital_new_booking_email(
    appointment_id,
    patient_name,
    patient_email,
    hospital_name,
    department,
    date_str,
    time_label,
    status='Confirmed',
    doctor_name=None,
    hospital_contact=None,
):
    """Hospital alert when a new appointment is booked."""
    ref = _format_ref(appointment_id)
    subject = f"[Hospital Alert] New Booking {ref} - {department} ({date_str})"
    badge = _status_badge("New Booking", "success")
    rows = _detail_rows([
        ("Appointment Reference", f"<strong>{_esc(ref)}</strong>"),
        ("Patient Name", _esc(patient_name)),
        ("Patient Email", _esc(patient_email)),
        ("Hospital", _esc(hospital_name)),
        ("Department", _esc(department)),
        ("Assigned Doctor", _esc(doctor_name) if doctor_name else None),
        ("Date", _esc(date_str)),
        ("Time", _esc(time_label)),
        ("Status", _esc(status)),
    ])
    body = f"""
    <p style="margin-top:0;">Hello Hospital Administration,</p>
    <p>A new outpatient appointment has been booked through <strong>Vital Sense</strong>:</p>
    {rows}
    """
    return subject, _wrap_layout(
        "Hospital New Booking Alert",
        f"Reference: {ref}",
        body,
        badge_html=badge,
        accent_color="#10B981",
        hospital_contact=hospital_contact,
    )


def render_hospital_cancellation_email(
    appointment_id,
    patient_name,
    patient_email,
    hospital_name,
    department,
    date_str,
    time_label,
    cancelled_by='Patient',
    hospital_contact=None,
):
    """Hospital alert when an appointment is cancelled."""
    ref = _format_ref(appointment_id)
    subject = f"[Hospital Alert] Appointment Cancelled {ref} - {department}"
    badge = _status_badge("Cancelled", "danger")
    rows = _detail_rows([
        ("Appointment Reference", f"<strong>{_esc(ref)}</strong>"),
        ("Patient Name", _esc(patient_name)),
        ("Patient Email", _esc(patient_email)),
        ("Hospital", _esc(hospital_name)),
        ("Department", _esc(department)),
        ("Date", _esc(date_str)),
        ("Time", _esc(time_label)),
        ("Cancelled By", _esc(cancelled_by)),
    ])
    body = f"""
    <p style="margin-top:0;">Hello Hospital Administration,</p>
    <p>An outpatient appointment has been cancelled. The time slot has been released:</p>
    {rows}
    """
    return subject, _wrap_layout(
        "Hospital Appointment Cancellation Alert",
        f"Reference: {ref}",
        body,
        badge_html=badge,
        accent_color="#EF4444",
        hospital_contact=hospital_contact,
    )


def render_hospital_reschedule_email(
    appointment_id,
    patient_name,
    patient_email,
    hospital_name,
    department,
    new_date_str,
    new_time_label,
    old_date_str=None,
    old_time_label=None,
    hospital_contact=None,
):
    """Hospital alert when a patient requests / completes rescheduling."""
    ref = _format_ref(appointment_id)
    subject = f"[Hospital Alert] Appointment Rescheduled {ref} - {new_date_str}"
    badge = _status_badge("Rescheduled", "warning")
    prev_slot = f"{old_date_str} at {old_time_label}" if (old_date_str and old_time_label) else None
    rows = _detail_rows([
        ("Appointment Reference", f"<strong>{_esc(ref)}</strong>"),
        ("Patient Name", _esc(patient_name)),
        ("Patient Email", _esc(patient_email)),
        ("Hospital", _esc(hospital_name)),
        ("Department", _esc(department)),
        ("Previous Slot", _esc(prev_slot) if prev_slot else None),
        ("Requested New Date", f"<strong>{_esc(new_date_str)}</strong>"),
        ("Requested New Time", f"<strong>{_esc(new_time_label)}</strong>"),
    ])
    body = f"""
    <p style="margin-top:0;">Hello Hospital Administration,</p>
    <p>A patient has rescheduled their outpatient appointment:</p>
    {rows}
    """
    return subject, _wrap_layout(
        "Hospital Reschedule Alert",
        f"Reference: {ref}",
        body,
        badge_html=badge,
        accent_color="#F59E0B",
        hospital_contact=hospital_contact,
    )


def render_n8n_medication_reminder_email(
    patient_name,
    scheduled_time_display,
    lead_time_minutes=15,
    include_details=False,
    medication_name=None,
    dosage=None,
):
    """Render privacy-safe medication reminder HTML email (generic by default unless opted in)."""
    subject = "Vital Sense - Medication Reminder"
    badge = _status_badge("Medication Reminder", "info")

    detail_rows = [
        ("Scheduled Time", f"<strong>{_esc(scheduled_time_display)}</strong>"),
    ]
    if lead_time_minutes is not None:
        detail_rows.append(("Reminder Notice", f"{int(lead_time_minutes)} minutes before scheduled time"))
    if include_details and medication_name:
        detail_rows.append(("Medication", _esc(medication_name)))
        if dosage:
            detail_rows.append(("Dosage", _esc(dosage)))

    rows_html = _detail_rows(detail_rows)
    body = f"""
    <p style="margin-top:0;">Hello {_esc(patient_name)},</p>
    <p>This is a friendly reminder from <strong>Vital Sense</strong>.<br>Your scheduled medication time is approaching.</p>
    {rows_html}
    <p>Please follow the medication schedule provided by your healthcare professional.</p>
    <p style="margin-bottom:0;">Thank you,<br><strong>Vital Sense Healthcare Team</strong></p>
    """
    return subject, _wrap_layout(
        "Medication Reminder",
        "Scheduled care notification",
        body,
        badge_html=badge,
        accent_color="#0EA5E9",
    )
