# Vital Sense — Gemini AI Chatbot & Multilingual Voice Assistant Setup

This guide explains how the unified **Google Gemini AI Assistant + Multilingual Voice Assistant** works in Vital Sense and how to configure, run, and troubleshoot it.

---

## 1. Environment Variables (`.env`)

Ensure your `.env` file (excluded from Git via `.gitignore`) contains:

```env
GEMINI_API_KEY=your_google_gemini_api_key
GEMINI_MODEL=gemini-3.5-flash-lite
```

- `GEMINI_API_KEY` is read strictly on the Flask backend (`gemini_assistant.py`). It is never exposed in HTML templates or frontend JavaScript.
- If `GEMINI_API_KEY` is missing or invalid, the app continues running normally and the chat endpoint returns a clear error with retry guidance.

---

## 2. Required Dependencies

The official Google Gen AI SDK (`google-genai`) is listed in `requirements.txt`:

```powershell
.\venv\Scripts\pip.exe install -r requirements.txt
```

Key dependency added:
- `google-genai>=1.0.0` (verified on `google-genai==3.9.0` with `gemini-3.5-flash-lite`, `gemini-3.5-flash`, `gemini-3.1-flash-lite`).

---

## 3. Running the Application (Windows PowerShell)

```powershell
.\venv\Scripts\python.exe run.py
```

Open **`http://127.0.0.1:5001`** (or `http://localhost:5001`), sign in as a patient, and click **Wellness Hub** in the navbar or the floating **AI Assistant** button.

---

## 4. Supported Languages & Scripts

| Language | Dropdown Value | Native Script | Mixed / Tanglish |
|---|---|---|---|
| **Auto (Match Input Language)** | `auto` | Auto-detected from prompt/speech | Supported (e.g., Telugu-English Tanglish) |
| **English** | `en` | Latin | Supported |
| **తెలుగు (Telugu)** | `te` | తెలుగు (`U+0C00–U+0C7F`) | Responds in Telugu script |
| **हिन्दी (Hindi)** | `hi` | हिन्दी (`U+0900–U+097F`) | Responds in Devanagari |
| **தமிழ் (Tamil)** | `ta` | தமிழ் (`U+0B80–U+0BFF`) | Responds in Tamil script |

Google Fonts (`Noto Sans Telugu`, `Noto Sans Devanagari`, `Noto Sans Tamil`) are included in `templates/index.html` so Unicode scripts render cleanly across browsers.

---

## 5. Voice Architecture & Browser Limitations

Rather than claiming Gemini Live real-time bidirectional audio streaming (`bidiGenerateContent` is not exposed for `gemini-3.5-flash-lite`), Vital Sense uses a reliable multi-step voice pipeline:

1. **Speech Input (Speech-to-Text):**
   - **Specific Language (`en` / `te` / `hi` / `ta`)**: Uses browser `SpeechRecognition` / `webkitSpeechRecognition` (`en-IN`, `te-IN`, `hi-IN`, `ta-IN`) with live interim preview into the editable message box.
   - **Auto Mode or Unsupported Browsers (e.g., Firefox, or `language-not-supported` on desktop OS)**: Captures microphone audio in the browser via `MediaRecorder` (`audio/webm`, `audio/mp4`, `audio/ogg`) and posts it in memory to `POST /api/ai/voice/transcribe`, where **Gemini `gemini-3.5-flash-lite`** transcribes speech cleanly without saving audio to disk.
2. **AI Generation:**
   - Sends the edited text to `POST /api/ai/chat`, preserving per-user multi-turn context across text/voice and mid-conversation language switches.
3. **Speech Output (Text-to-Speech):**
   - Uses browser `window.speechSynthesis` (selecting best matching `en-IN`, `te-IN`, `hi-IN`, or `ta-IN` voice after `voiceschanged`, stripping markdown/URLs/emojis, and chunking sentences to prevent Chrome playback cutoffs) with **Listen / Pause / Resume / Stop** controls and a session-only **Read replies aloud** toggle.
   - **OS/Browser Limitation Note:** On Windows/macOS/Linux desktops where Telugu (`te-IN`) or Tamil (`ta-IN`) voices are not installed at the OS level, Vital Sense attempts optional `/api/voice/speak` fallback if configured, or displays a clear notice while keeping the native-script text reply visible.

---

## 6. Browser Microphone Permissions

1. Browser microphone access (`getUserMedia` / `SpeechRecognition`) requires **HTTPS** or **`http://localhost` / `http://127.0.0.1`**.
2. Click the **Voice Input** button and choose **Allow** when your browser asks for microphone access.
3. If previously blocked in Chrome/Edge: click the **Site Settings (lock/tune icon)** in the address bar -> set **Microphone** to **Allow** -> refresh the page.

---

## 7. Backend Endpoints

- `GET /api/ai/chat/config` — Returns configured state, language options, suggested questions, welcome message, and the logged-in user's active session history.
- `POST /api/ai/chat` — Sends text (and optional `language` + `via_voice`) to Gemini with non-diagnostic healthcare instructions and per-user isolated context.
- `POST /api/ai/chat/clear` — Clears only the authenticated user's conversation history.
- `POST /api/ai/voice/transcribe` — Transcribes multipart audio (`<= 10 MB`, `webm`/`ogg`/`mp4`/`wav`/`m4a`) in memory via Gemini multimodal `generate_content`.

---

## 8. Privacy & Healthcare Safety

- **Non-Diagnostic Scope:** System instructions strictly prohibit diagnosing conditions, prescribing drugs, changing dosages, or telling patients to stop medications. Urgent symptoms direct users to seek immediate medical care or emergency services.
- **Per-User Isolation & No Audio Storage:** Conversations are isolated strictly by `session['user_id']` (staff accounts receive `403` isolation), audio recordings are processed strictly in memory (`io.BytesIO`) and discarded immediately, and message content/API keys are never logged.

---

## 9. Troubleshooting

- **`Gemini API key is not configured`**: Add `GEMINI_API_KEY=...` to `.env` and restart `run.py`.
- **Microphone permission denied / unsupported browser**: Verify you are accessing via `http://127.0.0.1:5001` or `https://...` and check Windows Settings -> Privacy & security -> Microphone.
- **No spoken audio for Telugu or Tamil**: Install the Telugu/Tamil Windows Text-to-Speech voice pack in Windows **Settings -> Time & language -> Speech**, or rely on the native-script text output.
