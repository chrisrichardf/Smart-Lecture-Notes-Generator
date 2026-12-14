"""YouTube helpers: video IDs, transcripts, languages, metadata, playlists."""
import json
import logging
import re
import time
import urllib.parse
import urllib.request

import youtube_transcript_api as yta
from youtube_transcript_api import YouTubeTranscriptApi

from . import store
from .config import (
    WEBSHARE_PROXY_PASSWORD,
    WEBSHARE_PROXY_USERNAME,
    YT_COOKIES_FILE,
    YT_PROXY_HTTP,
    YT_PROXY_HTTPS,
)

log = logging.getLogger("edumind")


class UserFacingError(Exception):
    """An error whose message is safe and helpful to show to the user."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ─────────────────────────────────────────────
# IDs
# ─────────────────────────────────────────────
_ID_PATTERNS = [
    r"(?:v=|vi=)([a-zA-Z0-9_-]{11})",
    r"youtu\.be/([a-zA-Z0-9_-]{11})",
    r"(?:embed|shorts|live|v)/([a-zA-Z0-9_-]{11})",
]


def get_video_id(url: str) -> str:
    url = (url or "").strip()
    for pattern in _ID_PATTERNS:
        m = re.search(pattern, url)
        if m:
            return m.group(1)
    if re.fullmatch(r"[a-zA-Z0-9_-]{11}", url):
        return url
    raise UserFacingError("That doesn't look like a YouTube video link. Paste a full URL like https://www.youtube.com/watch?v=…")


def get_playlist_id(url: str) -> str | None:
    m = re.search(r"[?&]list=([a-zA-Z0-9_-]+)", url or "")
    return m.group(1) if m else None


# ─────────────────────────────────────────────
# Transcript API client (with optional proxy)
# ─────────────────────────────────────────────
def _api() -> YouTubeTranscriptApi:
    proxy_config = None
    try:
        from youtube_transcript_api.proxies import GenericProxyConfig, WebshareProxyConfig

        if WEBSHARE_PROXY_USERNAME and WEBSHARE_PROXY_PASSWORD:
            proxy_config = WebshareProxyConfig(
                proxy_username=WEBSHARE_PROXY_USERNAME,
                proxy_password=WEBSHARE_PROXY_PASSWORD,
            )
        elif YT_PROXY_HTTP or YT_PROXY_HTTPS:
            proxy_config = GenericProxyConfig(
                http_url=YT_PROXY_HTTP or None,
                https_url=YT_PROXY_HTTPS or YT_PROXY_HTTP or None,
            )
    except ImportError:
        pass
    return YouTubeTranscriptApi(proxy_config=proxy_config)


def _err(name: str):
    return getattr(yta, name, None) or type(name, (Exception,), {})


BLOCK_MSG = (
    "YouTube is temporarily limiting transcript requests from your internet connection (this "
    "happens after many requests, and usually clears within an hour or two). Videos you've "
    "opened before still work. Easiest fix: open the video on YouTube and click the EduMind browser "
    "extension's button; it reads the video's captions from the page. Or click '...more' then "
    "'Show transcript', copy it, and paste it in the Text tab; the timestamps are kept. Adding a "
    "Gemini API key also fixes this (Gemini watches the video for you). For other fixes, see 'If YouTube blocks requests' in the README."
)


def _friendly(exc: Exception) -> UserFacingError:
    """Turn youtube-transcript-api exceptions into plain-English messages."""
    checks = [
        ("TranscriptsDisabled", "This video has captions turned off, so there's no transcript to read. Try another video, or paste a transcript in the Text tab.", 422),
        ("NoTranscriptFound", "No transcript exists for this video in the language you picked. Try 'Auto' or another language.", 422),
        ("NotTranslatable", "This transcript can't be translated. Pick 'No translation'.", 422),
        ("TranslationLanguageNotAvailable", "YouTube can't translate this transcript into that language.", 422),
        ("VideoUnavailable", "That video is unavailable (private, deleted, or region-locked).", 404),
        ("InvalidVideoId", "That video ID isn't valid. Check the link.", 400),
        ("AgeRestricted", "This video is age-restricted, so its transcript can't be fetched.", 422),
        ("RequestBlocked", BLOCK_MSG, 503),
        ("IpBlocked", BLOCK_MSG, 503),
        ("PoTokenRequired", BLOCK_MSG, 503),
        ("VideoUnplayable", "That video can't be played, so no transcript is available.", 422),
    ]
    for name, msg, status in checks:
        cls = getattr(yta, name, None)
        if cls and isinstance(exc, cls):
            return UserFacingError(msg, status)
    if type(exc).__name__ in ("ConnectionError", "ConnectTimeout", "ReadTimeout", "SSLError", "ProxyError"):
        return UserFacingError(
            "Couldn't reach YouTube from this computer. Your network (Wi-Fi, firewall or antivirus) may be "
            "blocking it, or you may be offline. If the video plays in your browser, click the EduMind browser "
            "extension's button on it; it reads the captions from the page. Or open the video, click '...more' then 'Show transcript', "
            "copy it, and paste it in the Text tab; the timestamps are kept. Or add a free Gemini API key (see "
            "'Turn on AI mode' in the README) and EduMind will have Gemini watch the video instead.", 503)
    return UserFacingError(f"Couldn't fetch the transcript from YouTube ({type(exc).__name__}). Try again in a moment.", 502)


# ─────────────────────────────────────────────
# Languages
# ─────────────────────────────────────────────
def list_languages(video_id: str) -> dict:
    cached = store.get("langs", video_id, max_age=86400)
    if cached:
        return cached
    try:
        tl = _api().list(video_id)
    except Exception as exc:  # noqa: BLE001
        raise _friendly(exc) from exc
    available = []
    translations: dict[str, str] = {}
    for t in tl:
        available.append({
            "code": t.language_code,
            "name": t.language,
            "generated": bool(t.is_generated),
            "translatable": bool(t.is_translatable),
        })
        for lang in getattr(t, "translation_languages", []) or []:
            code = getattr(lang, "language_code", None) or (lang.get("language_code") if isinstance(lang, dict) else None)
            name = getattr(lang, "language", None) or (lang.get("language") if isinstance(lang, dict) else None)
            if code and name:
                translations[code] = name
    result = {
        "available": available,
        "translations": [{"code": c, "name": n} for c, n in sorted(translations.items(), key=lambda kv: kv[1])],
    }
    store.put("langs", video_id, result)
    return result


# ─────────────────────────────────────────────
# Transcript
# ─────────────────────────────────────────────
def fetch_transcript(video_id: str, language: str = "", translate: str = "") -> dict:
    """Returns {segments: [{text, start, duration}], language, language_code, generated}."""
    key = f"{video_id}:{language or 'auto'}:{translate or '-'}"
    cached = store.get("transcript", key)
    if cached:
        return cached

    try:
        tl = _api().list(video_id)
        transcripts = list(tl)
        if not transcripts:
            raise UserFacingError("This video has no transcript.", 422)

        if language:
            transcript = tl.find_transcript([language])
        else:
            # Prefer manually created English, then any English, then the first manual one, then anything.
            transcript = None
            for finder in (
                lambda: tl.find_manually_created_transcript(["en", "en-US", "en-GB"]),
                lambda: tl.find_transcript(["en", "en-US", "en-GB"]),
            ):
                try:
                    transcript = finder()
                    break
                except Exception:  # noqa: BLE001
                    continue
            if transcript is None:
                manual = [t for t in transcripts if not t.is_generated]
                transcript = (manual or transcripts)[0]

        if translate and translate != transcript.language_code:
            transcript = transcript.translate(translate)

        fetched = transcript.fetch()
    except UserFacingError:
        raise
    except Exception as exc:  # noqa: BLE001
        friendly = _friendly(exc)
        # Blocked or a network hiccup: try the second route before giving up.
        if friendly.status in (502, 503):
            backup = _fetch_with_ytdlp(video_id, language, translate)
            if not backup:
                backup = _fetch_with_gemini(video_id, translate or language)
            if backup:
                store.put("transcript", key, backup)
                return backup
        raise friendly from exc

    segments = [
        {"text": s.text, "start": round(float(s.start), 2), "duration": round(float(getattr(s, "duration", 0) or 0), 2)}
        for s in fetched
    ]
    result = {
        "segments": segments,
        "language": getattr(fetched, "language", "") or getattr(transcript, "language", ""),
        "language_code": getattr(fetched, "language_code", "") or getattr(transcript, "language_code", ""),
        "generated": bool(getattr(fetched, "is_generated", False)),
    }
    store.put("transcript", key, result)
    return result


def _fetch_with_gemini(video_id: str, language: str) -> dict | None:
    """Last route: Gemini watches the video on Google's servers (needs GEMINI_API_KEY)."""
    from . import gemini

    if not gemini.api_key():
        return None
    try:
        return gemini.transcribe_youtube(video_id, language)
    except UserFacingError as exc:
        log.warning("Gemini transcript route failed for %s: %s", video_id, exc)
        if exc.status in (401, 429):
            raise  # a bad key or rate limit is worth telling the user about
        return None


def _ytdlp_opts(extra: dict | None = None) -> dict:
    opts = {"quiet": True, "no_warnings": True, "skip_download": True}
    proxy = YT_PROXY_HTTPS or YT_PROXY_HTTP
    if proxy:
        opts["proxy"] = proxy
    if YT_COOKIES_FILE:
        opts["cookiefile"] = YT_COOKIES_FILE
    opts.update(extra or {})
    return opts


def _fetch_with_ytdlp(video_id: str, language: str, translate: str) -> dict | None:
    """Second route to the captions, through yt-dlp. Returns None if it fails too."""
    try:
        import yt_dlp
    except ImportError:
        return None
    url = f"https://www.youtube.com/watch?v={video_id}"
    try:
        with yt_dlp.YoutubeDL(_ytdlp_opts()) as ydl:
            info = ydl.extract_info(url, download=False)
            manual = info.get("subtitles") or {}
            auto = info.get("automatic_captions") or {}

            def pick(table: dict, codes: list[str]):
                for c in codes:
                    for k in table:
                        if k == c or k.split("-")[0] == c:
                            return k, table[k]
                return None

            wanted = [translate] if translate else ([language] if language else ["en"])
            choice = pick(manual, wanted) or pick(auto, wanted)
            generated = choice is not None and choice[0] not in manual
            if choice is None and not translate and not language:
                # No English: take the first manual track, else the video's original auto track.
                if manual:
                    choice, generated = next(iter(manual.items())), False
                else:
                    orig = [k for k in auto if k.endswith("-orig")]
                    if orig:
                        choice, generated = (orig[0], auto[orig[0]]), True
            if choice is None:
                return None
            code, formats = choice
            fmt = next((f for f in formats if f.get("ext") == "json3"), None)
            if not fmt:
                return None
            data = None
            for attempt in range(2):
                try:
                    data = json.loads(ydl.urlopen(fmt["url"]).read().decode("utf-8"))
                    break
                except Exception:  # noqa: BLE001
                    if attempt == 0:
                        time.sleep(2)
            if not data:
                return None
    except Exception:  # noqa: BLE001
        return None

    segments = []
    for ev in data.get("events", []):
        text = "".join(seg.get("utf8", "") for seg in ev.get("segs") or []).replace("\n", " ").strip()
        if text:
            segments.append({
                "text": text,
                "start": round(ev.get("tStartMs", 0) / 1000, 2),
                "duration": round(ev.get("dDurationMs", 0) / 1000, 2),
            })
    if not segments:
        return None
    code = code.replace("-orig", "")
    return {"segments": segments, "language": code, "language_code": code, "generated": generated}


# ─────────────────────────────────────────────
# Metadata (title, channel, thumbnail) via oEmbed
# ─────────────────────────────────────────────
def get_meta(video_id: str) -> dict:
    cached = store.get("meta", video_id, max_age=7 * 86400)
    if cached:
        return cached
    meta = {
        "id": video_id,
        "title": "",
        "author": "",
        "thumbnail": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "url": f"https://www.youtube.com/watch?v={video_id}",
    }
    try:
        q = urllib.parse.urlencode({"url": meta["url"], "format": "json"})
        req = urllib.request.Request(
            f"https://www.youtube.com/oembed?{q}", headers={"User-Agent": "Mozilla/5.0 (EduMind)"}
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        meta["title"] = data.get("title", "")
        meta["author"] = data.get("author_name", "")
        store.put("meta", video_id, meta)
    except Exception:  # noqa: BLE001 - metadata is a nice-to-have
        pass
    return meta


# ─────────────────────────────────────────────
# Playlists (via yt-dlp, metadata only, no downloads)
# ─────────────────────────────────────────────
def list_playlist(playlist_id: str, limit: int) -> dict:
    cached = store.get("playlist", f"{playlist_id}:{limit}", max_age=3600)
    if cached:
        return cached
    try:
        import yt_dlp
    except ImportError as exc:
        raise UserFacingError("Playlist support needs the 'yt-dlp' package. Run: pip install yt-dlp", 500) from exc

    opts = {
        "extract_flat": "in_playlist",
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "playlistend": limit,
    }
    try:
        with yt_dlp.YoutubeDL(_ytdlp_opts(opts)) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/playlist?list={playlist_id}", download=False)
    except Exception as exc:  # noqa: BLE001
        raise UserFacingError("Couldn't read that playlist. Make sure it's public.", 422) from exc

    videos = []
    for entry in (info or {}).get("entries") or []:
        vid = entry.get("id")
        if vid and re.fullmatch(r"[a-zA-Z0-9_-]{11}", vid):
            videos.append({"id": vid, "title": entry.get("title") or ""})
        if len(videos) >= limit:
            break
    if not videos:
        raise UserFacingError("That playlist is empty or private.", 422)
    result = {"id": playlist_id, "title": (info or {}).get("title") or "Playlist", "videos": videos}
    store.put("playlist", f"{playlist_id}:{limit}", result)
    return result
