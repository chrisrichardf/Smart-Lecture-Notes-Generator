"""Turn uploaded files (PDF, TXT, Markdown, SRT/VTT subtitles) into text or timed segments."""
from __future__ import annotations

import io
import re

from .youtube import UserFacingError

_TIME = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")


def _secs(m: re.Match) -> float:
    h = int(m.group(1) or 0)
    return h * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4).ljust(3, "0")) / 1000


def parse_subtitles(raw: str) -> list[dict]:
    """Parse SRT or WebVTT into [{text, start, duration}]."""
    segments = []
    blocks = re.split(r"\n\s*\n", raw.replace("\r\n", "\n").replace("\r", "\n"))
    for block in blocks:
        lines = [l.strip() for l in block.strip().split("\n") if l.strip()]
        for i, line in enumerate(lines):
            if "-->" in line:
                times = list(_TIME.finditer(line))
                if len(times) < 2:
                    break
                start, end = _secs(times[0]), _secs(times[1])
                text = " ".join(lines[i + 1:])
                text = re.sub(r"<[^>]+>", "", text).strip()
                if text and (not segments or segments[-1]["text"] != text):
                    segments.append({"text": text, "start": round(start, 2), "duration": round(max(end - start, 0), 2)})
                break
    return segments


_STAMP_LINE = re.compile(r"^\[?((?:\d{1,2}:)?\d{1,2}:\d{2})\]?(?:\s*[-–]?\s*(.*))?$")
# Screen-reader labels YouTube puts under each timestamp when you copy its transcript panel.
_SPOKEN_TIME = re.compile(r"^\d+\s+(hours?|minutes?|seconds?)(,\s*\d+\s+(hours?|minutes?|seconds?))*$", re.I)


def _stamp_secs(stamp: str) -> float:
    parts = [int(x) for x in stamp.split(":")]
    secs = 0
    for x in parts:
        secs = secs * 60 + x
    return float(secs)


def parse_timestamped(raw: str) -> list[dict] | None:
    """Parse a transcript copied from YouTube ("0:00" lines, or "0:00 text" lines).

    Returns [{text, start, duration}], or None when the text isn't a timestamped transcript.
    """
    lines = [l.strip() for l in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    lines = [l for l in lines if l and not _SPOKEN_TIME.match(l)]
    if len(lines) < 4:
        return None
    stamped = sum(1 for l in lines if _STAMP_LINE.match(l))
    if stamped < 3 or stamped < len(lines) * 0.25:
        return None
    segments: list[dict] = []
    current: dict | None = None
    for line in lines:
        m = _STAMP_LINE.match(line)
        if m:
            if current and current["text"]:
                segments.append(current)
            current = {"text": (m.group(2) or "").strip(), "start": _stamp_secs(m.group(1)), "duration": 0.0}
        elif current is not None:
            current["text"] = (current["text"] + " " + line).strip()
    if current and current["text"]:
        segments.append(current)
    for a, b in zip(segments, segments[1:]):
        a["duration"] = round(max(b["start"] - a["start"], 0), 2)
    if segments:
        segments[-1]["duration"] = 4.0
    return segments if len(segments) >= 3 else None


def extract(filename: str, data: bytes) -> dict:
    """Returns {title, text} or {title, segments}."""
    name = (filename or "upload").strip()
    lower = name.lower()
    title = re.sub(r"\.[a-z0-9]+$", "", name, flags=re.I) or "Uploaded file"

    if lower.endswith(".pdf"):
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise UserFacingError("PDF support needs the 'pypdf' package. Run: pip install pypdf", 500) from exc
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                try:
                    reader.decrypt("")
                except Exception as exc:  # noqa: BLE001
                    raise UserFacingError("That PDF is password-protected.", 422) from exc
            pages = [(p.extract_text() or "") for p in reader.pages]
        except UserFacingError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise UserFacingError("Couldn't read that PDF. It may be damaged.", 422) from exc
        text = "\n".join(pages)
        # Re-join words hyphenated across line breaks, then flatten line breaks.
        text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
        text = re.sub(r"\s*\n\s*", " ", text)
        if len(text.split()) < 30:
            raise UserFacingError("That PDF has almost no selectable text (it may be scanned images).", 422)
        meta_title = ""
        try:
            meta_title = (reader.metadata.title or "") if reader.metadata else ""
        except Exception:  # noqa: BLE001
            pass
        return {"title": meta_title.strip() or title, "text": text}

    try:
        raw = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raw = data.decode("latin-1")

    if lower.endswith((".srt", ".vtt")):
        segments = parse_subtitles(raw)
        if not segments:
            raise UserFacingError("Couldn't find any captions in that subtitle file.", 422)
        return {"title": title, "segments": segments}

    if lower.endswith((".txt", ".md", ".markdown", ".text")):
        if len(raw.split()) < 30:
            raise UserFacingError("That file is too short to take notes from.", 422)
        return {"title": title, "text": raw}

    raise UserFacingError("Unsupported file type. Upload a PDF, TXT, MD, SRT or VTT file.", 415)
