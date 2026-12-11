/**
 * Patient Dashboard - Medication Reminders & Delivery History UI
 * Communicates exclusively with patient-authenticated /api/medication-reminders endpoints.
 */
(function () {
    'use strict';

    let remindersCache = [];
    let historyCache = [];
    let editingId = null;

    function esc(val) {
        return String(val == null ? '' : val)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function format12Hour(hhmm) {
        if (!hhmm || !/^\d{2}:\d{2}$/.test(hhmm)) return hhmm || '--';
        const [hStr, mStr] = hhmm.split(':');
        let h = parseInt(hStr, 10);
        const ampm = h >= 12 ? 'PM' : 'AM';
        h = h % 12;
        if (h === 0) h = 12;
        return `${h}:${mStr} ${ampm}`;
    }

    function subtractMinutes(hhmm, mins) {
        if (!hhmm || !/^\d{2}:\d{2}$/.test(hhmm)) return '--';
        const [h, m] = hhmm.split(':').map(Number);
        let total = h * 60 + m - (parseInt(mins, 10) || 0);
        total = ((total % 1440) + 1440) % 1440;
        const nh = String(Math.floor(total / 60)).padStart(2, '0');
        const nm = String(total % 60).padStart(2, '0');
        return `${nh}:${nm}`;
    }

    function updateTimePreview() {
        const previewEl = document.getElementById('mrTimePreview');
        if (!previewEl) return;
        const sched = document.getElementById('mrTime')?.value;
        const lead = document.getElementById('mrLeadTime')?.value ?? 15;
        if (!sched) {
            previewEl.textContent = '';
            return;
        }
        const remTime = subtractMinutes(sched, lead);
        previewEl.textContent = `Dose: ${format12Hour(sched)} • Email alert: ${format12Hour(remTime)} (${lead} min prior)`;
    }

    function toggleWeekdayPicker() {
        const repeatType = document.getElementById('mrRepeatType')?.value;
        const box = document.getElementById('mrWeekdaysBox');
        if (box) {
            box.style.display = repeatType === 'weekdays' ? 'block' : 'none';
        }
    }

    function showMrMessage(msg, type) {
        const el = document.getElementById('mrFormMessage');
        if (!el) return;
        const iconName = type === 'success' ? 'check-circle' : 'alert-circle';
        el.innerHTML = `<i data-lucide="${iconName}" class="icon-sm"></i><span>${esc(msg)}</span>`;
        el.className = `message ${type} show`;
        if (typeof window.refreshIcons === 'function') window.refreshIcons();
        setTimeout(() => el.classList.remove('show'), 5000);
    }

    function getSelectedWeekdays() {
        const checks = document.querySelectorAll('input[name="mrWeekday"]:checked');
        return Array.from(checks).map((c) => c.value);
    }

    function setSelectedWeekdays(daysArr) {
        const set = new Set(daysArr || []);
        document.querySelectorAll('input[name="mrWeekday"]').forEach((c) => {
            c.checked = set.has(c.value);
        });
    }

    function resetMrForm() {
        const form = document.getElementById('mrForm');
        if (form) form.reset();
        editingId = null;

        const todayLocal = new Date(Date.now() - new Date().getTimezoneOffset() * 60000)
            .toISOString()
            .slice(0, 10);
        const startInput = document.getElementById('mrStartDate');
        if (startInput) startInput.value = todayLocal;

        const leadInput = document.getElementById('mrLeadTime');
        if (leadInput) leadInput.value = '15';

        const tzInput = document.getElementById('mrTimezone');
        if (tzInput) tzInput.value = 'Asia/Kolkata';

        const emailChk = document.getElementById('mrEmailEnabled');
        if (emailChk) emailChk.checked = true;

        const detailsChk = document.getElementById('mrIncludeDetails');
        if (detailsChk) detailsChk.checked = false;

        setSelectedWeekdays(['Mon', 'Wed', 'Fri']);
        toggleWeekdayPicker();
        updateTimePreview();

        const titleEl = document.getElementById('mrFormModeTitle');
        if (titleEl) titleEl.textContent = 'Add Medication Reminder';
        const submitBtn = document.getElementById('mrSubmitBtnText');
        if (submitBtn) submitBtn.textContent = 'Save Reminder';
        const cancelBtn = document.getElementById('mrCancelEditBtn');
        if (cancelBtn) cancelBtn.style.display = 'none';
    }

    function formatRepeatLabel(rem) {
        if (rem.repeat_type === 'daily') return 'Every day';
        if (rem.repeat_type === 'once') return `One-time (${rem.start_date || ''})`;
        if (rem.repeat_type === 'weekdays') {
            return (rem.repeat_days && rem.repeat_days.length) ? rem.repeat_days.join(', ') : 'Selected weekdays';
        }
        return rem.repeat_type || '';
    }

    function statusBadgeHtml(status) {
        const s = String(status || '').toLowerCase();
        const map = {
            sent: ['#34D399', 'rgba(16,185,129,0.16)', 'rgba(16,185,129,0.4)'],
            pending: ['#38BDF8', 'rgba(56,189,248,0.14)', 'rgba(56,189,248,0.4)'],
            claimed: ['#FBBF24', 'rgba(245,158,11,0.14)', 'rgba(245,158,11,0.4)'],
            failed: ['#F87171', 'rgba(239,68,68,0.16)', 'rgba(239,68,68,0.4)'],
            missed: ['#FB923C', 'rgba(251,146,60,0.14)', 'rgba(251,146,60,0.4)'],
            cancelled: ['#94A3B8', 'rgba(148,163,184,0.12)', 'rgba(148,163,184,0.3)'],
        };
        const [fg, bg, bd] = map[s] || map.pending;
        const label = s.charAt(0).toUpperCase() + s.slice(1);
        return `<span style="display:inline-block;padding:2px 9px;border-radius:999px;font-size:11px;font-weight:700;color:${fg};background:${bg};border:1px solid ${bd};">${esc(label)}</span>`;
    }

    function renderReminders() {
        const listEl = document.getElementById('mrList');
        if (!listEl) return;

        if (!remindersCache.length) {
            listEl.innerHTML = `
                <div class="empty-state" style="padding:28px 16px;">
                    <div class="empty-state-icon"><i data-lucide="bell-ring" class="icon-xl"></i></div>
                    <div class="empty-state-title">No medication reminders configured</div>
                    <div class="empty-state-text">Create a reminder schedule above to receive automated email alerts before each dose</div>
                </div>
            `;
            if (typeof window.refreshIcons === 'function') window.refreshIcons();
            return;
        }

        listEl.innerHTML = remindersCache.map((rem) => {
            const activeBadge = rem.is_active
                ? '<span style="background:rgba(16,185,129,0.15);color:#34D399;border:1px solid rgba(16,185,129,0.35);padding:2px 8px;border-radius:999px;font-size:11px;font-weight:700;">Active</span>'
                : '<span style="background:rgba(148,163,184,0.15);color:#94A3B8;border:1px solid rgba(148,163,184,0.35);padding:2px 8px;border-radius:999px;font-size:11px;font-weight:700;">Paused</span>';
            const emailBadge = rem.email_enabled
                ? '<span style="background:rgba(0,217,255,0.12);color:#38BDF8;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;">Email On</span>'
                : '<span style="background:rgba(148,163,184,0.12);color:#94A3B8;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;">Email Off</span>';
            const dosageHtml = rem.dosage ? `<span><i data-lucide="flask-conical" class="icon-xs"></i> ${esc(rem.dosage)}</span>` : '';
            const nextInfo = rem.next_reminder_display
                ? `Next email: <strong>${esc(rem.next_reminder_display)}</strong> (${esc(rem.timezone)})`
                : (rem.is_active ? 'No upcoming occurrences' : 'Schedule paused');
            const lastInfo = rem.last_notified_display ? ` • Last sent: ${esc(rem.last_notified_display)}` : '';

            return `
                <div class="med-item" style="flex-wrap:wrap;gap:12px;">
                    <div class="med-info" style="min-width:240px;flex:1;">
                        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:4px;">
                            <span class="med-name" style="margin:0;">${esc(rem.medication_name)}</span>
                            ${activeBadge}
                            ${emailBadge}
                        </div>
                        <div class="med-details" style="flex-wrap:wrap;gap:10px;">
                            <span><i data-lucide="clock" class="icon-xs"></i> Dose ${esc(rem.scheduled_time_display)}</span>
                            <span><i data-lucide="bell" class="icon-xs"></i> Alert ${esc(rem.reminder_time_display)} (${esc(rem.lead_time_minutes)}m prior)</span>
                            ${dosageHtml}
                            <span><i data-lucide="repeat" class="icon-xs"></i> ${esc(formatRepeatLabel(rem))}</span>
                        </div>
                        <div style="color:#94A3B8;font-size:12px;margin-top:6px;">
                            ${nextInfo}${lastInfo}
                        </div>
                    </div>
                    <div class="med-actions" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
                        <button type="button" class="metal-btn" onclick="window.editMedicationReminder(${rem.id})">
                            <i data-lucide="pencil" class="icon-xs"></i>
                            <span>Edit</span>
                        </button>
                        <button type="button" class="metal-btn" onclick="window.toggleMedicationReminder(${rem.id}, ${rem.is_active ? 'false' : 'true'})">
                            <i data-lucide="${rem.is_active ? 'pause' : 'play'}" class="icon-xs"></i>
                            <span>${rem.is_active ? 'Pause' : 'Resume'}</span>
                        </button>
                        <button type="button" class="metal-btn metal-btn-danger" onclick="window.deleteMedicationReminder(${rem.id})">
                            <i data-lucide="trash-2" class="icon-xs"></i>
                            <span>Delete</span>
                        </button>
                    </div>
                </div>
            `;
        }).join('');

        if (typeof window.refreshIcons === 'function') window.refreshIcons();
    }

    function renderHistory() {
        const histEl = document.getElementById('mrHistoryList');
        if (!histEl) return;

        if (!historyCache.length) {
            histEl.innerHTML = '<div style="color:#94A3B8;font-size:13px;padding:12px 4px;">No reminder delivery history recorded yet.</div>';
            return;
        }

        const rows = historyCache.slice(0, 15).map((item) => {
            const errHtml = item.error_details ? `<div style="color:#FCA5A5;font-size:11px;margin-top:2px;">${esc(item.error_details)}</div>` : '';
            return `
                <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;padding:10px 12px;border-bottom:1px solid rgba(148,163,184,0.14);flex-wrap:wrap;">
                    <div>
                        <div style="font-size:13px;font-weight:600;color:#F8FAFC;">${esc(item.medication_name || 'Medication Reminder')}</div>
                        <div style="font-size:12px;color:#94A3B8;">
                            Scheduled: ${esc(item.scheduled_display || item.scheduled_at)} • Alert: ${esc(item.notify_display || item.notify_at)}
                        </div>
                        ${errHtml}
                    </div>
                    <div style="text-align:right;">
                        <div>${statusBadgeHtml(item.status)}</div>
                        <div style="font-size:11px;color:#94A3B8;margin-top:4px;">
                            Attempts: ${esc(item.attempt_count)}${item.sent_display ? ' • Sent: ' + esc(item.sent_display) : ''}
                        </div>
                    </div>
                </div>
            `;
        }).join('');

        histEl.innerHTML = `<div style="background:rgba(15,23,42,0.55);border:1px solid rgba(148,163,184,0.18);border-radius:12px;overflow:hidden;">${rows}</div>`;
    }

    window.loadMedicationReminders = async function loadMedicationReminders() {
        try {
            const resp = await fetch('/api/medication-reminders', { credentials: 'include' });
            if (!resp.ok) return;
            const data = await resp.json();
            if (data && data.success) {
                remindersCache = data.reminders || [];
                historyCache = data.history || [];
                renderReminders();
                renderHistory();
            }
        } catch (err) {
            console.error('Failed to load medication reminders:', err);
        }
    };

    window.submitMedicationReminder = async function submitMedicationReminder(event) {
        event.preventDefault();
        const repeatType = document.getElementById('mrRepeatType')?.value || 'daily';
        const payload = {
            medication_name: document.getElementById('mrMedName')?.value?.trim() || '',
            dosage: document.getElementById('mrDosage')?.value?.trim() || '',
            scheduled_time: document.getElementById('mrTime')?.value || '',
            lead_time_minutes: parseInt(document.getElementById('mrLeadTime')?.value ?? '15', 10),
            start_date: document.getElementById('mrStartDate')?.value || '',
            end_date: document.getElementById('mrEndDate')?.value || '',
            repeat_type: repeatType,
            repeat_days: repeatType === 'weekdays' ? getSelectedWeekdays() : [],
            timezone: document.getElementById('mrTimezone')?.value || 'Asia/Kolkata',
            email_enabled: Boolean(document.getElementById('mrEmailEnabled')?.checked),
            include_med_details_in_email: Boolean(document.getElementById('mrIncludeDetails')?.checked),
        };

        if (!payload.medication_name || !payload.scheduled_time) {
            showMrMessage('Medication name and scheduled time are required.', 'error');
            return;
        }
        if (repeatType === 'weekdays' && (!payload.repeat_days || payload.repeat_days.length === 0)) {
            showMrMessage('Please select at least one weekday.', 'error');
            return;
        }

        const isEdit = editingId !== null;
        const url = isEdit ? `/api/medication-reminders/${editingId}` : '/api/medication-reminders';
        const method = isEdit ? 'PUT' : 'POST';

        try {
            const resp = await fetch(url, {
                method,
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });
            const data = await resp.json();
            if (resp.ok && data.success) {
                showMrMessage(data.message || (isEdit ? 'Reminder updated.' : 'Reminder added.'), 'success');
                resetMrForm();
                await window.loadMedicationReminders();
            } else {
                showMrMessage((data && data.message) || 'Failed to save reminder.', 'error');
            }
        } catch (err) {
            showMrMessage('Network error while saving reminder.', 'error');
        }
    };

    window.editMedicationReminder = function editMedicationReminder(id) {
        const rem = remindersCache.find((r) => r.id === id);
        if (!rem) return;
        editingId = id;

        document.getElementById('mrMedName').value = rem.medication_name || '';
        document.getElementById('mrDosage').value = rem.dosage || '';
        document.getElementById('mrTime').value = rem.scheduled_time || '20:00';
        document.getElementById('mrLeadTime').value = String(rem.lead_time_minutes ?? 15);
        document.getElementById('mrStartDate').value = rem.start_date || '';
        document.getElementById('mrEndDate').value = rem.end_date || '';
        document.getElementById('mrRepeatType').value = rem.repeat_type || 'daily';
        document.getElementById('mrTimezone').value = rem.timezone || 'Asia/Kolkata';
        document.getElementById('mrEmailEnabled').checked = Boolean(rem.email_enabled);
        document.getElementById('mrIncludeDetails').checked = Boolean(rem.include_med_details_in_email);

        setSelectedWeekdays(rem.repeat_days || []);
        toggleWeekdayPicker();
        updateTimePreview();

        const titleEl = document.getElementById('mrFormModeTitle');
        if (titleEl) titleEl.textContent = 'Edit Medication Reminder';
        const submitBtn = document.getElementById('mrSubmitBtnText');
        if (submitBtn) submitBtn.textContent = 'Update Reminder';
        const cancelBtn = document.getElementById('mrCancelEditBtn');
        if (cancelBtn) cancelBtn.style.display = 'inline-flex';

        document.getElementById('medicationRemindersSection')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    };

    window.cancelEditMedicationReminder = function cancelEditMedicationReminder() {
        resetMrForm();
    };

    window.toggleMedicationReminder = async function toggleMedicationReminder(id, nextState) {
        try {
            const resp = await fetch(`/api/medication-reminders/${id}/toggle`, {
                method: 'PATCH',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ is_active: Boolean(nextState) }),
            });
            const data = await resp.json();
            if (resp.ok && data.success) {
                showMrMessage(data.message || 'Status updated.', 'success');
                await window.loadMedicationReminders();
            } else {
                showMrMessage((data && data.message) || 'Could not update status.', 'error');
            }
        } catch (err) {
            showMrMessage('Connection error updating status.', 'error');
        }
    };

    window.deleteMedicationReminder = async function deleteMedicationReminder(id) {
        if (!confirm('Delete this medication reminder and its history?')) return;
        try {
            const resp = await fetch(`/api/medication-reminders/${id}`, {
                method: 'DELETE',
                credentials: 'include',
            });
            const data = await resp.json();
            if (resp.ok && data.success) {
                if (editingId === id) resetMrForm();
                showMrMessage('Medication reminder deleted.', 'success');
                await window.loadMedicationReminders();
            } else {
                showMrMessage((data && data.message) || 'Could not delete reminder.', 'error');
            }
        } catch (err) {
            showMrMessage('Connection error deleting reminder.', 'error');
        }
    };

    window.addEventListener('load', () => {
        const form = document.getElementById('mrForm');
        if (!form) return;
        resetMrForm();
        document.getElementById('mrRepeatType')?.addEventListener('change', toggleWeekdayPicker);
        document.getElementById('mrTime')?.addEventListener('input', updateTimePreview);
        document.getElementById('mrLeadTime')?.addEventListener('input', updateTimePreview);
        window.loadMedicationReminders();
    });
})();
