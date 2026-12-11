# ============================================
# VITAL SENSE - GEMINI AI CHATBOT & VOICE ASSISTANT
# File: gemini_assistant.py
# ============================================

from collections import defaultdict
import os
import re
import sys
import threading
import time

from flask import Blueprint, jsonify, request, session
from google import genai
from google.genai import types

# Resolve main app module cleanly whether started via run.py or app.py
_main = sys.modules.get('__main__')
if _main is not None and hasattr(_main, 'login_required'):
    _app_module = _main
else:
    import app as _app_module

login_required = _app_module.login_required

gemini_ai_bp = Blueprint('gemini_ai', __name__)

DEFAULT_GEMINI_MODEL = 'gemini-3.5-flash-lite'
FALLBACK_GEMINI_MODELS = (
    'gemini-3.5-flash-lite',
    'gemini-3.5-flash',
    'gemini-3.1-flash-lite',
)

MAX_MESSAGE_CHARS = 2000
MAX_HISTORY_MESSAGES = 20  # 10 user/model turns per authenticated user
MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB
RATE_LIMIT_MAX = 30
RATE_LIMIT_WINDOW_SECONDS = 60

SUPPORTED_LANGUAGES = (
    {'code': 'auto', 'label': 'Auto (Match Input Language)', 'bcp47': ''},
    {'code': 'en', 'label': 'English', 'bcp47': 'en-IN'},
    {'code': 'te', 'label': 'తెలుగు (Telugu)', 'bcp47': 'te-IN'},
    {'code': 'hi', 'label': 'हिन्दी (Hindi)', 'bcp47': 'hi-IN'},
    {'code': 'ta', 'label': 'தமிழ் (Tamil)', 'bcp47': 'ta-IN'},
)

WELCOME_MESSAGE = (
    "Hello! I'm your Vital Sense AI Assistant. I can help you understand general health information, "
    "appointments, medication reminders, and how to use Vital Sense. How can I help you today?"
)

SUGGESTED_QUESTIONS = [
    "How do I book an appointment?",
    "How do medication reminders work?",
    "What is blood pressure?",
    "How can I prepare for a doctor's appointment?",
]

ALLOWED_AUDIO_MIMES = {
    'audio/webm': '.webm',
    'video/webm': '.webm',
    'audio/ogg': '.ogg',
    'application/ogg': '.ogg',
    'audio/mp4': '.mp4',
    'audio/m4a': '.m4a',
    'audio/x-m4a': '.m4a',
    'audio/aac': '.aac',
    'audio/wav': '.wav',
    'audio/x-wav': '.wav',
    'audio/wave': '.wav',
}

EXT_TO_AUDIO_MIME = {
    '.webm': 'audio/webm',
    '.ogg': 'audio/ogg',
    '.mp4': 'audio/mp4',
    '.m4a': 'audio/mp4',
    '.aac': 'audio/aac',
    '.wav': 'audio/wav',
}

_conv_lock = threading.Lock()
_user_conversations = defaultdict(list)  # user_id -> list[{'role': 'user'|'model', 'text': str}]

_rate_lock = threading.Lock()
_user_requests = defaultdict(list)


def _check_rate_limit(user_id):
    """Allow up to RATE_LIMIT_MAX requests per user per 60 seconds."""
    now = time.monotonic()
    with _rate_lock:
        recent = [t for t in _user_requests[user_id] if now - t < RATE_LIMIT_WINDOW_SECONDS]
        if len(recent) >= RATE_LIMIT_MAX:
            _user_requests[user_id] = recent
            return False
        recent.append(now)
        _user_requests[user_id] = recent
        return True


def _get_gemini_client():
    """Return configured google-genai Client cleanly without exposing GEMINI_API_KEY."""
    flask_app = getattr(_app_module, 'app', None)
    is_testing = bool(flask_app and flask_app.config.get('TESTING'))
    if not is_testing:
        try:
            from dotenv import load_dotenv
            env_path = os.path.join(os.path.abspath(os.path.dirname(__file__)), '.env')
            if os.path.isfile(env_path):
                load_dotenv(env_path, override=True)
        except Exception:
            pass

    api_key = (os.getenv('GEMINI_API_KEY') or '').strip()
    if not api_key:
        return None, ''
    return genai.Client(api_key=api_key, http_options={'timeout': 25000}), api_key


def _normalize_language(raw_lang):
    val = (raw_lang or 'auto').strip().lower()
    if not val or val == 'auto':
        return 'auto'
    if val in ('en', 'english') or val.startswith('en-'):
        return 'en'
    if val in ('te', 'telugu') or val.startswith('te-'):
        return 'te'
    if val in ('hi', 'hindi') or val.startswith('hi-'):
        return 'hi'
    if val in ('ta', 'tamil') or val.startswith('ta-'):
        return 'ta'
    return 'auto'


def _detect_script_language(text):
    s = text or ''
    if re.search(r'[\u0C00-\u0C7F]', s):
        return 'te'
    if re.search(r'[\u0900-\u097F]', s):
        return 'hi'
    if re.search(r'[\u0B80-\u0BFF]', s):
        return 'ta'
    return 'en'


def _build_system_instruction(language, via_voice=False):
    """Build strict non-diagnostic healthcare assistant & multilingual instructions."""
    base = (
        "You are the Vital Sense AI Healthcare Assistant. "
        "Your role is to provide clear, empathetic, general health education and explain how to use Vital Sense features.\n\n"
        "STRICT SAFETY RULES:\n"
        "1. You are strictly a NON-DIAGNOSTIC healthcare information assistant. NEVER diagnose diseases or medical conditions.\n"
        "2. NEVER prescribe medications, recommend starting new medicines, recommend changing medication dosages, or tell patients to stop prescribed medication.\n"
        "3. NEVER replace a qualified healthcare professional. Encourage patients to consult a licensed doctor for personal medical concerns.\n"
        "4. If the patient mentions potentially urgent or severe symptoms (e.g., chest pain, trouble breathing, severe bleeding, sudden weakness, high fever with confusion, fainting), "
        "advise them to seek immediate in-person medical attention or call local emergency services right away.\n"
        "5. NEVER invent patient records, vitals, appointments, test results, or medication history, and NEVER claim to have accessed private medical records.\n\n"
        "VITAL SENSE FEATURES YOU CAN EXPLAIN:\n"
        "- OP Appointments (/appointments): Select department, choose nearby hospital, pick an available date & time slot, book or cancel.\n"
        "- Medication Reminders (Dashboard): Add medication name, optional dosage instructed by their doctor, scheduled time, lead time (default 15 minutes), start/end dates, repeat frequency (daily, selected weekdays, one-time), pause/resume/edit/delete, and delivery history.\n"
        "- Vitals & Wellness: Patients can log Heart Rate, SpO2, and Stress Level on Dashboard, manage Emergency Contacts, Send SOS to emergency contacts, and export a PDF report.\n"
    )

    if language == 'te':
        lang_rule = (
            "\nLANGUAGE RULE:\n"
            "Always reply naturally in Telugu using native Telugu script (తెలుగు), NOT Romanized English transliteration. "
            "Understand mixed Telugu-English (Tanglish) questions cleanly and still answer in clear Telugu script."
        )
    elif language == 'hi':
        lang_rule = (
            "\nLANGUAGE RULE:\n"
            "Always reply naturally in Hindi using native Devanagari script (हिन्दी), NOT Romanized Hinglish. "
            "Understand mixed Hindi-English questions cleanly."
        )
    elif language == 'ta':
        lang_rule = (
            "\nLANGUAGE RULE:\n"
            "Always reply naturally in Tamil using native Tamil script (தமிழ்), NOT Romanized Tanglish. "
            "Understand mixed Tamil-English questions cleanly."
        )
    elif language == 'en':
        lang_rule = "\nLANGUAGE RULE:\nAlways reply in clear, compassionate English."
    else:
        lang_rule = (
            "\nLANGUAGE RULE:\n"
            "Detect the patient's language automatically and reply in the same language and native script "
            "(English, Telugu తెలుగు, Hindi हिन्दी, or Tamil தமிழ்). "
            "If the patient writes mixed Telugu-English (Tanglish) or uses Telugu words in Latin letters, respond helpfully in clear Telugu (or the language most clearly requested) while keeping terms understandable."
        )

    voice_rule = ""
    if via_voice:
        voice_rule = (
            "\nVOICE FORMAT RULE:\n"
            "The user is interacting via voice. Keep your response concise (2 to 4 clear, natural sentences), "
            "avoid markdown tables/asterisks/code formatting, and make it easy to listen to aloud while keeping safety guidance intact."
        )

    return base + lang_rule + voice_rule


def _get_candidate_models():
    configured = (os.getenv('GEMINI_MODEL') or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    models = []
    for m in (configured, *FALLBACK_GEMINI_MODELS):
        clean_m = m.replace('models/', '').strip()
        if clean_m and clean_m not in models:
            models.append(clean_m)
    return models


def _call_gemini_with_fallback(client, contents, config):
    """Call Gemini models.generate_content with safe fallback on 404/unavailable model."""
    candidates = _get_candidate_models()
    last_exc = None
    for idx, model_name in enumerate(candidates):
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config,
            )
            return resp, model_name
        except Exception as exc:
            err_lower = str(exc).lower()
            status = getattr(exc, 'code', None) or getattr(exc, 'status_code', None)
            is_not_found = status == 404 or 'not_found' in err_lower or 'not found' in err_lower or 'no longer available' in err_lower
            if is_not_found and idx < len(candidates) - 1:
                last_exc = exc
                continue
            raise
    if last_exc:
        raise last_exc
    raise RuntimeError('No Gemini models available')


def _map_gemini_error(exc, action_label):
    """Convert Gemini SDK errors into clean JSON errors without exposing keys or patient text."""
    cls_name = exc.__class__.__name__
    code = getattr(exc, 'code', None) or getattr(exc, 'status_code', None)
    err_lower = str(exc).lower()
    print(f"[ERROR] Gemini {action_label} error: {cls_name} (status={code})")

    if code in (401, 403) or 'api_key_invalid' in err_lower or 'api key not valid' in err_lower:
        return jsonify({
            'success': False,
            'error': 'Gemini API key authentication failed. Check GEMINI_API_KEY in .env.',
            'code': 'AUTH_FAILED',
        }), 502
    if code == 429 or 'resource_exhausted' in err_lower or 'quota' in err_lower:
        return jsonify({
            'success': False,
            'error': 'Gemini API rate limit or quota reached. Please try again shortly.',
            'code': 'QUOTA_EXCEEDED',
        }), 429
    if 'timeout' in err_lower or 'timed out' in err_lower:
        return jsonify({
            'success': False,
            'error': 'Gemini request timed out. Please retry.',
            'code': 'TIMEOUT',
        }), 504
    return jsonify({
        'success': False,
        'error': f'Unable to complete {action_label} right now. Please try again.',
        'code': 'GEMINI_ERROR',
    }), 502


def _extract_audio_mime(filename, mimetype):
    clean_mime = (mimetype or '').split(';', 1)[0].strip().lower()
    if clean_mime in ALLOWED_AUDIO_MIMES:
        return clean_mime
    ext = os.path.splitext((filename or '').strip().lower())[1]
    return EXT_TO_AUDIO_MIME.get(ext)


# ============ API ROUTES ============


@gemini_ai_bp.route('/api/ai/chat/config', methods=['GET'])
@login_required
def get_ai_chat_config():
    """Return assistant configuration and current user's isolated session history."""
    client, api_key = _get_gemini_client()
    user_id = session['user_id']
    with _conv_lock:
        history = list(_user_conversations.get(user_id, []))

    return jsonify({
        'success': True,
        'configured': bool(api_key and client is not None),
        'model': _get_candidate_models()[0],
        'default_language': 'auto',
        'languages': list(SUPPORTED_LANGUAGES),
        'welcome_message': WELCOME_MESSAGE,
        'suggested_questions': list(SUGGESTED_QUESTIONS),
        'history': history,
    })


@gemini_ai_bp.route('/api/ai/chat', methods=['POST'])
@login_required
def ai_chat_gemini():
    """Multilingual healthcare assistant chat powered by Google Gemini."""
    user_id = session['user_id']
    if not _check_rate_limit(user_id):
        return jsonify({
            'success': False,
            'error': 'Too many messages sent quickly. Please wait a minute and try again.',
        }), 429

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': 'Invalid JSON request body.'}), 400

    message = (data.get('message') or '').strip()
    if not message:
        return jsonify({'success': False, 'error': 'Message cannot be empty.'}), 400
    if len(message) > MAX_MESSAGE_CHARS:
        return jsonify({
            'success': False,
            'error': f'Message must be {MAX_MESSAGE_CHARS} characters or fewer.',
        }), 400

    language = _normalize_language(data.get('language') or data.get('target_lang') or 'auto')
    via_voice = bool(data.get('via_voice'))

    client, api_key = _get_gemini_client()
    if not api_key or client is None:
        return jsonify({
            'success': False,
            'error': 'Gemini API key is not configured. Set GEMINI_API_KEY in .env and restart the server.',
            'code': 'MISSING_API_KEY',
        }), 503

    with _conv_lock:
        prior_turns = list(_user_conversations.get(user_id, []))

    contents = [
        types.Content(
            role='model' if turn['role'] == 'model' else 'user',
            parts=[types.Part.from_text(text=turn['text'])],
        )
        for turn in prior_turns
    ]
    contents.append(
        types.Content(
            role='user',
            parts=[types.Part.from_text(text=message)],
        )
    )

    config = types.GenerateContentConfig(
        system_instruction=_build_system_instruction(language, via_voice=via_voice),
        temperature=0.5,
        max_output_tokens=600,
    )

    try:
        resp, used_model = _call_gemini_with_fallback(client, contents, config)
        reply = (getattr(resp, 'text', None) or '').strip()
        if not reply:
            return jsonify({
                'success': False,
                'error': 'Assistant returned an empty response. Please try rephrasing your question.',
            }), 502

        with _conv_lock:
            hist = _user_conversations[user_id]
            hist.append({'role': 'user', 'text': message})
            hist.append({'role': 'model', 'text': reply})
            if len(hist) > MAX_HISTORY_MESSAGES:
                _user_conversations[user_id] = hist[-MAX_HISTORY_MESSAGES:]
            hist_len = len(_user_conversations[user_id])

        resolved_lang = _detect_script_language(reply) if language == 'auto' else language
        return jsonify({
            'success': True,
            'reply': reply,
            'language': resolved_lang,
            'model': used_model,
            'history_length': hist_len,
        })
    except Exception as exc:
        return _map_gemini_error(exc, 'chat')


@gemini_ai_bp.route('/api/ai/chat/clear', methods=['POST'])
@login_required
def clear_ai_chat():
    """Clear only the logged-in user's conversation history."""
    user_id = session['user_id']
    with _conv_lock:
        _user_conversations[user_id] = []
    return jsonify({'success': True, 'message': 'Conversation history cleared.'})


@gemini_ai_bp.route('/api/ai/voice/transcribe', methods=['POST'])
@login_required
def transcribe_voice_gemini():
    """Transcribe in-memory microphone audio using Gemini multimodal input."""
    user_id = session['user_id']
    if not _check_rate_limit(user_id):
        return jsonify({
            'success': False,
            'error': 'Too many voice requests. Please wait a minute and try again.',
        }), 429

    if request.content_length and request.content_length > MAX_AUDIO_BYTES + 65536:
        return jsonify({'success': False, 'error': 'Audio exceeds the 10 MB maximum limit.'}), 413

    client, api_key = _get_gemini_client()
    if not api_key or client is None:
        return jsonify({
            'success': False,
            'error': 'Gemini API key is not configured on the server.',
            'code': 'MISSING_API_KEY',
        }), 503

    upload = request.files.get('audio') or request.files.get('file')
    if upload is None:
        return jsonify({'success': False, 'error': 'No audio recording provided.'}), 400

    mime_type = _extract_audio_mime(upload.filename, upload.mimetype or upload.content_type)
    if not mime_type:
        return jsonify({
            'success': False,
            'error': 'Unsupported audio format. Supported: webm, ogg, mp4, m4a, wav.',
        }), 400

    raw_bytes = upload.stream.read(MAX_AUDIO_BYTES + 1)
    if not raw_bytes:
        return jsonify({'success': False, 'error': 'Audio recording is empty.'}), 400
    if len(raw_bytes) > MAX_AUDIO_BYTES:
        return jsonify({'success': False, 'error': 'Audio exceeds the 10 MB maximum limit.'}), 413

    lang_hint = _normalize_language(request.form.get('language') or 'auto')
    lang_names = {'en': 'English', 'te': 'Telugu (తెలుగు script)', 'hi': 'Hindi (हिन्दी Devanagari script)', 'ta': 'Tamil (தமிழ் script)'}
    hint_line = (
        f"Expected language hint: {lang_names[lang_hint]}."
        if lang_hint in lang_names
        else "Detect whether the speaker is speaking English, Telugu, Hindi, Tamil, or mixed Telugu-English."
    )

    prompt = (
        "Transcribe ONLY the exact spoken words from this audio clip accurately. "
        f"{hint_line} "
        "Use native script for Telugu, Hindi, or Tamil if spoken in that language. "
        "If the audio contains only silence or noise with no speech, reply with the single word: NONE. "
        "Output ONLY the transcript text without quotes, labels, or explanations."
    )

    try:
        resp, _ = _call_gemini_with_fallback(
            client,
            [
                types.Part.from_bytes(data=raw_bytes, mime_type=mime_type),
                prompt,
            ],
            types.GenerateContentConfig(temperature=0.0, max_output_tokens=300),
        )
        transcript = (getattr(resp, 'text', None) or '').strip()
        if transcript.upper() in ('NONE', 'NONE.'):
            transcript = ''

        detected = _detect_script_language(transcript) if transcript else (lang_hint if lang_hint != 'auto' else 'en')
        return jsonify({
            'success': True,
            'text': transcript,
            'language': detected,
        })
    except Exception as exc:
        return _map_gemini_error(exc, 'voice transcription')
