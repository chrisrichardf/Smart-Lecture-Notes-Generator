"""Processing pipeline: source -> transcript/text -> notes (Classic or AI), with progress events."""
from __future__ import annotations

import hashlib
import secrets
import logging
import time
from typing import Iterator

from . import ai, extract, gemini, languages, nlp, store, youtube
from .config import PLAYLIST_MAX_VIDEOS
from .youtube import UserFacingError

log = logging.getLogger("scriptorium")



def stage(message: str) -> dict:
    return {"type": "stage", "message": message}


def _output_plan(translate: str, mode: str, *, video: bool) -> tuple[str, str, str]:
    """For the "Write notes in" choice, returns (YouTube translation code, AI output instruction, engine mode).

    With AI available, the AI writes the notes straight in the chosen language or style (best quality, and it
    works even when YouTube is blocked). Without AI, videos fall back to YouTube's own transcript translation.
    """
    if not translate:
        return "", "", mode
    if not languages.is_valid(translate):
        raise UserFacingError("Unknown language or style.", 422)
    if ai.status()["available"]:
        return "", languages.instruction(translate), "ai"
    if translate in languages.STYLES:
        raise UserFacingError(f"{languages.label(translate)} mode needs AI to rewrite the notes. Add GEMINI_API_KEY "
                              "to the .env file (see the README) and restart the app.", 422)
    if video:
        return translate, "", mode
    raise UserFacingError("Translating pasted text needs AI. Add GEMINI_API_KEY to the .env file (see the README) "
                          "and restart the app.", 422)


def _want_ai(mode: str) -> tuple[bool, str]:
    if mode != "ai":
        return False, ""
    st = ai.status()
    if not st["available"]:
        return False, f"AI mode isn't available ({st['reason']}) — used Classic mode instead."
    return True, ""


def _analyze(*, title: str, kind: str, segments: list[dict] | None, text: str | None, code: str,
             length: str, mode: str, out_language: str, duration: float | None) -> dict:
    use_ai, notice = _want_ai(mode)
    if use_ai:
        try:
            result = ai.generate_notes(
                title=title, kind=kind, source_text=ai.format_source(segments, text),
                timed=bool(segments), length=length, out_language=out_language,
            )
            return result
        except UserFacingError as exc:
            notice = f"AI mode failed ({exc}) — used Classic mode instead."
    units = nlp.units_from_segments(segments, code) if segments else nlp.units_from_text(text or "", code)
    if len(units) < 3:
        raise UserFacingError("There isn't enough readable text here to make notes from.", 422)
    try:
        result = nlp.analyze(units, title=title, kind=kind, length=length, code=code, duration=duration)
    except ValueError as exc:
        raise UserFacingError(str(exc), 422) from exc
    if notice:
        result["notice"] = notice
    return result


# ─────────────────────────────────────────────
# Single YouTube video
# ─────────────────────────────────────────────
CAPTIONS_MAX_AGE = 6 * 3600


def save_captions(data: dict) -> str:
    """Keep captions sent by the browser extension under a random one-time token."""
    segs = [{"text": s["text"].strip(), "start": round(float(s["start"]), 2), "duration": round(float(s["duration"]), 2)}
            for s in data["segments"] if s["text"].strip()]
    if len(" ".join(s["text"] for s in segs).split()) < 30:
        raise UserFacingError("Those captions are too short to make notes from.", 422)
    token = secrets.token_urlsafe(16)
    store.put("captions", token, {**data, "segments": segs})
    return token


def video_events(url: str, *, language: str, translate: str, length: str, mode: str,
                 include_transcript: bool = True, captions: str = "") -> Iterator[dict]:
    vid = youtube.get_video_id(url)
    yield stage("Looking up the video…")
    cap = None
    if captions:
        cap = store.get("captions", captions, max_age=CAPTIONS_MAX_AGE)
        if not cap:
            raise UserFacingError("Those captions have expired. Click the EduMind extension button on the video again.", 410)
        if cap.get("video_id") != vid:
            raise UserFacingError("Those captions belong to a different video. Click the EduMind extension button on this video.", 422)
    if cap and cap.get("title"):
        # The page already told us the title and channel: no need to ask YouTube (it may be unreachable).
        meta = {"id": vid, "title": cap["title"], "author": cap.get("author", ""),
                "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", "url": f"https://www.youtube.com/watch?v={vid}"}
    else:
        meta = youtube.get_meta(vid)
    yt_translate, out_language, mode = _output_plan(translate, mode, video=True)
    if cap:
        language, yt_translate = "", ""  # the captions are already in the language the user chose on YouTube

    result_key = (f"v2:{vid}:cap:{captions}:{length}:{mode}" if cap else
                  f"v2:{vid}:{language or 'auto'}:{translate or '-'}:{length}:{mode}")
    cached = store.get("result", result_key)
    if cached:
        if not include_transcript:
            cached.pop("transcript", None)
        yield stage("Found it in the cache…")
        yield {"type": "result", "data": cached}
        return

    if cap:
        yield stage("Reading the captions from your YouTube tab…")
        tr = {"segments": cap["segments"], "language": cap.get("language", ""),
              "language_code": (cap.get("language_code", "") or "en").split("-")[0], "generated": bool(cap.get("generated"))}
    else:
        yield stage("Fetching the transcript… (if YouTube is blocked, Gemini watches the video, which can take a minute)"
                    if gemini.api_key() else "Fetching the transcript…")
        tr = youtube.fetch_transcript(vid, language, yt_translate)
        if tr.get("title") and not meta.get("title"):
            meta = {**meta, "title": tr["title"]}
    segments = tr["segments"]
    if not segments:
        raise UserFacingError("The transcript is empty.", 422)
    duration = segments[-1]["start"] + segments[-1].get("duration", 0)
    code = yt_translate or tr["language_code"] or "en"

    yield stage(f"Asking {ai.provider_name()} to write your notes…" if mode == "ai" else "Weighing every passage…")
    analysis = _analyze(title=meta["title"], kind="video", segments=segments, text=None, code=code,
                        length=length, mode=mode, out_language=out_language, duration=duration)

    yield stage("Inscribing the manuscript…")
    doc_id = f"yt:{vid}:cap:{captions[:10]}" if cap else f"yt:{vid}:{language or 'auto'}:{translate or '-'}"
    store.put("doc", doc_id, {"title": meta["title"], "kind": "video", "segments": segments, "code": code})

    result = {
        "id": f"{doc_id}:{length}:{analysis['mode']}",
        "doc_id": doc_id,
        "kind": "video",
        "title": meta["title"] or f"YouTube video {vid}",
        "created": time.time(),
        "length": length,
        "duration": duration,
        "source": {
            "type": "youtube",
            "video_id": vid,
            "url": meta["url"],
            "author": meta["author"],
            "thumbnail": meta["thumbnail"],
            "language": tr["language"],
            "language_code": tr["language_code"],
            "generated": tr["generated"],
            "translated_to": translate or None,
            "translated_label": languages.label(translate) if translate else None,
        },
        **analysis,
        "transcript": [{"text": nlp.clean_fragment(s["text"]), "start": s["start"]} for s in segments],
    }
    if "notice" not in result:
        store.put("result", result_key, result)
    if not include_transcript:
        result = {k: v for k, v in result.items() if k != "transcript"}
    yield {"type": "result", "data": result}


def _run_video(url: str, **kw) -> dict:
    out = None
    for ev in video_events(url, include_transcript=False, **kw):
        if ev["type"] == "result":
            out = ev["data"]
    if out is None:
        raise UserFacingError("Couldn't process that video.", 500)
    return out


# ─────────────────────────────────────────────
# Playlist
# ─────────────────────────────────────────────
def playlist_events(url: str, *, language: str, translate: str, length: str, mode: str) -> Iterator[dict]:
    pid = youtube.get_playlist_id(url)
    if not pid:
        raise UserFacingError("That link has no playlist in it. Playlist links contain '&list=…'.")
    yield stage("Reading the playlist…")
    pl = youtube.list_playlist(pid, PLAYLIST_MAX_VIDEOS)
    videos, errors = [], []
    total = len(pl["videos"])
    for i, v in enumerate(pl["videos"], 1):
        yield stage(f"Video {i} of {total}: {v['title'][:60] or v['id']}…")
        try:
            videos.append(_run_video(f"https://www.youtube.com/watch?v={v['id']}", language=language,
                                     translate=translate, length=length, mode=mode))
        except UserFacingError as exc:
            errors.append({"title": v["title"] or v["id"], "video_id": v["id"], "error": str(exc)})
    if not videos:
        raise UserFacingError("None of the playlist's videos had a usable transcript.", 422)

    yield stage("Writing the study guide overview…")
    summary = ""
    use_ai, _ = _want_ai(videos[0].get("mode", mode))
    if use_ai:
        try:
            summary = ai.combine_summaries(pl["title"], [(v["title"], v["summary"]) for v in videos],
                                           languages.instruction(translate) if translate else "")
        except UserFacingError:
            summary = ""
    code = videos[0]["source"].get("language_code") or "en"
    all_units = [nlp.Unit(n["text"]) for v in videos for n in v["notes"]]
    if not summary:
        summary = nlp.lexrank_summary([nlp.Unit(v["summary"]) for v in videos], code, 6)
    keywords, _ = nlp.extract_keywords(all_units, code, 12) if all_units else ([], {})

    yield {"type": "result", "data": {
        "id": f"pl:{pid}:{length}:{mode}:{translate or '-'}",
        "kind": "playlist",
        "title": pl["title"],
        "created": time.time(),
        "length": length,
        "mode": videos[0].get("mode", "classic"),
        "source": {"type": "playlist", "playlist_id": pid, "url": f"https://www.youtube.com/playlist?list={pid}",
                   "thumbnail": videos[0]["source"]["thumbnail"], "author": videos[0]["source"].get("author", "")},
        "summary": summary,
        "keywords": [k.title() for k in keywords],
        "videos": videos,
        "errors": errors,
    }}


# ─────────────────────────────────────────────
# Pasted text / uploaded files
# ─────────────────────────────────────────────
def text_events(*, text: str | None, segments: list[dict] | None, title: str, length: str, mode: str,
                translate: str) -> Iterator[dict]:
    yield stage("Reading your text…")
    if text and not segments:
        timed = extract.parse_timestamped(text)
        if timed:  # a transcript copied from YouTube: keep its timestamps
            segments, text = timed, None
    body = text or " ".join(s["text"] for s in segments or [])
    if len(body.split()) < 30:
        raise UserFacingError("Please give at least a paragraph or two (30+ words).", 422)
    code = nlp.detect_language(body)
    title = (title or "").strip() or " ".join(body.split()[:8]) + "…"
    digest = hashlib.sha1(body.encode("utf-8")).hexdigest()[:16]
    doc_id = f"txt:{digest}"
    duration = (segments[-1]["start"] + segments[-1].get("duration", 0)) if segments else None

    _, out_language, mode = _output_plan(translate, mode, video=False)
    yield stage(f"Asking {ai.provider_name()} to write your notes…" if mode == "ai" else "Weighing every passage…")
    analysis = _analyze(title=title, kind="text", segments=segments, text=text, code=code, length=length,
                        mode=mode, out_language=out_language, duration=duration)
    store.put("doc", doc_id, {"title": title, "kind": "text", "segments": segments, "text": text, "code": code})
    result = {
        "id": f"{doc_id}:{length}:{analysis['mode']}:{translate or '-'}",
        "doc_id": doc_id,
        "kind": "text",
        "title": title,
        "created": time.time(),
        "length": length,
        "duration": duration,
        "source": {"type": "subtitles" if segments else "text", "language_code": code,
                   "translated_to": translate or None,
                   "translated_label": languages.label(translate) if translate else None},
        **analysis,
    }
    if segments:
        result["transcript"] = [{"text": nlp.clean_fragment(s["text"]), "start": s["start"]} for s in segments]
    yield {"type": "result", "data": result}


# ─────────────────────────────────────────────
# Chat
# ─────────────────────────────────────────────
def _fmt(sec: float | None) -> str:
    if sec is None:
        return ""
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def chat(doc_id: str, question: str, history: list[dict], mode: str) -> dict:
    doc = store.get("doc", doc_id)
    if not doc:
        raise UserFacingError("This document isn't on the server anymore. Generate the notes again to chat about it.", 404)
    question = (question or "").strip()
    if not question:
        raise UserFacingError("Type a question first.")
    segments, text = doc.get("segments"), doc.get("text")

    use_ai, notice = _want_ai(mode)
    if use_ai:
        try:
            answer = ai.chat(title=doc["title"], kind=doc["kind"], source_text=ai.format_source(segments, text),
                             timed=bool(segments), history=history, question=question)
            return {"answer": answer, "mode": "ai"}
        except UserFacingError as exc:
            notice = f"AI chat failed ({exc}), so here are the closest passages instead."

    code = doc.get("code", "en")
    units = nlp.units_from_segments(segments, code) if segments else nlp.units_from_text(text or "", code)
    hits = nlp.retrieve(units, question, code, k=3)
    if not hits:
        answer = "I couldn't find anything about that in the source. Try different words."
    else:
        lines = ["Here are the passages that best match your question:"]
        for u in hits:
            stamp = f"[{_fmt(u.start)}] " if u.start is not None else ""
            lines.append(f"- {stamp}{u.text}")
        if not use_ai and mode != "ai":
            lines.append("\n*Switch on AI mode for written answers.*")
        answer = "\n".join(lines)
    return {"answer": answer, "mode": "classic", "notice": notice}
