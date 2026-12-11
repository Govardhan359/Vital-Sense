# ============================================
# VITAL SENSE - MULTILINGUAL VOICE BLUEPRINT
# File: voice.py
# ============================================

from collections import defaultdict
import io
import os
import re
import sys
import threading
import time

from flask import Blueprint, Response, jsonify, request, session

# Resolve main app module cleanly whether started via run.py or app.py
_main = sys.modules.get('__main__')
if _main is not None and hasattr(_main, 'login_required'):
    _app_module = _main
else:
    import app as _app_module

login_required = _app_module.login_required

voice_bp = Blueprint('voice', __name__)

MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB (~60s voice recording)
MAX_TTS_CHARS = 1000
VOICE_RATE_LIMIT_MAX = 20
VOICE_RATE_LIMIT_WINDOW_SECONDS = 60

ALLOWED_AUDIO_EXTS = {'.webm', '.ogg', '.mp4', '.wav', '.m4a'}
MIME_TO_EXT = {
    'audio/webm': '.webm',
    'video/webm': '.webm',
    'audio/ogg': '.ogg',
    'application/ogg': '.ogg',
    'audio/mp4': '.mp4',
    'audio/x-m4a': '.m4a',
    'audio/m4a': '.m4a',
    'audio/aac': '.m4a',
    'audio/wav': '.wav',
    'audio/x-wav': '.wav',
    'audio/wave': '.wav',
}

TTS_VOICE_BY_LANG = {
    'en': 'alloy',
    'hi': 'nova',
    'te': 'shimmer',
}

_rate_lock = threading.Lock()
_user_voice_requests = defaultdict(list)


def _check_voice_rate_limit(user_id):
    """Allow up to VOICE_RATE_LIMIT_MAX requests per user per 60 seconds."""
    now = time.monotonic()
    with _rate_lock:
        timestamps = [
            ts for ts in _user_voice_requests[user_id]
            if now - ts < VOICE_RATE_LIMIT_WINDOW_SECONDS
        ]
        if len(timestamps) >= VOICE_RATE_LIMIT_MAX:
            _user_voice_requests[user_id] = timestamps
            return False
        timestamps.append(now)
        _user_voice_requests[user_id] = timestamps
        return True


def _get_openai_client():
    """Return server-side OpenAI client, hot-reloading .env when not in test mode."""
    flask_app = getattr(_app_module, 'app', None)
    is_testing = bool(flask_app and flask_app.config.get('TESTING'))
    if not is_testing:
        try:
            from dotenv import load_dotenv
            env_file = os.path.join(os.path.abspath(os.path.dirname(__file__)), '.env')
            if os.path.isfile(env_file):
                load_dotenv(env_file, override=True)
        except Exception:
            pass
    api_key = (os.getenv('OPENAI_API_KEY') or '').strip()
    if api_key:
        from openai import OpenAI
        return OpenAI(api_key=api_key), api_key
    return None, ''


def _normalize_lang_code(raw_lang):
    """Map full names or BCP-47 tags to 'en', 'te', 'hi', or '' for auto."""
    val = (raw_lang or '').strip().lower()
    if not val or val == 'auto':
        return ''
    if val in ('en', 'english') or val.startswith('en-') or val.startswith('en_'):
        return 'en'
    if val in ('te', 'telugu') or val.startswith('te-') or val.startswith('te_'):
        return 'te'
    if val in ('hi', 'hindi') or val.startswith('hi-') or val.startswith('hi_'):
        return 'hi'
    return ''


def _detect_script_language(text):
    """Detect Telugu or Hindi script from Unicode ranges; default to English."""
    s = text or ''
    if re.search(r'[\u0C00-\u0C7F]', s):
        return 'te'
    if re.search(r'[\u0900-\u097F]', s):
        return 'hi'
    return 'en'


def _extract_audio_extension(filename, mimetype):
    """Validate audio content type or filename extension; return safe extension + mime."""
    clean_mime = (mimetype or '').split(';', 1)[0].strip().lower()
    if clean_mime in MIME_TO_EXT:
        return MIME_TO_EXT[clean_mime], clean_mime

    ext = os.path.splitext((filename or '').strip().lower())[1]
    if ext in ALLOWED_AUDIO_EXTS:
        fallback_mime = {
            '.webm': 'audio/webm',
            '.ogg': 'audio/ogg',
            '.mp4': 'audio/mp4',
            '.wav': 'audio/wav',
            '.m4a': 'audio/mp4',
        }[ext]
        return ext, fallback_mime

    return None, clean_mime


def _map_openai_error(exc, action_label):
    """Convert OpenAI SDK exceptions into safe JSON error messages without secrets/user text."""
    cls_name = exc.__class__.__name__
    status_code = getattr(exc, 'status_code', None)
    print(f"[ERROR] Voice {action_label} OpenAI error: {cls_name} (status={status_code})")

    lower_cls = cls_name.lower()
    if 'authentication' in lower_cls or status_code == 401:
        return jsonify({
            'success': False,
            'message': 'Voice service authentication failed. Check OPENAI_API_KEY on the server.',
        }), 502
    if 'ratelimit' in lower_cls or status_code == 429:
        return jsonify({
            'success': False,
            'message': 'Voice service quota exceeded or busy. Please try again shortly.',
        }), 429
    if 'connection' in lower_cls or 'timeout' in lower_cls:
        return jsonify({
            'success': False,
            'message': 'Could not reach voice service. Check your internet connection and try again.',
        }), 503
    return jsonify({
        'success': False,
        'message': f'Voice {action_label} failed. Please try again.',
    }), 502


@voice_bp.route('/api/voice/transcribe', methods=['POST'])
@login_required
def transcribe_voice():
    """Transcribe in-memory voice recording using OpenAI whisper-1."""
    if not _check_voice_rate_limit(session['user_id']):
        return jsonify({
            'success': False,
            'message': 'Too many voice requests. Please wait a minute and try again.',
        }), 429

    if request.content_length and request.content_length > MAX_AUDIO_BYTES + 65536:
        return jsonify({
            'success': False,
            'message': 'Audio recording exceeds the 10 MB maximum limit.',
        }), 413

    openai_client, api_key = _get_openai_client()
    if not api_key or openai_client is None:
        return jsonify({
            'success': False,
            'message': 'OpenAI API key is not configured on the server.',
        }), 503

    upload = request.files.get('audio') or request.files.get('file')
    if upload is None:
        return jsonify({'success': False, 'message': 'No audio file uploaded.'}), 400

    ext, clean_mime = _extract_audio_extension(upload.filename, upload.mimetype or upload.content_type)
    if not ext:
        return jsonify({
            'success': False,
            'message': 'Unsupported audio format. Allowed formats: webm, ogg, mp4, wav, m4a.',
        }), 400

    # Read purely into memory and enforce 10 MB limit per route
    raw_bytes = upload.stream.read(MAX_AUDIO_BYTES + 1)
    if not raw_bytes:
        return jsonify({'success': False, 'message': 'Uploaded audio recording is empty.'}), 400
    if len(raw_bytes) > MAX_AUDIO_BYTES:
        return jsonify({
            'success': False,
            'message': 'Audio recording exceeds the 10 MB maximum limit.',
        }), 413

    lang_hint = _normalize_lang_code(request.form.get('language'))
    audio_buffer = io.BytesIO(raw_bytes)
    safe_name = f"voice_input{ext}"

    try:
        kwargs = {
            'model': 'whisper-1',
            'file': (safe_name, audio_buffer, clean_mime or 'audio/webm'),
            'response_format': 'verbose_json',
        }
        if lang_hint:
            kwargs['language'] = lang_hint

        result = openai_client.audio.transcriptions.create(**kwargs)
        transcript = (getattr(result, 'text', None) or (result.get('text') if isinstance(result, dict) else '') or '').strip()
        detected_raw = getattr(result, 'language', None) or (result.get('language') if isinstance(result, dict) else '') or ''
        detected_lang = _normalize_lang_code(detected_raw) or lang_hint or _detect_script_language(transcript)

        return jsonify({
            'text': transcript,
            'language': detected_lang,
        })
    except Exception as exc:
        return _map_openai_error(exc, 'transcription')
    finally:
        audio_buffer.close()


@voice_bp.route('/api/voice/speak', methods=['POST'])
@login_required
def speak_voice():
    """Synthesize spoken MP3 audio using OpenAI tts-1 when browser voice is unavailable."""
    if not _check_voice_rate_limit(session['user_id']):
        return jsonify({
            'success': False,
            'message': 'Too many voice requests. Please wait a minute and try again.',
        }), 429

    if request.content_length and request.content_length > 65536:
        return jsonify({'success': False, 'message': 'Request payload too large.'}), 413

    data = request.get_json(silent=True) or {}
    text = (data.get('text') or '').strip()
    if not text:
        return jsonify({'success': False, 'message': 'Text is required for speech output.'}), 400
    if len(text) > MAX_TTS_CHARS:
        return jsonify({
            'success': False,
            'message': f'Text must be {MAX_TTS_CHARS} characters or fewer.',
        }), 400

    openai_client, api_key = _get_openai_client()
    if not api_key or openai_client is None:
        return jsonify({
            'success': False,
            'message': 'OpenAI API key is not configured on the server.',
        }), 503

    lang_code = _normalize_lang_code(data.get('language')) or _detect_script_language(text)
    selected_voice = TTS_VOICE_BY_LANG.get(lang_code, 'alloy')

    try:
        speech_resp = openai_client.audio.speech.create(
            model='tts-1',
            voice=selected_voice,
            input=text,
            response_format='mp3',
        )
        if hasattr(speech_resp, 'read'):
            audio_bytes = speech_resp.read()
        elif hasattr(speech_resp, 'content'):
            audio_bytes = speech_resp.content
        else:
            audio_bytes = bytes(speech_resp)

        if not audio_bytes:
            return jsonify({'success': False, 'message': 'Voice synthesis returned empty audio.'}), 502

        return Response(
            audio_bytes,
            mimetype='audio/mpeg',
            headers={'Cache-Control': 'no-store'},
        )
    except Exception as exc:
        return _map_openai_error(exc, 'speech synthesis')
