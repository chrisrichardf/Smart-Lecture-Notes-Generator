"""Settings read from environment variables (see .env.example)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Tiny .env loader so local runs pick up settings without extra packages."""
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


PORT = _int("PORT", 8000)
DB_PATH = Path(os.environ.get("SCRIPTORIUM_DB", ROOT / "data" / "cache.sqlite3"))

# AI mode (Claude)
AI_MODEL = os.environ.get("SCRIPTORIUM_MODEL", "claude-opus-5-5")
AI_EFFORT = os.environ.get("SCRIPTORIUM_EFFORT", "medium")
AI_DISABLED = os.environ.get("SCRIPTORIUM_DISABLE_AI", "").lower() in {"1", "true", "yes"}
# Which AI to use: "auto" (Gemini when GEMINI_API_KEY is set, otherwise Claude), "gemini" or "claude".
AI_PROVIDER = os.environ.get("AI_PROVIDER", "auto").strip().lower()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")

# Rate limits: requests per window, per client IP
RATE_WINDOW_SECONDS = _int("RATE_WINDOW_SECONDS", 600)
RATE_PROCESS = _int("RATE_PROCESS", 20)
RATE_CHAT = _int("RATE_CHAT", 60)
RATE_LIGHT = _int("RATE_LIGHT", 240)
TRUST_PROXY = os.environ.get("TRUST_PROXY", "").lower() in {"1", "true", "yes"}

# Playlists
PLAYLIST_MAX_VIDEOS = _int("PLAYLIST_MAX_VIDEOS", 15)

# Uploads
MAX_UPLOAD_MB = _int("MAX_UPLOAD_MB", 15)

# YouTube proxy (for hosts whose IPs YouTube blocks)
YT_PROXY_HTTP = os.environ.get("YT_PROXY_HTTP", "")
YT_PROXY_HTTPS = os.environ.get("YT_PROXY_HTTPS", "")
WEBSHARE_PROXY_USERNAME = os.environ.get("WEBSHARE_PROXY_USERNAME", "")
WEBSHARE_PROXY_PASSWORD = os.environ.get("WEBSHARE_PROXY_PASSWORD", "")
# Optional cookies.txt exported from a browser where you are signed in to YouTube (used by the backup route).
YT_COOKIES_FILE = os.environ.get("YT_COOKIES_FILE", "")

# CORS: comma-separated origins, "*" by default so the extension / file:// page work
CORS_ORIGINS = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]
