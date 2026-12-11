/**
 * Shared Send SOS confirmation dialog, on-click geolocation, cooldown, and toast handler.
 * Exposed as window.triggerSOS for navbar #sosBtn buttons.
 */
(function () {
    'use strict';

    let sosInFlight = false;
    let sosCooldownUntil = 0;

    function showSosFeedback(message, isSuccess) {
        const type = isSuccess ? 'success' : 'error';

        // 1. Page banner (Dashboard)
        const banner = document.getElementById('globalAlertBanner');
        if (banner) {
            banner.style.display = 'block';
            const icon = isSuccess ? 'check-circle' : 'alert-circle';
            banner.innerHTML = `
                <div class="message ${type} show" style="margin-bottom:20px;">
                    <i data-lucide="${icon}" class="icon-sm"></i>
                    <span></span>
                </div>
            `;
            const span = banner.querySelector('span');
            if (span) span.textContent = message;
            if (typeof window.refreshIcons === 'function') window.refreshIcons();
        }

        // 2. Inline status box (Wellness Hub / Today's Reminders)
        const statusEl = document.getElementById('sosStatus');
        if (statusEl) {
            statusEl.style.display = 'block';
            statusEl.style.background = isSuccess ? 'rgba(16,185,129,0.18)' : 'rgba(239,68,68,0.18)';
            statusEl.style.color = isSuccess ? '#34D399' : '#F87171';
            statusEl.textContent = message;
        }

        // 3. Existing page toast helper (OP Appointments)
        if (typeof window.showToast === 'function') {
            window.showToast(message, type);
            return;
        }

        // 4. Floating dark glassmorphism toast fallback for all other pages
        let toast = document.getElementById('vsSosToast');
        if (!toast) {
            toast = document.createElement('div');
            toast.id = 'vsSosToast';
            toast.style.cssText = [
                'position:fixed',
                'right:24px',
                'bottom:24px',
                'z-index:10050',
                'max-width:380px',
                'padding:14px 18px',
                'border-radius:14px',
                'font-family:inherit',
                'font-size:13px',
                'font-weight:600',
                'line-height:1.45',
                'backdrop-filter:blur(16px)',
                'box-shadow:0 16px 40px rgba(0,0,0,0.5)',
                'transition:opacity 0.2s ease, transform 0.2s ease',
            ].join(';');
            document.body.appendChild(toast);
        }
        toast.style.background = isSuccess ? 'rgba(6, 78, 59, 0.94)' : 'rgba(127, 29, 29, 0.94)';
        toast.style.border = isSuccess ? '1px solid rgba(52, 211, 153, 0.55)' : '1px solid rgba(248, 113, 113, 0.55)';
        toast.style.color = isSuccess ? '#ECFDF5' : '#FEF2F2';
        toast.textContent = message;
        toast.style.display = 'block';
        toast.style.opacity = '1';
        clearTimeout(toast._hideTimer);
        toast._hideTimer = setTimeout(() => {
            toast.style.opacity = '0';
            setTimeout(() => {
                toast.style.display = 'none';
            }, 220);
        }, 5000);
    }

    function openSosConfirmDialog() {
        return new Promise((resolve) => {
            const existing = document.getElementById('sosConfirmModal');
            if (existing) existing.remove();

            const overlay = document.createElement('div');
            overlay.id = 'sosConfirmModal';
            overlay.setAttribute('role', 'dialog');
            overlay.setAttribute('aria-modal', 'true');
            overlay.style.cssText = [
                'position:fixed',
                'inset:0',
                'z-index:10060',
                'display:flex',
                'align-items:center',
                'justify-content:center',
                'padding:20px',
                'background:rgba(5, 7, 15, 0.78)',
                'backdrop-filter:blur(8px)',
            ].join(';');

            overlay.innerHTML = `
                <div style="width:100%;max-width:420px;background:rgba(15,23,42,0.96);border:1px solid rgba(255,0,110,0.45);border-radius:18px;padding:24px;box-shadow:0 24px 60px rgba(0,0,0,0.65);color:#f8fafc;font-family:inherit;">
                    <div style="display:flex;align-items:center;gap:12px;margin-bottom:12px;">
                        <div style="width:40px;height:40px;border-radius:12px;display:flex;align-items:center;justify-content:center;background:rgba(239,68,68,0.18);border:1px solid rgba(248,113,113,0.45);color:#f87171;font-size:18px;font-weight:700;">!</div>
                        <h3 style="margin:0;font-size:17px;font-weight:700;color:#ffffff;">Send an emergency alert to your emergency contacts?</h3>
                    </div>
                    <p style="margin:0 0 22px;font-size:13px;line-height:1.55;color:#cbd5e1;">
                        Your saved Emergency Contacts will receive an immediate SOS email alert with your contact info, latest vitals, and current location (if allowed). Your own email will not be alerted.
                    </p>
                    <div style="display:flex;justify-content:flex-end;gap:10px;">
                        <button type="button" id="sosModalCancelBtn" style="padding:10px 18px;border-radius:999px;border:1px solid rgba(148,163,184,0.35);background:rgba(30,41,59,0.9);color:#e2e8f0;font-size:13px;font-weight:600;cursor:pointer;">Cancel</button>
                        <button type="button" id="sosModalSendBtn" style="padding:10px 20px;border-radius:999px;border:1px solid rgba(255,107,107,0.45);background:linear-gradient(135deg,#ef4444 0%,#dc2626 100%);color:#ffffff;font-size:13px;font-weight:700;cursor:pointer;box-shadow:0 4px 16px rgba(239,68,68,0.35);">Send SOS</button>
                    </div>
                </div>
            `;

            document.body.appendChild(overlay);

            function cleanup(result) {
                document.removeEventListener('keydown', onKey);
                overlay.remove();
                resolve(result);
            }

            function onKey(e) {
                if (e.key === 'Escape') cleanup(false);
            }

            document.addEventListener('keydown', onKey);
            overlay.addEventListener('click', (e) => {
                if (e.target === overlay) cleanup(false);
            });
            overlay.querySelector('#sosModalCancelBtn').addEventListener('click', () => cleanup(false));
            const sendBtn = overlay.querySelector('#sosModalSendBtn');
            sendBtn.addEventListener('click', () => cleanup(true));
            sendBtn.focus();
        });
    }

    function _readPositionOnce(options) {
        return new Promise((resolve) => {
            let settled = false;
            const finish = (pos) => {
                if (!settled) {
                    settled = true;
                    resolve(pos);
                }
            };
            const timer = setTimeout(() => finish(null), (options.timeout || 8000) + 500);
            try {
                navigator.geolocation.getCurrentPosition(
                    (pos) => {
                        clearTimeout(timer);
                        if (pos && pos.coords) {
                            finish({
                                lat: pos.coords.latitude,
                                lng: pos.coords.longitude,
                                accuracy: pos.coords.accuracy,
                            });
                        } else {
                            finish(null);
                        }
                    },
                    (err) => {
                        clearTimeout(timer);
                        finish({ _denied: Boolean(err && err.code === 1) });
                    },
                    options
                );
            } catch (_) {
                clearTimeout(timer);
                finish(null);
            }
        });
    }

    async function getOnClickCoordinates() {
        if (!navigator.geolocation || typeof navigator.geolocation.getCurrentPosition !== 'function') {
            return {};
        }
        try {
            if (navigator.permissions && typeof navigator.permissions.query === 'function') {
                const perm = await navigator.permissions.query({ name: 'geolocation' });
                if (perm && perm.state === 'denied') {
                    return {};
                }
            }
        } catch (_) {
            // Ignore Permissions API errors and still attempt getCurrentPosition
        }

        // Standard Windows/desktop-friendly lookup first (matches OP Appointments page)
        const fastPos = await _readPositionOnce({
            enableHighAccuracy: false,
            timeout: 8000,
            maximumAge: 300000,
        });
        if (fastPos && typeof fastPos.lat === 'number' && typeof fastPos.lng === 'number') {
            return fastPos;
        }
        if (fastPos && fastPos._denied) {
            return {};
        }

        // Fallback high-accuracy attempt if network location was unavailable
        const precisePos = await _readPositionOnce({
            enableHighAccuracy: true,
            timeout: 5000,
            maximumAge: 60000,
        });
        if (precisePos && typeof precisePos.lat === 'number' && typeof precisePos.lng === 'number') {
            return precisePos;
        }
        return {};
    }

    window.triggerSOS = async function triggerSOS() {
        if (sosInFlight) {
            return;
        }

        const remainingMs = sosCooldownUntil - Date.now();
        if (remainingMs > 0) {
            const sec = Math.max(1, Math.ceil(remainingMs / 1000));
            showSosFeedback(`Please wait ${sec}s before sending another SOS alert.`, false);
            return;
        }

        const confirmed = await openSosConfirmDialog();
        if (!confirmed || sosInFlight) {
            return;
        }

        const btn = document.getElementById('sosBtn');
        const origHtml = btn ? btn.innerHTML : '';
        sosInFlight = true;
        if (btn) {
            btn.disabled = true;
            btn.innerHTML = '<span>Getting Location...</span>';
        }

        try {
            const coords = await getOnClickCoordinates();
            if (btn) {
                btn.innerHTML = '<span>Sending SOS...</span>';
            }
            const resp = await fetch('/api/sos', {
                method: 'POST',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(coords),
            });
            const data = await resp.json();
            const isOk = Boolean(resp.ok && data && data.success);
            if (isOk) {
                sosCooldownUntil = Date.now() + 60000;
            } else if (resp.status === 429 && data && data.cooldownRemaining) {
                sosCooldownUntil = Date.now() + data.cooldownRemaining * 1000;
            }
            showSosFeedback((data && data.message) || 'SOS request processed.', isOk);
        } catch (err) {
            showSosFeedback('Network error while sending SOS alert.', false);
        } finally {
            sosInFlight = false;
            if (btn) {
                btn.disabled = false;
                btn.innerHTML = origHtml;
                if (typeof window.refreshIcons === 'function') window.refreshIcons();
            }
        }
    };
})();
