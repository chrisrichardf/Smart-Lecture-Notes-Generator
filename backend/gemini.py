"""Gemini provider for AI mode (Google's official google-genai SDK).

Used when GEMINI_API_KEY (or GOOGLE_API_KEY) is set. Mirrors the two calls ai.py needs:
one-shot generation (optionally as JSON that follows a schema) and a tutor chat.
"""
from __future__ import annotations

import logging
import os

from .config import GEMINI_MODEL
from .youtube import UserFacingError

log = logging.getLogger("edumind")


def api_key() -> str:
    return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or ""


def installed() -> bool:
    try:
        import google.genai  # noqa: F401
    except ImportError:
        return False
    return True


_CLIENT = None
_CLIENT_KEY = ""


def _client():
    """One shared client. (A throwaway client gets closed before its request is sent.)"""
    global _CLIENT, _CLIENT_KEY
    from google import genai

    key = api_key()
    if _CLIENT is None or key != _CLIENT_KEY:
        _CLIENT, _CLIENT_KEY = genai.Client(api_key=key), key
    return _CLIENT


_MODEL = ""


_FLASH_MODELS: list[str] = []


def _flash_models() -> list[str]:
    """Plain 'flash' models this key can use, newest first (skips lite/image/preview variants)."""
    import re as _re

    if not _FLASH_MODELS:
        found = []
        for m in _client().models.list():
            name = (m.name or "").split("/")[-1]
            hit = _re.fullmatch(r"gemini-(\d+(?:\.\d+)?)-flash", name)
            if hit and "generateContent" in (m.supported_actions or []):
                found.append((tuple(int(x) for x in hit.group(1).split(".")), name))
        _FLASH_MODELS.extend(n for _, n in sorted(found, reverse=True))
    return _FLASH_MODELS


def _generate(**kw):
    """generate_content with the configured model. If Google has retired it (404) or it's
    overloaded (503), try up to two other current flash models."""
    global _MODEL
    from google.genai import errors

    first = _MODEL or GEMINI_MODEL
    try:
        return _client().models.generate_content(model=first, **kw)
    except errors.APIError as exc:
        if getattr(exc, "code", 0) not in (404, 503):
            raise
        last = exc
    try:
        others = [m for m in _flash_models() if m != first][:2]
    except Exception:  # noqa: BLE001
        others = []
    for model in others:
        try:
            resp = _client().models.generate_content(model=model, **kw)
        except errors.APIError as exc:
            if getattr(exc, "code", 0) not in (404, 503):
                raise
            last = exc
            continue
        if getattr(last, "code", 0) == 404:
            _MODEL = model  # the configured model is gone; stick with this one
        log.info("Gemini model %s unavailable, used %s", first, model)
        return resp
    raise last


def _errors(exc: Exception) -> UserFacingError:
    from google.genai import errors

    if isinstance(exc, errors.APIError):
        code = getattr(exc, "code", 0) or 0
        msg = getattr(exc, "message", "") or ""
        if code in (400,) and "API key" in msg:
            return UserFacingError("Gemini rejected the API key. Check GEMINI_API_KEY in your .env file.", 401)
        if code in (401, 403):
            return UserFacingError("Gemini rejected the API key, or it doesn't have access to this model. Check GEMINI_API_KEY.", 401)
        if code == 404:
            return UserFacingError(f"Gemini doesn't know the model '{GEMINI_MODEL}'. Set GEMINI_MODEL to a current model name.", 400)
        if code == 429:
            return UserFacingError("Gemini is rate-limiting requests (free-tier limits are low). Try again in a minute, or use Classic mode.", 429)
        if code >= 500:
            return UserFacingError(f"Gemini had a server error ({code}). Try again, or use Classic mode.", 502)
        return UserFacingError(f"Gemini couldn't process this request: {msg or code}", 400)
    return UserFacingError("Couldn't reach Gemini. Check your internet connection.", 502)


def _text(resp) -> tuple[str, str]:
    """Returns (text, finish_reason)."""
    cand = (resp.candidates or [None])[0]
    reason = str(getattr(cand, "finish_reason", "") or "").split(".")[-1]
    try:
        text = resp.text or ""
    except Exception:  # noqa: BLE001  (no text parts, e.g. blocked)
        text = ""
    return text, reason


def generate(system: str, prompt: str, *, max_tokens: int, schema: dict | None = None) -> str:
    from google.genai import types

    cfg = dict(system_instruction=system, max_output_tokens=max_tokens)
    if schema:
        cfg.update(response_mime_type="application/json", response_json_schema=schema)
    try:
        resp = _generate(contents=prompt,
                                                  config=types.GenerateContentConfig(**cfg))
    except Exception as exc:  # noqa: BLE001
        raise _errors(exc) from exc
    if getattr(resp, "prompt_feedback", None) and getattr(resp.prompt_feedback, "block_reason", None):
        raise UserFacingError("Gemini declined to process this content. Try Classic mode instead.", 422)
    text, reason = _text(resp)
    if reason in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION") and not text:
        raise UserFacingError("Gemini declined to process this content. Try Classic mode instead.", 422)
    if reason == "MAX_TOKENS" and schema:
        raise UserFacingError("The AI notes were cut off because the source is very long. Try the 'Short' length or Classic mode.", 422)
    return text


def chat(system: str, history: list[dict], question: str) -> str:
    from google.genai import types

    contents = []
    for turn in history:
        role = "model" if turn["role"] == "assistant" else "user"
        contents.append(types.Content(role=role, parts=[types.Part(text=turn["content"])]))
    contents.append(types.Content(role="user", parts=[types.Part(text=question)]))
    try:
        resp = _generate(
            contents=contents,
            config=types.GenerateContentConfig(system_instruction=system, max_output_tokens=4000))
    except Exception as exc:  # noqa: BLE001
        raise _errors(exc) from exc
    text, _ = _text(resp)
    return text.strip() or "I can't help with that one. Try asking something else about the material."


def transcribe_youtube(video_id: str, language: str = "") -> dict | None:
    """Has Gemini watch a public YouTube video (fetched on Google's side, so it works even when
    this computer can't reach youtube.com) and write a timestamped transcript.

    Returns the same shape as youtube.fetch_transcript, plus a title, or None if it didn't work.
    """
    if not (api_key() and installed()):
        return None
    from google.genai import types

    from .extract import parse_timestamped

    from .languages import LANGUAGES

    lang = (f" Write it in {LANGUAGES.get(language, 'the language with code ' + repr(language))}."
            if language else " Keep the language that is spoken.")
    prompt = (
        "Transcribe this video's speech, word for word, as plain text lines.\n"
        "Line 1: TITLE: <the video's title, or a short descriptive title>\n"
        "Line 2: LANG: <the two-letter language code of the transcript>\n"
        "Then one line about every 10-20 seconds, starting with the time it is spoken, like:\n"
        "[0:00] first words...\n[0:14] next words...\n[1:02:05] for videos over an hour.\n"
        "If there is little or no speech (music videos, edits, silent demos), also describe what happens on screen, "
        "in [time] lines in English, so the lines cover the whole video. Mark these lines with (on screen)." + lang
    )
    video = types.Part(file_data=types.FileData(file_uri=f"https://www.youtube.com/watch?v={video_id}"))
    try:
        resp = _generate(
            contents=types.Content(role="user", parts=[video, types.Part(text=prompt)]),
            config=types.GenerateContentConfig(max_output_tokens=65536,
                                               media_resolution=types.MediaResolution.MEDIA_RESOLUTION_LOW),
        )
    except Exception as exc:  # noqa: BLE001
        raise _errors(exc) from exc
    text, _ = _text(resp)
    title = (_line(text, "TITLE:") or "").strip()
    code = (_line(text, "LANG:") or language or "en").strip().lower()[:5]
    segments = parse_timestamped(text)
    if not segments:
        return None
    return {"segments": segments, "language": "Gemini transcript", "language_code": code.split("-")[0],
            "generated": True, "title": title, "source": "gemini"}


def _line(text: str, prefix: str) -> str | None:
    for line in text.splitlines()[:5]:
        if line.strip().upper().startswith(prefix):
            return line.strip()[len(prefix):]
    return None
