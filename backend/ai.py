"""AI mode: richer notes, quizzes and chat answers from Claude or Gemini.

Gemini is used when GEMINI_API_KEY (or GOOGLE_API_KEY) is set, unless AI_PROVIDER says otherwise.
Claude credentials are read the standard way (ANTHROPIC_API_KEY, or a profile from `ant auth login`).
If neither is found, the app quietly stays in Classic mode.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import gemini, nlp
from .config import AI_DISABLED, AI_EFFORT, AI_MODEL, AI_PROVIDER, GEMINI_MODEL
from .youtube import UserFacingError

MAX_CHARS = 2_500_000  # ~600K tokens; beyond this we ask the user to use Classic mode

_ITEM = {
    "type": "object",
    "properties": {"text": {"type": "string"}, "start": {"type": "number"}},
    "required": ["text", "start"],
    "additionalProperties": False,
}

NOTES_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "notes": {"type": "array", "items": _ITEM},
        "key_points": {"type": "array", "items": _ITEM},
        "keywords": {"type": "array", "items": {"type": "string"}},
        "questions": {"type": "array", "items": {"type": "string"}},
        "flashcards": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"front": {"type": "string"}, "back": {"type": "string"}, "start": {"type": "number"}},
                "required": ["front", "back", "start"],
                "additionalProperties": False,
            },
        },
        "quiz": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "options": {"type": "array", "items": {"type": "string"}},
                    "answer": {"type": "integer"},
                    "explanation": {"type": "string"},
                    "start": {"type": "number"},
                },
                "required": ["question", "options", "answer", "explanation", "start"],
                "additionalProperties": False,
            },
        },
        "chapters": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"title": {"type": "string"}, "start": {"type": "number"}, "summary": {"type": "string"}},
                "required": ["title", "start", "summary"],
                "additionalProperties": False,
            },
        },
        "mindmap": {
            "type": "object",
            "properties": {
                "center": {"type": "string"},
                "branches": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"label": {"type": "string"}, "children": {"type": "array", "items": {"type": "string"}}},
                        "required": ["label", "children"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["center", "branches"],
            "additionalProperties": False,
        },
    },
    "required": ["summary", "notes", "key_points", "keywords", "questions", "flashcards", "quiz", "chapters", "mindmap"],
    "additionalProperties": False,
}

COUNTS = {
    "short": "about 6 notes, 4 key points, 5 questions, 6 flashcards, 4 quiz questions, a 2-3 sentence summary",
    "medium": "about 10 notes, 6 key points, 7 questions, 10 flashcards, 6 quiz questions, a 4-5 sentence summary",
    "detailed": "about 18 notes, 9 key points, 9 questions, 15 flashcards, 10 quiz questions, a 6-8 sentence summary",
}


def provider() -> str:
    if AI_PROVIDER in ("gemini", "claude"):
        return AI_PROVIDER
    return "gemini" if gemini.api_key() else "claude"


def provider_name() -> str:
    return "Gemini" if provider() == "gemini" else "Claude"


def status() -> dict:
    if AI_DISABLED:
        return {"available": False, "reason": "AI mode is turned off on this server.", "model": AI_MODEL, "provider": provider()}
    if provider() == "gemini":
        base = {"model": GEMINI_MODEL, "provider": "gemini"}
        if not gemini.installed():
            return {**base, "available": False, "reason": "The 'google-genai' package isn't installed. Run: pip install google-genai"}
        if not gemini.api_key():
            return {**base, "available": False, "reason": "No Gemini API key found. Add GEMINI_API_KEY to the .env file, then restart."}
        return {**base, "available": True, "reason": ""}
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return {"available": False, "reason": "The 'anthropic' package isn't installed.", "model": AI_MODEL, "provider": "claude"}
    has_env = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
    has_profile = (Path.home() / ".config" / "anthropic").exists()
    if has_env or has_profile:
        return {"available": True, "reason": "", "model": AI_MODEL, "provider": "claude"}
    return {
        "available": False,
        "reason": "No AI key found. Add GEMINI_API_KEY (or ANTHROPIC_API_KEY) to the .env file, then restart.",
        "model": AI_MODEL,
        "provider": "claude",
    }


def _client():
    import anthropic

    return anthropic.Anthropic()


def _plain_schema(schema):
    """Same schema without `additionalProperties`, which Gemini's schema support may not accept."""
    if isinstance(schema, dict):
        return {k: _plain_schema(v) for k, v in schema.items() if k != "additionalProperties"}
    if isinstance(schema, list):
        return [_plain_schema(v) for v in schema]
    return schema


def _call(system: str, content: list[dict], *, max_tokens: int, effort: str, schema: dict | None = None) -> str:
    if provider() == "gemini":
        prompt = "\n\n".join(block["text"] for block in content)
        return gemini.generate(system, prompt, max_tokens=max_tokens, schema=_plain_schema(schema) if schema else None)

    import anthropic

    output_config: dict = {"effort": effort}
    if schema:
        output_config["format"] = {"type": "json_schema", "schema": schema}
    try:
        resp = _client().beta.messages.create(
            model=AI_MODEL,
            max_tokens=max_tokens,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config=output_config,
            system=system,
            messages=[{"role": "user", "content": content}],
        )
    except anthropic.AuthenticationError as exc:
        raise UserFacingError("Claude rejected the credentials. Check ANTHROPIC_API_KEY or run `ant auth login`.", 401) from exc
    except anthropic.PermissionDeniedError as exc:
        raise UserFacingError("Your Claude account doesn't have access to this model.", 403) from exc
    except anthropic.RateLimitError as exc:
        raise UserFacingError("Claude is rate-limiting requests right now. Try again in a minute, or use Classic mode.", 429) from exc
    except anthropic.BadRequestError as exc:
        raise UserFacingError(f"Claude couldn't process this request: {exc.message}", 400) from exc
    except anthropic.APIStatusError as exc:
        raise UserFacingError(f"Claude had a server error ({exc.status_code}). Try again, or use Classic mode.", 502) from exc
    except anthropic.APIConnectionError as exc:
        raise UserFacingError("Couldn't reach Claude. Check your internet connection.", 502) from exc

    if resp.stop_reason == "refusal":
        raise UserFacingError("Claude declined to process this content. Try Classic mode instead.", 422)
    text = "".join(b.text for b in resp.content if b.type == "text")
    if resp.stop_reason == "max_tokens" and schema:
        raise UserFacingError("The AI notes were cut off because the video is very long. Try the 'Short' length or Classic mode.", 422)
    return text


def _fmt_time(sec: float) -> str:
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_source(segments: list[dict] | None, text: str | None) -> str:
    """Transcript with [m:ss] markers every ~20 seconds, or the plain text."""
    if not segments:
        return text or ""
    lines, buf, buf_start = [], [], None
    for seg in segments:
        if buf_start is None:
            buf_start = seg["start"]
        buf.append(seg["text"].replace("\n", " "))
        if seg["start"] - buf_start >= 20:
            lines.append(f"[{_fmt_time(buf_start)}] {' '.join(buf)}")
            buf, buf_start = [], None
    if buf:
        lines.append(f"[{_fmt_time(buf_start)}] {' '.join(buf)}")
    return "\n".join(lines)


def generate_notes(*, title: str, kind: str, source_text: str, timed: bool, length: str, out_language: str) -> dict:
    if len(source_text) > MAX_CHARS:
        raise UserFacingError("This is too long for AI mode. Use Classic mode for very long content.", 413)
    noun = "video transcript" if kind == "video" else "document"
    time_rule = (
        "Every item's `start` must be the time in SECONDS (e.g. [4:05] -> 245) of the transcript line it comes from. "
        "Chapters must be in order and cover the whole video."
        if timed else "There are no timestamps: set every `start` to -1."
    )
    system = (
        "You are an expert study-notes writer. You turn source material into clear, accurate, well-organised study notes. "
        "Only use information from the source; never invent facts. Write in plain, friendly language. "
        "Fix obvious speech-to-text errors silently."
    )
    instructions = f"""Create study material for the {noun} titled "{title or 'Untitled'}".

Produce {COUNTS.get(length, COUNTS['medium'])}, plus 6-10 keywords and 4-8 chapters (fewer for short sources).
- summary: what the source is about and its main conclusions.
- notes: the important facts and ideas, in the order they appear, each one self-contained.
- key_points: the most important takeaways, most important first.
- questions: thought-provoking questions that test real understanding of THIS content (no generic questions).
- flashcards: front is a specific question, back is a short answer (under 25 words).
- quiz: multiple choice, exactly 4 options each, `answer` is the 0-based index of the correct option, plausible wrong options, one-sentence explanation.
- chapters: short descriptive titles (2-6 words) with a 1-2 sentence summary each.
- mindmap: center is the main topic (max 5 words); 4-6 branches, each with 2-4 short children (max 4 words each).
{time_rule}
Write everything in {out_language or 'the same language as the source'}."""
    content = [
        {"type": "text", "text": f"<source>\n{source_text}\n</source>", "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": instructions},
    ]
    raw = _call(system, content, max_tokens=16000, effort=AI_EFFORT, schema=NOTES_SCHEMA)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise UserFacingError(f"{provider_name()} returned notes in an unexpected format. Try again or use Classic mode.", 502) from exc

    def fix_start(items):
        for it in items:
            st = it.get("start")
            it["start"] = None if (st is None or st < 0 or not timed) else float(st)
        return items

    for key in ("notes", "key_points", "flashcards", "quiz", "chapters"):
        fix_start(data.get(key, []))
    data["quiz"] = [q for q in data.get("quiz", []) if len(q.get("options", [])) >= 2 and 0 <= q.get("answer", -1) < len(q["options"])]
    data["mode"] = "ai"
    plain = re.sub(r"\[\d+:\d{2}(?::\d{2})?\]", " ", source_text)
    data["stats"] = nlp.study_stats(plain, len(re.findall(r"[.!?](\s|$)", plain)) or 1,
                                    len(data.get("keywords", [])), len(data.get("flashcards", [])),
                                    len(data.get("quiz", [])), nlp.detect_language(plain))
    return data


def chat(*, title: str, kind: str, source_text: str, timed: bool, history: list[dict], question: str) -> str:
    if len(source_text) > MAX_CHARS:
        raise UserFacingError("This is too long for AI chat.", 413)
    noun = "video" if kind == "video" else "document"
    cite = (
        "When you use something from the transcript, cite its time like [4:05] (use the marker of the line it comes from)."
        if timed else ""
    )
    system = [
        {
            "type": "text",
            "text": (
                f"You are a helpful study tutor answering questions about a {noun} titled \"{title or 'Untitled'}\". "
                f"Base answers on the source below. If the source doesn't cover something, say so, then give a brief general answer marked as outside the {noun}. "
                f"Be concise (under 180 words unless asked for more). Use simple markdown (bold, bullet lists). {cite}\n\n"
                f"<source>\n{source_text}\n</source>"
            ),
            "cache_control": {"type": "ephemeral"},
        }
    ]
    messages = []
    for turn in history[-10:]:
        role = "assistant" if turn.get("role") == "assistant" else "user"
        text = str(turn.get("content", ""))[:4000]
        if text:
            messages.append({"role": role, "content": text})
    messages.append({"role": "user", "content": question[:4000]})
    # The API needs the first message to be from the user.
    while messages and messages[0]["role"] != "user":
        messages.pop(0)

    if provider() == "gemini":
        return gemini.chat(system[0]["text"], messages[:-1], messages[-1]["content"])

    import anthropic

    try:
        resp = _client().beta.messages.create(
            model=AI_MODEL,
            max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low"},
            system=system,
            messages=messages,
        )
    except anthropic.APIError as exc:
        raise UserFacingError(f"Claude couldn't answer right now ({type(exc).__name__}).", 502) from exc
    if resp.stop_reason == "refusal":
        return "I can't help with that one. Try asking something else about the material."
    return "".join(b.text for b in resp.content if b.type == "text").strip()


def combine_summaries(title: str, parts: list[tuple[str, str]], out_language: str) -> str:
    joined = "\n\n".join(f"## {t}\n{s}" for t, s in parts)
    system = "You write concise study-guide overviews."
    content = [{"type": "text", "text": (
        f"These are summaries of the videos in the playlist \"{title}\".\n\n{joined}\n\n"
        f"Write a 5-8 sentence overview of what the whole playlist teaches and how the videos build on each other. "
        f"Plain text, no headings. Write in {out_language or 'the same language as the summaries'}."
    )}]
    return _call(system, content, max_tokens=2000, effort="low").strip()
