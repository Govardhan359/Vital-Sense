/**
 * Multilingual Wellness AI Chatbot + Voice Input (Web Speech / Whisper) & Voice Output (speechSynthesis / OpenAI TTS)
 */
(function () {
    'use strict';

    const AUTO_READ_SESSION_KEY = 'vs_voice_auto_read';
    const PRIVACY_SEEN_KEY = 'vs_voice_privacy_seen';
    const MAX_LISTEN_MS = 60000;

    let activeRecognition = null;
    let activeMediaRecorder = null;
    let activeStream = null;
    let activeTimer = null;
    let recordingChunks = [];
    let micState = 'idle'; // 'idle' | 'listening' | 'processing'
    let currentAudio = null;
    let currentAudioUrl = null;
    let speechCancelled = false;
    let lastInputWasVoice = false;

    const LANG_TO_BCP47 = {
        en: 'en-IN',
        te: 'te-IN',
        hi: 'hi-IN',
    };

    function showVoiceToast(message, isError = true) {
        const toast = document.getElementById('voiceToast');
        if (!toast) return;
        toast.textContent = message;
        toast.style.background = isError ? 'rgba(127, 29, 29, 0.85)' : 'rgba(6, 78, 59, 0.85)';
        toast.style.border = isError ? '1px solid rgba(248, 113, 113, 0.5)' : '1px solid rgba(52, 211, 153, 0.5)';
        toast.style.color = isError ? '#FECACA' : '#A7F3D0';
        toast.classList.add('show');
        clearTimeout(toast._hideTimer);
        toast._hideTimer = setTimeout(() => toast.classList.remove('show'), 5500);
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
                btn.setAttribute('aria-label', 'Stop voice input');
                if (label) label.textContent = 'Listening... (Tap to Stop)';
            } else if (nextState === 'processing') {
                btn.classList.add('processing');
                btn.disabled = true;
                btn.setAttribute('aria-pressed', 'false');
                btn.setAttribute('aria-label', 'Processing voice audio');
                if (label) label.textContent = 'Processing...';
            } else {
                btn.disabled = false;
                btn.setAttribute('aria-pressed', 'false');
                btn.setAttribute('aria-label', 'Start voice input');
                if (label) label.textContent = 'Voice Input';
            }
        }
        if (statusEl) {
            statusEl.textContent = statusText;
        }
    }

    function setStopButtonVisible(visible) {
        const stopBtn = document.getElementById('voiceStopBtn');
        if (stopBtn) {
            stopBtn.style.display = visible ? 'inline-flex' : 'none';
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
            if (micState === 'listening') {
                setMicUiState('idle', '');
            }
        }
    }

    function stopSpeakingOnly() {
        speechCancelled = true;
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
        return 'en';
    }

    function resolveSpeechLanguageCode(text, selectedLang) {
        if (selectedLang === 'en' || selectedLang === 'te' || selectedLang === 'hi') {
            return selectedLang;
        }
        return detectScriptLanguage(text);
    }

    function cleanTextForSpeech(rawText) {
        let s = String(rawText || '');
        // Remove fenced code blocks and inline code backticks
        s = s.replace(/```[\s\S]*?```/g, ' ');
        s = s.replace(/`([^`]*)`/g, '$1');
        // Replace markdown links [text](url) with text and strip bare URLs
        s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '$1');
        s = s.replace(/https?:\/\/\S+/g, ' ');
        // Strip markdown headings, emphasis, bullets, blockquotes
        s = s.replace(/^#{1,6}\s*/gm, '');
        s = s.replace(/[*_~>]+/g, ' ');
        s = s.replace(/^\s*[-+•]\s+/gm, ' ');
        // Strip emojis / pictographs
        try {
            s = s.replace(/[\p{Extended_Pictographic}\uFE0F]/gu, '');
        } catch (_) {
            // Fallback for older regex engines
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
        const prefixMatch = voices.find((v) => {
            const l = (v.lang || '').toLowerCase();
            return l === langPrefix || l.startsWith(langPrefix + '-') || l.startsWith(langPrefix + '_');
        });
        return prefixMatch || null;
    }

    async function speakViaServerFallback(cleanedText, langPrefix) {
        const truncated = cleanedText.slice(0, 1000);
        try {
            setStopButtonVisible(true);
            const resp = await fetch('/api/voice/speak', {
                method: 'POST',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text: truncated, language: langPrefix }),
            });
            if (!resp.ok) {
                setStopButtonVisible(false);
                showVoiceToast("Voice output isn't available for this language on your device.", true);
                return false;
            }
            const blob = await resp.blob();
            if (speechCancelled) return false;
            currentAudioUrl = URL.createObjectURL(blob);
            currentAudio = new Audio(currentAudioUrl);
            currentAudio.onended = () => stopSpeakingOnly();
            currentAudio.onerror = () => {
                stopSpeakingOnly();
                showVoiceToast("Voice output isn't available for this language on your device.", true);
            };
            await currentAudio.play();
            return true;
        } catch (_) {
            stopSpeakingOnly();
            showVoiceToast("Voice output isn't available for this language on your device.", true);
            return false;
        }
    }

    async function speakReplyText(rawText) {
        stopSpeakingOnly();
        speechCancelled = false;

        const cleaned = cleanTextForSpeech(rawText);
        if (!cleaned) return;

        const targetLangEl = document.getElementById('targetLang');
        const selectedLang = targetLangEl ? targetLangEl.value : '';
        const langPrefix = resolveSpeechLanguageCode(cleaned, selectedLang);
        const targetBcp = LANG_TO_BCP47[langPrefix] || 'en-IN';

        if ('speechSynthesis' in window && typeof SpeechSynthesisUtterance === 'function') {
            const voices = await loadBrowserVoices();
            if (speechCancelled) return;
            const matchedVoice = pickBestVoice(voices, langPrefix);
            if (matchedVoice) {
                const chunks = splitIntoSpeechChunks(cleaned, 175);
                if (!chunks.length) return;
                setStopButtonVisible(true);
                let idx = 0;

                const speakNextChunk = () => {
                    if (speechCancelled || idx >= chunks.length) {
                        if (!speechCancelled) setStopButtonVisible(false);
                        return;
                    }
                    const utter = new SpeechSynthesisUtterance(chunks[idx]);
                    utter.voice = matchedVoice;
                    utter.lang = matchedVoice.lang || targetBcp;
                    utter.rate = 0.98;
                    utter.onend = () => {
                        idx += 1;
                        speakNextChunk();
                    };
                    utter.onerror = async () => {
                        if (!speechCancelled) {
                            stopSpeakingOnly();
                            speechCancelled = false;
                            await speakViaServerFallback(cleaned, langPrefix);
                        }
                    };
                    window.speechSynthesis.speak(utter);
                };

                speakNextChunk();
                return;
            }
        }

        // Browser lacked a voice for this language (e.g. Telugu) -> OpenAI tts-1 fallback
        await speakViaServerFallback(cleaned, langPrefix);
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

    async function transcribeWithServer(audioBlob, langHint) {
        setMicUiState('processing', 'Transcribing audio...');
        const ext = audioBlob.type.includes('mp4')
            ? 'mp4'
            : audioBlob.type.includes('ogg')
                ? 'ogg'
                : 'webm';
        const formData = new FormData();
        formData.append('audio', audioBlob, `recording.${ext}`);
        if (langHint) formData.append('language', langHint);

        try {
            const resp = await fetch('/api/voice/transcribe', {
                method: 'POST',
                credentials: 'include',
                body: formData,
            });
            const data = await resp.json();
            if (!resp.ok) {
                showVoiceToast((data && data.message) || 'Voice transcription failed.', true);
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
            showVoiceToast('No internet connection or server unreachable during transcription.', true);
        } finally {
            setMicUiState('idle', '');
        }
    }

    async function startMediaRecorderCapture(langHint) {
        if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function' || typeof MediaRecorder === 'undefined') {
            showVoiceToast('Voice recording is not supported in this browser (HTTPS or localhost required).', true);
            setMicUiState('idle', '');
            return;
        }
        try {
            activeStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        } catch (err) {
            const msg = (err && (err.name === 'NotAllowedError' || err.name === 'PermissionDeniedError'))
                ? 'Microphone permission denied. Please allow microphone access in browser settings.'
                : 'Could not access microphone on this device.';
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
            if (evt.data && evt.data.size > 0) {
                recordingChunks.push(evt.data);
            }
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
            await transcribeWithServer(blob, langHint);
        };

        activeMediaRecorder.start();
        setMicUiState('listening', 'Listening...');
        activeTimer = setTimeout(() => {
            stopListeningOnly();
        }, MAX_LISTEN_MS);
    }

    function startBrowserSpeechRecognition(selectedLang) {
        const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
        if (!SpeechRec) {
            return false;
        }

        const chatInput = document.getElementById('chatInput');
        const baseText = chatInput ? chatInput.value.trim() : '';
        let committedText = '';
        let hadResult = false;
        let fellBackToWhisper = false;

        const rec = new SpeechRec();
        activeRecognition = rec;
        rec.lang = LANG_TO_BCP47[selectedLang] || 'en-IN';
        rec.interimResults = true;
        rec.continuous = true;

        setMicUiState('listening', `Listening (${rec.lang})...`);
        activeTimer = setTimeout(() => {
            stopListeningOnly();
        }, MAX_LISTEN_MS);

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
            const combined = [baseText, committedText, interim].filter(Boolean).join(' ').trim();
            if (chatInput) {
                chatInput.value = combined;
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
            if (errCode === 'language-not-supported') {
                fellBackToWhisper = true;
                await startMediaRecorderCapture(selectedLang);
                return;
            }
            if (errCode === 'not-allowed' || errCode === 'service-not-allowed') {
                showVoiceToast('Microphone permission denied. Please allow microphone access.', true);
            } else if (errCode === 'no-speech') {
                showVoiceToast('No speech detected. Please speak into your microphone.', true);
            } else if (errCode === 'network') {
                showVoiceToast('No internet connection for speech recognition.', true);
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
            if (!fellBackToWhisper) {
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
        const privacyEl = document.getElementById('voicePrivacyNote');
        if (privacyEl) {
            privacyEl.style.display = 'block';
            try { localStorage.setItem(PRIVACY_SEEN_KEY, '1'); } catch (_) {}
        }

        if (micState === 'processing') return;
        if (micState === 'listening') {
            stopListeningOnly();
            return;
        }

        // Cancel active speech playback before opening microphone
        stopSpeakingOnly();

        const targetLangEl = document.getElementById('targetLang');
        const selectedLang = targetLangEl ? targetLangEl.value : '';

        // Auto mode or unsupported Web Speech API -> MediaRecorder + OpenAI Whisper
        if (!selectedLang) {
            await startMediaRecorderCapture('');
            return;
        }
        const startedBrowser = startBrowserSpeechRecognition(selectedLang);
        if (!startedBrowser) {
            await startMediaRecorderCapture(selectedLang);
        }
    }

    window.initWellnessChat = function initWellnessChat() {
        try {
            const chatInput = document.getElementById('chatInput');
            const sendBtn = document.getElementById('sendChat');
            const historyEl = document.getElementById('chatHistory');
            const targetLangEl = document.getElementById('targetLang');
            const clearBtn = document.getElementById('clearChat');
            const micBtn = document.getElementById('voiceMicBtn');
            const autoReadChk = document.getElementById('voiceAutoRead');
            const stopBtn = document.getElementById('voiceStopBtn');
            const privacyEl = document.getElementById('voicePrivacyNote');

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

            if (privacyEl) {
                try {
                    if (localStorage.getItem(PRIVACY_SEEN_KEY) === '1') {
                        privacyEl.style.opacity = '0.72';
                    }
                } catch (_) {}
            }

            function appendMessage(role, text, options = {}) {
                const wrapper = document.createElement('div');
                wrapper.style.margin = '8px 0';
                wrapper.style.padding = '10px 12px';
                wrapper.style.borderRadius = '8px';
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
                } else {
                    wrapper.style.background = '#081424';
                    wrapper.style.color = '#E0E0E0';
                    if (options.withSpeaker) {
                        const spkBtn = document.createElement('button');
                        spkBtn.type = 'button';
                        spkBtn.className = 'voice-speaker-btn';
                        spkBtn.setAttribute('aria-label', 'Listen to AI reply');
                        spkBtn.innerHTML = '<i data-lucide="volume-2" class="icon-xs"></i><span>Listen</span>';
                        spkBtn.addEventListener('click', () => speakReplyText(text));
                        wrapper.appendChild(spkBtn);
                    }
                }

                historyEl.appendChild(wrapper);
                historyEl.scrollTop = historyEl.scrollHeight;
                if (typeof window.refreshIcons === 'function') window.refreshIcons();
                return wrapper;
            }

            async function sendMessage() {
                const text = chatInput.value.trim();
                if (!text) return;
                if (micState === 'listening') stopListeningOnly();

                const usedVoice = lastInputWasVoice;
                lastInputWasVoice = false;

                appendMessage('user', text);
                chatInput.value = '';

                const payload = { message: text, via_voice: usedVoice };
                const lang = targetLangEl ? targetLangEl.value : '';
                if (lang) payload.target_lang = lang;

                const thinkingNode = appendMessage('assistant', '…thinking…');
                try {
                    const resp = await fetch('/api/chat', {
                        method: 'POST',
                        credentials: 'include',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(payload),
                    });
                    const data = await resp.json();
                    if (thinkingNode && thinkingNode.parentNode === historyEl) {
                        historyEl.removeChild(thinkingNode);
                    }

                    if (resp.ok && data && data.reply) {
                        appendMessage('assistant', data.reply, { withSpeaker: true });
                        if (autoReadChk && autoReadChk.checked) {
                            speakReplyText(data.reply);
                        }
                    } else {
                        appendMessage('assistant', (data && data.error) || 'Failed to get a response from the assistant.');
                    }
                } catch (err) {
                    if (thinkingNode && thinkingNode.parentNode === historyEl) {
                        historyEl.removeChild(thinkingNode);
                    }
                    appendMessage('assistant', 'Network error: ' + (err.message || err));
                }
            }

            sendBtn.addEventListener('click', sendMessage);
            chatInput.addEventListener('keydown', (e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    sendMessage();
                }
            });
            chatInput.addEventListener('input', () => {
                if (!chatInput.value.trim()) lastInputWasVoice = false;
            });

            if (clearBtn) {
                clearBtn.addEventListener('click', () => {
                    window.stopWellnessVoice();
                    historyEl.innerHTML = 'Start a conversation about wellness...';
                });
            }
            if (micBtn) {
                micBtn.addEventListener('click', handleMicClick);
            }
            if (stopBtn) {
                stopBtn.addEventListener('click', stopSpeakingOnly);
            }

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
