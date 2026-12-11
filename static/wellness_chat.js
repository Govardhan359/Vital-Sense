/**
 * Unified Vital Sense Gemini AI Chatbot + Multilingual Voice Assistant
 * Languages: Auto, English (en-IN), Telugu (te-IN), Hindi (hi-IN), Tamil (ta-IN)
 */
(function () {
    'use strict';

    const AUTO_READ_SESSION_KEY = 'vs_ai_voice_auto_read';
    const MAX_LISTEN_MS = 60000;

    let activeRecognition = null;
    let activeMediaRecorder = null;
    let activeStream = null;
    let activeTimer = null;
    let recordingChunks = [];
    let micState = 'idle'; // 'idle' | 'listening' | 'processing'
    let speechCancelled = false;
    let speechPaused = false;
    let activeSpeechBubble = null;
    let currentAudio = null;
    let currentAudioUrl = null;
    let lastInputWasVoice = false;
    let chatBusy = false;
    let autoSpokenKeys = new Set();

    const LANG_TO_BCP47 = {
        en: 'en-IN',
        te: 'te-IN',
        hi: 'hi-IN',
        ta: 'ta-IN',
    };

    function showVoiceToast(message, isError = true) {
        const toast = document.getElementById('voiceToast');
        if (!toast) return;
        toast.textContent = message;
        toast.style.background = isError ? 'rgba(127, 29, 29, 0.88)' : 'rgba(6, 78, 59, 0.88)';
        toast.style.border = isError ? '1px solid rgba(248, 113, 113, 0.5)' : '1px solid rgba(52, 211, 153, 0.5)';
        toast.style.color = isError ? '#FECACA' : '#A7F3D0';
        toast.classList.add('show');
        clearTimeout(toast._hideTimer);
        toast._hideTimer = setTimeout(() => toast.classList.remove('show'), 6000);
    }

    function setMicUiState(nextState, statusText = '') {
        micState = nextState;
        const btn = document.getElementById('voiceMicBtn');
        const label = document.getElementById('voiceMicLabel');
        const statusEl = document.getElementById('voiceStatusLabel');
        if (btn) {
            btn.classList.remove('listening', 'processing');
            if (nextState === 'listening') {
                btn.classList.add('listening');
                btn.disabled = false;
                btn.setAttribute('aria-pressed', 'true');
                btn.setAttribute('aria-label', 'Stop voice recording');
                if (label) label.textContent = 'Listening... (Tap to Stop)';
            } else if (nextState === 'processing') {
                btn.classList.add('processing');
                btn.disabled = true;
                btn.setAttribute('aria-pressed', 'false');
                btn.setAttribute('aria-label', 'Transcribing voice input');
                if (label) label.textContent = 'Transcribing...';
            } else {
                btn.disabled = false;
                btn.setAttribute('aria-pressed', 'false');
                btn.setAttribute('aria-label', 'Start voice input');
                if (label) label.textContent = 'Voice Input';
            }
        }
        if (statusEl) statusEl.textContent = statusText;
    }

    function setStopButtonVisible(visible) {
        const stopBtn = document.getElementById('voiceStopBtn');
        if (stopBtn) stopBtn.style.display = visible ? 'inline-flex' : 'none';
    }

    function updateBubbleSpeakerLabel(btn, mode) {
        if (!btn) return;
        const span = btn.querySelector('span');
        if (mode === 'playing') {
            if (span) span.textContent = 'Pause';
            btn.setAttribute('aria-label', 'Pause audio reply');
        } else if (mode === 'paused') {
            if (span) span.textContent = 'Resume';
            btn.setAttribute('aria-label', 'Resume audio reply');
        } else {
            if (span) span.textContent = 'Listen';
            btn.setAttribute('aria-label', 'Listen to AI reply');
        }
    }

    function cleanupMediaTracks() {
        if (activeTimer) {
            clearTimeout(activeTimer);
            activeTimer = null;
        }
        if (activeStream) {
            try {
                activeStream.getTracks().forEach((t) => t.stop());
            } catch (_) {}
            activeStream = null;
        }
    }

    function stopListeningOnly() {
        if (activeRecognition) {
            const rec = activeRecognition;
            activeRecognition = null;
            try {
                rec.onresult = null;
                rec.onerror = null;
                rec.onend = null;
                rec.stop();
            } catch (_) {}
        }
        if (activeMediaRecorder && activeMediaRecorder.state !== 'inactive') {
            try {
                activeMediaRecorder.stop();
            } catch (_) {}
        } else {
            cleanupMediaTracks();
            if (micState === 'listening') setMicUiState('idle', '');
        }
    }

    function stopSpeakingOnly() {
        speechCancelled = true;
        speechPaused = false;
        if (activeSpeechBubble) {
            updateBubbleSpeakerLabel(activeSpeechBubble, 'idle');
            activeSpeechBubble = null;
        }
        if (window.speechSynthesis) {
            try {
                window.speechSynthesis.cancel();
            } catch (_) {}
        }
        if (currentAudio) {
            try {
                currentAudio.pause();
                currentAudio.src = '';
            } catch (_) {}
            currentAudio = null;
        }
        if (currentAudioUrl) {
            try {
                URL.revokeObjectURL(currentAudioUrl);
            } catch (_) {}
            currentAudioUrl = null;
        }
        setStopButtonVisible(false);
    }

    window.stopWellnessVoice = function stopWellnessVoice() {
        stopSpeakingOnly();
        stopListeningOnly();
    };

    window.addEventListener('pagehide', window.stopWellnessVoice);
    window.addEventListener('beforeunload', window.stopWellnessVoice);

    function detectScriptLanguage(text) {
        const s = text || '';
        if (/[\u0C00-\u0C7F]/.test(s)) return 'te';
        if (/[\u0900-\u097F]/.test(s)) return 'hi';
        if (/[\u0B80-\u0BFF]/.test(s)) return 'ta';
        return 'en';
    }

    function resolveSpeechLanguageCode(text, selectedLang) {
        if (selectedLang === 'en' || selectedLang === 'te' || selectedLang === 'hi' || selectedLang === 'ta') {
            return selectedLang;
        }
        return detectScriptLanguage(text);
    }

    function cleanTextForSpeech(rawText) {
        let s = String(rawText || '');
        s = s.replace(/```[\s\S]*?```/g, ' ');
        s = s.replace(/`([^`]*)`/g, '$1');
        s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '$1');
        s = s.replace(/https?:\/\/\S+/g, ' ');
        s = s.replace(/^#{1,6}\s*/gm, '');
        s = s.replace(/[*_~>]+/g, ' ');
        s = s.replace(/^\s*[-+•]\s+/gm, ' ');
        try {
            s = s.replace(/[\p{Extended_Pictographic}\uFE0F]/gu, '');
        } catch (_) {
            s = s.replace(/[\uD83C-\uDBFF\uDC00-\uDFFF]+/g, '');
        }
        return s.replace(/\s+/g, ' ').trim();
    }

    function splitIntoSpeechChunks(text, maxChunkLen = 175) {
        if (!text) return [];
        const rawSentences = text.split(/(?<=[.!?।\n])\s+/);
        const chunks = [];
        let buffer = '';

        for (const sent of rawSentences) {
            const trimmed = sent.trim();
            if (!trimmed) continue;
            if ((buffer + ' ' + trimmed).trim().length <= maxChunkLen) {
                buffer = (buffer ? buffer + ' ' : '') + trimmed;
            } else {
                if (buffer) chunks.push(buffer);
                if (trimmed.length <= maxChunkLen) {
                    buffer = trimmed;
                } else {
                    const words = trimmed.split(/\s+/);
                    let part = '';
                    for (const w of words) {
                        if ((part + ' ' + w).trim().length <= maxChunkLen) {
                            part = (part ? part + ' ' : '') + w;
                        } else {
                            if (part) chunks.push(part);
                            part = w;
                        }
                    }
                    buffer = part;
                }
            }
        }
        if (buffer) chunks.push(buffer);
        return chunks;
    }

    function loadBrowserVoices() {
        return new Promise((resolve) => {
            if (!window.speechSynthesis || typeof window.speechSynthesis.getVoices !== 'function') {
                resolve([]);
                return;
            }
            const existing = window.speechSynthesis.getVoices();
            if (existing && existing.length > 0) {
                resolve(existing);
                return;
            }
            let done = false;
            const finish = () => {
                if (done) return;
                done = true;
                try {
                    window.speechSynthesis.removeEventListener('voiceschanged', finish);
                } catch (_) {}
                resolve(window.speechSynthesis.getVoices() || []);
            };
            try {
                window.speechSynthesis.addEventListener('voiceschanged', finish);
            } catch (_) {}
            setTimeout(finish, 700);
        });
    }

    function pickBestVoice(voices, langPrefix) {
        const targetBcp = (LANG_TO_BCP47[langPrefix] || 'en-IN').toLowerCase();
        const exact = voices.find((v) => (v.lang || '').toLowerCase() === targetBcp);
        if (exact) return exact;
        return voices.find((v) => {
            const l = (v.lang || '').toLowerCase();
            return l === langPrefix || l.startsWith(langPrefix + '-') || l.startsWith(langPrefix + '_');
        }) || null;
    }

    async function speakReplyText(rawText, triggerBtn = null) {
        // Play/Pause toggle when clicking the currently playing bubble button
        if (triggerBtn && activeSpeechBubble === triggerBtn) {
            if (currentAudio) {
                if (currentAudio.paused) {
                    speechPaused = false;
                    updateBubbleSpeakerLabel(triggerBtn, 'playing');
                    await currentAudio.play().catch(() => {});
                } else {
                    speechPaused = true;
                    updateBubbleSpeakerLabel(triggerBtn, 'paused');
                    currentAudio.pause();
                }
                return;
            }
            if (window.speechSynthesis && window.speechSynthesis.speaking) {
                if (window.speechSynthesis.paused || speechPaused) {
                    speechPaused = false;
                    updateBubbleSpeakerLabel(triggerBtn, 'playing');
                    window.speechSynthesis.resume();
                } else {
                    speechPaused = true;
                    updateBubbleSpeakerLabel(triggerBtn, 'paused');
                    window.speechSynthesis.pause();
                }
                return;
            }
        }

        stopSpeakingOnly();
        speechCancelled = false;
        speechPaused = false;

        const cleaned = cleanTextForSpeech(rawText);
        if (!cleaned) return;

        const targetLangEl = document.getElementById('targetLang');
        const selectedLang = targetLangEl ? targetLangEl.value : 'auto';
        const langPrefix = resolveSpeechLanguageCode(cleaned, selectedLang);
        const targetBcp = LANG_TO_BCP47[langPrefix] || 'en-IN';

        if ('speechSynthesis' in window && typeof SpeechSynthesisUtterance === 'function') {
            const voices = await loadBrowserVoices();
            if (speechCancelled) return;
            const matchedVoice = pickBestVoice(voices, langPrefix);
            if (matchedVoice) {
                const chunks = splitIntoSpeechChunks(cleaned, 175);
                if (!chunks.length) return;
                activeSpeechBubble = triggerBtn;
                updateBubbleSpeakerLabel(triggerBtn, 'playing');
                setStopButtonVisible(true);
                let idx = 0;

                const speakNext = () => {
                    if (speechCancelled || idx >= chunks.length) {
                        if (!speechCancelled) stopSpeakingOnly();
                        return;
                    }
                    const utter = new SpeechSynthesisUtterance(chunks[idx]);
                    utter.voice = matchedVoice;
                    utter.lang = matchedVoice.lang || targetBcp;
                    utter.rate = 0.98;
                    utter.onend = () => {
                        idx += 1;
                        speakNext();
                    };
                    utter.onerror = () => {
                        stopSpeakingOnly();
                        showVoiceToast("Voice output isn't available for this language on your browser.", true);
                    };
                    window.speechSynthesis.speak(utter);
                };

                speakNext();
                return;
            }
        }

        // Optional server TTS fallback if configured & funded (OpenAI tts-1)
        try {
            activeSpeechBubble = triggerBtn;
            updateBubbleSpeakerLabel(triggerBtn, 'playing');
            setStopButtonVisible(true);
            const resp = await fetch('/api/voice/speak', {
                method: 'POST',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text: cleaned.slice(0, 1000), language: langPrefix }),
            });
            if (!resp.ok) {
                stopSpeakingOnly();
                showVoiceToast("No spoken voice is installed on your device for this language — text reply is shown above.", true);
                return;
            }
            const blob = await resp.blob();
            if (speechCancelled) return;
            currentAudioUrl = URL.createObjectURL(blob);
            currentAudio = new Audio(currentAudioUrl);
            currentAudio.onended = () => stopSpeakingOnly();
            currentAudio.onerror = () => {
                stopSpeakingOnly();
                showVoiceToast("Voice output isn't available for this language on your device.", true);
            };
            await currentAudio.play();
        } catch (_) {
            stopSpeakingOnly();
            showVoiceToast("Voice output isn't available for this language on your device.", true);
        }
    }

    function getSupportedRecorderMime() {
        if (typeof MediaRecorder === 'undefined') return '';
        const candidates = [
            'audio/webm;codecs=opus',
            'audio/webm',
            'audio/mp4',
            'audio/ogg;codecs=opus',
            'audio/ogg',
        ];
        if (typeof MediaRecorder.isTypeSupported !== 'function') return '';
        return candidates.find((m) => MediaRecorder.isTypeSupported(m)) || '';
    }

    async function transcribeWithGeminiServer(audioBlob, langHint) {
        setMicUiState('processing', 'Transcribing audio with Gemini...');
        const ext = audioBlob.type.includes('mp4')
            ? 'mp4'
            : audioBlob.type.includes('ogg')
                ? 'ogg'
                : 'webm';
        const formData = new FormData();
        formData.append('audio', audioBlob, `recording.${ext}`);
        formData.append('language', langHint || 'auto');

        try {
            const resp = await fetch('/api/ai/voice/transcribe', {
                method: 'POST',
                credentials: 'include',
                body: formData,
            });
            const data = await resp.json();
            if (!resp.ok || !data.success) {
                showVoiceToast((data && data.error) || 'Voice transcription failed.', true);
                return;
            }
            const transcript = (data && data.text ? data.text : '').trim();
            if (!transcript) {
                showVoiceToast('No speech detected. Please speak clearly and try again.', true);
                return;
            }
            const chatInput = document.getElementById('chatInput');
            if (chatInput) {
                const existing = chatInput.value.trim();
                chatInput.value = existing ? `${existing} ${transcript}` : transcript;
                chatInput.focus();
                lastInputWasVoice = true;
            }
        } catch (_) {
            showVoiceToast('Network error while transcribing voice input.', true);
        } finally {
            setMicUiState('idle', '');
        }
    }

    async function startMediaRecorderCapture(langHint) {
        if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function' || typeof MediaRecorder === 'undefined') {
            showVoiceToast('Microphone capture is unsupported in this browser (HTTPS or localhost required).', true);
            setMicUiState('idle', '');
            return;
        }
        try {
            activeStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        } catch (err) {
            const msg = (err && (err.name === 'NotAllowedError' || err.name === 'PermissionDeniedError'))
                ? 'Microphone permission denied. Enable microphone permission in your browser settings.'
                : 'Unable to access microphone device.';
            showVoiceToast(msg, true);
            setMicUiState('idle', '');
            return;
        }

        const mimeType = getSupportedRecorderMime();
        recordingChunks = [];
        try {
            activeMediaRecorder = mimeType
                ? new MediaRecorder(activeStream, { mimeType })
                : new MediaRecorder(activeStream);
        } catch (_) {
            cleanupMediaTracks();
            showVoiceToast('Audio recording is not supported on this device.', true);
            setMicUiState('idle', '');
            return;
        }

        activeMediaRecorder.ondataavailable = (evt) => {
            if (evt.data && evt.data.size > 0) recordingChunks.push(evt.data);
        };

        activeMediaRecorder.onstop = async () => {
            const chunks = recordingChunks.slice();
            const recMime = (activeMediaRecorder && activeMediaRecorder.mimeType) || mimeType || 'audio/webm';
            recordingChunks = [];
            activeMediaRecorder = null;
            cleanupMediaTracks();

            if (!chunks.length) {
                showVoiceToast('No speech detected. Please try again.', true);
                setMicUiState('idle', '');
                return;
            }
            const blob = new Blob(chunks, { type: recMime });
            await transcribeWithGeminiServer(blob, langHint);
        };

        activeMediaRecorder.start();
        setMicUiState('listening', 'Recording voice...');
        activeTimer = setTimeout(() => stopListeningOnly(), MAX_LISTEN_MS);
    }

    function startBrowserSpeechRecognition(selectedLang) {
        const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
        if (!SpeechRec || !LANG_TO_BCP47[selectedLang]) return false;

        const chatInput = document.getElementById('chatInput');
        const baseText = chatInput ? chatInput.value.trim() : '';
        let committedText = '';
        let hadResult = false;
        let fellBack = false;

        const rec = new SpeechRec();
        activeRecognition = rec;
        rec.lang = LANG_TO_BCP47[selectedLang];
        rec.interimResults = true;
        rec.continuous = true;

        setMicUiState('listening', `Listening (${rec.lang})...`);
        activeTimer = setTimeout(() => stopListeningOnly(), MAX_LISTEN_MS);

        rec.onresult = (event) => {
            let interim = '';
            let finals = '';
            for (let i = 0; i < event.results.length; i++) {
                const seg = event.results[i][0]?.transcript || '';
                if (event.results[i].isFinal) {
                    finals += (finals ? ' ' : '') + seg.trim();
                } else {
                    interim += (interim ? ' ' : '') + seg.trim();
                }
            }
            committedText = finals;
            hadResult = Boolean((committedText || interim).trim());
            if (chatInput) {
                chatInput.value = [baseText, committedText, interim].filter(Boolean).join(' ').trim();
            }
            if (hadResult) lastInputWasVoice = true;
        };

        rec.onerror = async (event) => {
            const errCode = (event && event.error) || '';
            activeRecognition = null;
            if (activeTimer) {
                clearTimeout(activeTimer);
                activeTimer = null;
            }
            if (errCode === 'language-not-supported' || errCode === 'network') {
                fellBack = true;
                await startMediaRecorderCapture(selectedLang);
                return;
            }
            if (errCode === 'not-allowed' || errCode === 'service-not-allowed') {
                showVoiceToast('Microphone permission denied. Please allow microphone access.', true);
            } else if (errCode === 'no-speech') {
                showVoiceToast('No speech detected. Please speak into your microphone.', true);
            } else if (errCode === 'audio-capture') {
                showVoiceToast('No microphone device found.', true);
            } else if (errCode !== 'aborted') {
                showVoiceToast('Voice recognition failed. Please try again.', true);
            }
            setMicUiState('idle', '');
        };

        rec.onend = () => {
            activeRecognition = null;
            if (activeTimer) {
                clearTimeout(activeTimer);
                activeTimer = null;
            }
            if (!fellBack) {
                setMicUiState('idle', '');
                if (hadResult && chatInput) chatInput.focus();
            }
        };

        try {
            rec.start();
            return true;
        } catch (_) {
            activeRecognition = null;
            if (activeTimer) {
                clearTimeout(activeTimer);
                activeTimer = null;
            }
            return false;
        }
    }

    async function handleMicClick() {
        if (micState === 'processing') return;
        if (micState === 'listening') {
            stopListeningOnly();
            return;
        }

        stopSpeakingOnly();
        const targetLangEl = document.getElementById('targetLang');
        const selectedLang = (targetLangEl ? targetLangEl.value : 'auto') || 'auto';

        // Auto mode or unsupported Web Speech API -> MediaRecorder + Gemini multimodal transcription
        if (selectedLang === 'auto') {
            await startMediaRecorderCapture('auto');
            return;
        }
        const started = startBrowserSpeechRecognition(selectedLang);
        if (!started) {
            await startMediaRecorderCapture(selectedLang);
        }
    }

    window.initWellnessChat = async function initWellnessChat() {
        try {
            const chatInput = document.getElementById('chatInput');
            const sendBtn = document.getElementById('sendChat');
            const historyEl = document.getElementById('chatHistory');
            const targetLangEl = document.getElementById('targetLang');
            const clearBtn = document.getElementById('clearChat');
            const micBtn = document.getElementById('voiceMicBtn');
            const autoReadChk = document.getElementById('voiceAutoRead');
            const stopBtn = document.getElementById('voiceStopBtn');

            if (!chatInput || !sendBtn || !historyEl) return false;
            if (sendBtn.getAttribute('data-voice-bound') === '1') return true;
            sendBtn.setAttribute('data-voice-bound', '1');

            if (autoReadChk) {
                let savedAuto = false;
                try { savedAuto = sessionStorage.getItem(AUTO_READ_SESSION_KEY) === '1'; } catch (_) {}
                autoReadChk.checked = savedAuto;
                autoReadChk.addEventListener('change', () => {
                    try {
                        sessionStorage.setItem(AUTO_READ_SESSION_KEY, autoReadChk.checked ? '1' : '0');
                    } catch (_) {}
                    if (!autoReadChk.checked) stopSpeakingOnly();
                });
            }

            function renderWelcome(welcomeText) {
                historyEl.innerHTML = '';
                const p = document.createElement('p');
                p.style.cssText = 'color:#CBD5E1; display:flex; align-items:flex-start; gap:8px; margin:0;';
                const msg = welcomeText || "Hello! I'm your Vital Sense AI Assistant. I can help you understand general health information, appointments, medication reminders, and how to use Vital Sense. How can I help you today?";
                p.innerHTML = '<i data-lucide="bot" class="icon-sm" style="color:#00D9FF; flex-shrink:0; margin-top:2px;"></i><span><strong>AI Assistant:</strong> </span>';
                p.querySelector('span').appendChild(document.createTextNode(msg));
                historyEl.appendChild(p);
                if (typeof window.refreshIcons === 'function') window.refreshIcons();
            }

            function appendMessage(role, text, options = {}) {
                const wrapper = document.createElement('div');
                wrapper.style.margin = '8px 0';
                wrapper.style.padding = '10px 13px';
                wrapper.style.borderRadius = '10px';
                wrapper.style.maxWidth = '92%';
                wrapper.style.whiteSpace = 'pre-wrap';

                const bodyText = document.createElement('div');
                bodyText.textContent = text;
                wrapper.appendChild(bodyText);

                if (role === 'user') {
                    wrapper.style.background = '#0F2A3A';
                    wrapper.style.alignSelf = 'flex-end';
                    wrapper.style.color = '#E0F7FF';
                    wrapper.style.marginLeft = 'auto';
                    wrapper.style.border = '1px solid rgba(56, 189, 248, 0.2)';
                } else {
                    wrapper.style.background = options.isError ? 'rgba(127, 29, 29, 0.35)' : '#081424';
                    wrapper.style.color = options.isError ? '#FECACA' : '#E2E8F0';
                    wrapper.style.border = options.isError ? '1px solid rgba(248, 113, 113, 0.35)' : '1px solid rgba(255, 255, 255, 0.06)';

                    const actionsRow = document.createElement('div');
                    actionsRow.style.cssText = 'display:flex; gap:8px; flex-wrap:wrap; align-items:center;';

                    if (options.withSpeaker) {
                        const spkBtn = document.createElement('button');
                        spkBtn.type = 'button';
                        spkBtn.className = 'voice-speaker-btn';
                        spkBtn.setAttribute('aria-label', 'Listen to AI reply');
                        spkBtn.innerHTML = '<i data-lucide="volume-2" class="icon-xs"></i><span>Listen</span>';
                        spkBtn.addEventListener('click', () => speakReplyText(text, spkBtn));
                        actionsRow.appendChild(spkBtn);

                        if (options.autoSpeak && options.replyKey && !autoSpokenKeys.has(options.replyKey)) {
                            autoSpokenKeys.add(options.replyKey);
                            speakReplyText(text, spkBtn);
                        }
                    }

                    if (options.retryMessage !== undefined) {
                        const retryBtn = document.createElement('button');
                        retryBtn.type = 'button';
                        retryBtn.className = 'voice-speaker-btn';
                        retryBtn.setAttribute('aria-label', 'Retry message');
                        retryBtn.innerHTML = '<i data-lucide="refresh-cw" class="icon-xs"></i><span>Retry</span>';
                        retryBtn.addEventListener('click', () => {
                            if (wrapper.parentNode === historyEl) historyEl.removeChild(wrapper);
                            sendMessage(options.retryMessage, options.retryViaVoice);
                        });
                        actionsRow.appendChild(retryBtn);
                    }

                    if (actionsRow.childElementCount > 0) {
                        wrapper.appendChild(actionsRow);
                    }
                }

                historyEl.appendChild(wrapper);
                historyEl.scrollTop = historyEl.scrollHeight;
                if (typeof window.refreshIcons === 'function') window.refreshIcons();
                return wrapper;
            }

            async function sendMessage(overrideText = null, overrideVoice = null) {
                if (chatBusy) return;
                const raw = overrideText !== null ? overrideText : chatInput.value;
                const text = String(raw || '').trim();
                if (!text) return;

                if (micState === 'listening') stopListeningOnly();

                const usedVoice = overrideVoice !== null ? Boolean(overrideVoice) : lastInputWasVoice;
                if (overrideText === null) {
                    lastInputWasVoice = false;
                    chatInput.value = '';
                    appendMessage('user', text);
                }

                const payload = {
                    message: text,
                    language: (targetLangEl ? targetLangEl.value : 'auto') || 'auto',
                    via_voice: usedVoice,
                };

                chatBusy = true;
                sendBtn.disabled = true;
                const thinkingNode = appendMessage('assistant', 'Thinking...');

                try {
                    const resp = await fetch('/api/ai/chat', {
                        method: 'POST',
                        credentials: 'include',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(payload),
                    });
                    const data = await resp.json();
                    if (thinkingNode && thinkingNode.parentNode === historyEl) {
                        historyEl.removeChild(thinkingNode);
                    }

                    if (resp.ok && data && data.success && data.reply) {
                        const replyKey = `${Date.now()}:${data.history_length || ''}`;
                        appendMessage('assistant', data.reply, {
                            withSpeaker: true,
                            autoSpeak: Boolean(autoReadChk && autoReadChk.checked),
                            replyKey,
                        });
                    } else {
                        appendMessage('assistant', (data && data.error) || 'Could not generate a response.', {
                            isError: true,
                            retryMessage: text,
                            retryViaVoice: usedVoice,
                        });
                    }
                } catch (_) {
                    if (thinkingNode && thinkingNode.parentNode === historyEl) {
                        historyEl.removeChild(thinkingNode);
                    }
                    appendMessage('assistant', 'Network error contacting Vital Sense AI. Check your connection and retry.', {
                        isError: true,
                        retryMessage: text,
                        retryViaVoice: usedVoice,
                    });
                } finally {
                    chatBusy = false;
                    sendBtn.disabled = false;
                }
            }

            // Load server config + restore current user's isolated session history
            try {
                const cfgResp = await fetch('/api/ai/chat/config', { credentials: 'include' });
                if (cfgResp.ok) {
                    const cfg = await cfgResp.json();
                    if (cfg && cfg.welcome_message) {
                        renderWelcome(cfg.welcome_message);
                    }
                    if (cfg && !cfg.configured) {
                        showVoiceToast('Gemini API key (GEMINI_API_KEY) is not configured on the server.', true);
                    }
                    if (cfg && Array.isArray(cfg.history) && cfg.history.length > 0) {
                        cfg.history.forEach((turn) => {
                            appendMessage(
                                turn.role === 'model' ? 'assistant' : 'user',
                                turn.text,
                                { withSpeaker: turn.role === 'model' }
                            );
                        });
                    }
                }
            } catch (_) {}

            sendBtn.addEventListener('click', () => sendMessage());
            chatInput.addEventListener('keydown', (e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    sendMessage();
                }
            });
            chatInput.addEventListener('input', () => {
                if (!chatInput.value.trim()) lastInputWasVoice = false;
            });

            document.querySelectorAll('#aiSuggestedChips .ai-chip').forEach((chip) => {
                chip.addEventListener('click', () => {
                    const q = chip.getAttribute('data-q') || chip.textContent || '';
                    if (!q.trim()) return;
                    chatInput.value = q.trim();
                    sendMessage();
                });
            });

            if (clearBtn) {
                clearBtn.addEventListener('click', async () => {
                    if (!confirm('Clear your current AI conversation history?')) return;
                    window.stopWellnessVoice();
                    autoSpokenKeys.clear();
                    try {
                        await fetch('/api/ai/chat/clear', { method: 'POST', credentials: 'include' });
                    } catch (_) {}
                    renderWelcome();
                    showVoiceToast('Conversation history cleared.', false);
                });
            }

            if (micBtn) micBtn.addEventListener('click', handleMicClick);
            if (stopBtn) stopBtn.addEventListener('click', stopSpeakingOnly);

            window._wellnessChatInitialized = true;
            return true;
        } catch (e) {
            console.error('initWellnessChat error', e);
            return false;
        }
    };

    document.addEventListener('DOMContentLoaded', () => {
        try { window.initWellnessChat(); } catch (_) {}
    });
})();
