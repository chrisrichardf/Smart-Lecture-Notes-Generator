"""EduMind: turn YouTube videos, playlists, PDFs and text into study notes.

Run locally:   uvicorn main:app --port 8000      (then open http://127.0.0.1:8000)
"""
from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend import ai, extract, pipeline, ratelimit, youtube
from backend import languages as write_in_menu
from backend.config import CORS_ORIGINS, MAX_UPLOAD_MB, PLAYLIST_MAX_VIDEOS, RATE_CHAT, RATE_LIGHT, RATE_PROCESS, ROOT
from backend.youtube import UserFacingError

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("scriptorium")
STATIC = ROOT / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    import nltk

    for pkg in ["punkt", "punkt_tab", "stopwords"]:
        try:
            nltk.download(pkg, quiet=True)
        except Exception:  # noqa: BLE001
            log.warning("Couldn't download NLTK data '%s' (offline?)", pkg)
    yield


app = FastAPI(title="EduMind", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _no_stale_frontend(request: Request, call_next):
    # Make browsers re-check the page/scripts so updates show up immediately.
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(UserFacingError)
async def _user_error(_: Request, exc: UserFacingError):
    return JSONResponse({"error": str(exc)}, status_code=exc.status)


@app.exception_handler(HTTPException)
async def _http_error(_: Request, exc: HTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


# ─────────────────────────────────────────────
# Models
# ─────────────────────────────────────────────
class ProcessRequest(BaseModel):
    source: Literal["youtube", "playlist", "text"] = "youtube"
    url: str = ""
    text: str = Field("", max_length=3_000_000)
    segments: list[dict] | None = None
    title: str = Field("", max_length=300)
    length: Literal["short", "medium", "detailed"] = "medium"
    mode: Literal["classic", "ai"] = "classic"
    language: str = Field("", max_length=20)
    translate: str = Field("", max_length=20)
    captions: str = Field("", max_length=64)  # token from /api/captions (browser-extension failsafe)


class CaptionSegment(BaseModel):
    text: str = Field(..., max_length=2000)
    start: float = Field(0, ge=0, le=200_000)
    duration: float = Field(0, ge=0, le=10_000)


class CaptionsRequest(BaseModel):
    """Captions read by the browser extension from the YouTube page the user has open."""
    video_id: str = Field(..., pattern=r"^[A-Za-z0-9_-]{11}$")
    title: str = Field("", max_length=300)
    author: str = Field("", max_length=200)
    language: str = Field("", max_length=100)
    language_code: str = Field("", max_length=20)
    generated: bool = False
    segments: list[CaptionSegment] = Field(..., min_length=1, max_length=30_000)


class ChatRequest(BaseModel):
    doc_id: str = Field(..., max_length=200)
    question: str = Field(..., max_length=4000)
    history: list[dict] = []
    mode: Literal["classic", "ai"] = "classic"


# ─────────────────────────────────────────────
# API
# ─────────────────────────────────────────────
@app.get("/api/status")
def status():
    return {
        "ok": True,
        "ai": ai.status(),
        "limits": {"playlist_max_videos": PLAYLIST_MAX_VIDEOS, "max_upload_mb": MAX_UPLOAD_MB},
        "write_in": write_in_menu.menu(),
    }


@app.get("/api/meta")
def meta(url: str, request: Request):
    ratelimit.check(request, "light", RATE_LIGHT)
    pid = youtube.get_playlist_id(url)
    try:
        vid = youtube.get_video_id(url)
    except UserFacingError:
        if pid:
            return {"playlist_id": pid}
        raise
    return {**youtube.get_meta(vid), "playlist_id": pid}


@app.get("/api/languages")
def languages(url: str, request: Request):
    ratelimit.check(request, "light", RATE_LIGHT)
    return youtube.list_languages(youtube.get_video_id(url))


@app.post("/api/process")
def process(req: ProcessRequest, request: Request):
    """Streams newline-delimited JSON: {"type":"stage"} ... then {"type":"result"} or {"type":"error"}."""
    ratelimit.check(request, "process", RATE_PROCESS)
    opts = dict(length=req.length, mode=req.mode)

    if req.source == "youtube":
        events = pipeline.video_events(req.url, language=req.language, translate=req.translate,
                                       captions=req.captions, **opts)
    elif req.source == "playlist":
        events = pipeline.playlist_events(req.url, language=req.language, translate=req.translate, **opts)
    else:
        events = pipeline.text_events(text=req.text or None, segments=req.segments, title=req.title,
                                      translate=req.translate, **opts)

    def stream():
        try:
            for ev in events:
                yield json.dumps(ev, ensure_ascii=False) + "\n"
        except UserFacingError as exc:
            yield json.dumps({"type": "error", "message": str(exc)}) + "\n"
        except Exception:  # noqa: BLE001
            log.exception("Processing failed")
            yield json.dumps({"type": "error", "message": "Something went wrong while making your notes. Please try again."}) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


@app.post("/api/captions")
def captions(req: CaptionsRequest, request: Request):
    """Failsafe for when the server can't reach YouTube: the extension sends the captions it read
    from the user's own YouTube tab. Returns a one-time token for /api/process."""
    ratelimit.check(request, "process", RATE_PROCESS)
    return {"token": pipeline.save_captions(req.model_dump())}


@app.post("/api/upload")
async def upload(request: Request, file: UploadFile = File(...)):
    ratelimit.check(request, "process", RATE_PROCESS)
    data = await file.read(MAX_UPLOAD_MB * 1024 * 1024 + 1)
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise UserFacingError(f"That file is bigger than {MAX_UPLOAD_MB} MB.", 413)
    return extract.extract(file.filename or "upload", data)


@app.post("/api/chat")
def chat(req: ChatRequest, request: Request):
    ratelimit.check(request, "chat", RATE_CHAT)
    return pipeline.chat(req.doc_id, req.question, req.history, req.mode)


@app.get("/api/health")
def health():
    return {"ok": True}


# ─────────────────────────────────────────────
# Frontend
# ─────────────────────────────────────────────
# Mounted last so /api/* routes win. Serves index.html at "/".
app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")


if __name__ == "__main__":
    import uvicorn

    from backend.config import PORT

    uvicorn.run("main:app", host="127.0.0.1", port=PORT, reload=False)
