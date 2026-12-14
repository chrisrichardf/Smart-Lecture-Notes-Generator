# ❧ EduMind — The Scholar's Companion

Turn YouTube videos, whole playlists, PDFs, subtitle files or pasted text into study material:

- **Notes with timestamps.** Click any ▶ time to jump the built-in player to that moment.
- **Summary, key points, key concepts, and questions** about the actual content.
- **Chapters** that split long videos into sections, each with a mini summary.
- **Flashcards** you can flip, shuffle, and export to Anki or Quizlet.
- **Quiz** of multiple-choice questions with a score.
- **Mind map** you can download as an SVG.
- **Ask the tutor:** chat with the video, with answers that cite timestamps.
- **Transcript** you can search.
- **Library:** every result is saved in your browser. Organise notes into notebooks, tag them, and search.
- **Export** as Markdown, plain text, or PDF (via print), or copy to the clipboard.
- **Languages:** pick the transcript language, or translate the notes.
- **Two engines:**
  - **Classic** is free, fast, and runs on your machine.
  - **AI ✦** uses Claude for much better notes, real questions, and written chat answers.
- Dark "candlelit" theme, caching, rate limiting, and clear error messages.
- A **browser extension** that adds a "Make study notes" button for YouTube.

## Run it on your computer (Windows)

Double-click **`run.bat`** in the project folder, or type `.\run.bat` in a terminal.

- On the first run it creates a virtual environment and installs everything, which takes a few minutes.
- It then opens http://edumind.localhost:8000 (http://127.0.0.1:8000 also works). Keep the black window open while you use the app.
- If the app is already running, it just opens the page. If port 8000 is taken by another program, it uses 8001.

Use `run.bat` rather than `run.ps1`: Windows often blocks `.ps1` scripts with "running scripts is disabled on this system".

Doing it by hand, on any OS:

```bash
python -m venv .venv
.venv/Scripts/activate        # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --port 8000
```

Then open **http://edumind.localhost:8000** (or http://127.0.0.1:8000). The backend serves the page itself, so there's no separate frontend to run.

## Turn on AI mode (optional)

AI mode works with **Gemini** or **Claude**. Either is optional; without one, the app uses its free Classic engine.

**Gemini**
1. Get an API key at https://aistudio.google.com/apikey.
2. Copy `.env.example` to `.env` in the project folder, and add the line `GEMINI_API_KEY=your-key`.
3. Restart the app. The **AI ✦** button becomes clickable.

The model is `gemini-3.8-flash` by default; change it with `GEMINI_MODEL` in `.env`. Free-tier keys have low limits, so if you see "rate-limiting", wait a minute or use Classic.

**Claude:** run `ant auth login` (a browser sign-in), or put `ANTHROPIC_API_KEY=sk-ant-…` in `.env`. Model and effort: `SCRIPTORIUM_MODEL`, `SCRIPTORIUM_EFFORT`.

If both keys are set, Gemini is used. Set `AI_PROVIDER=claude` to prefer Claude. If AI mode fails for any reason, the app falls back to Classic and tells you why. Keep `.env` private: it's already excluded from git.

## Browser extension

1. Open `chrome://extensions` (or `edge://extensions`) and turn on **Developer mode**.
2. Click **Load unpacked** and pick the `extension` folder.
3. On any YouTube video or playlist, click the ❧ toolbar button or right-click → *Make study notes with EduMind*.

If your server is online, put its address in the extension popup.

**Caption failsafe.** On a video, the button first reads that video's captions straight from the YouTube page in your browser (the same captions you can turn on with CC, or the *Show transcript* panel) and sends them to EduMind with the request. So notes still work when the server itself can't reach YouTube, as long as the video plays in your browser. If the page has no captions, the server tries on its own as usual. After updating the extension, click its reload button on `chrome://extensions`.

## Put it online

The repo includes a `render.yaml`, a `Procfile` and a `start.sh`, so it deploys as one service on Render, Railway, Fly or a VPS:

- **Render:** New → Blueprint → pick this repo. Add `ANTHROPIC_API_KEY` if you want AI mode.
- **Anything else:** start command `uvicorn main:app --host 0.0.0.0 --port $PORT`.

### If YouTube blocks requests

**Easiest fix: add a Gemini API key** (see *Turn on AI mode*). When this computer can't get a transcript from YouTube, EduMind asks Gemini to watch the video on Google's servers and write a timestamped transcript. That works even if your network blocks youtube.com. Long videos take a minute or two and use more of the free-tier quota.

YouTube limits how many transcripts one internet connection can fetch. Cloud servers are blocked almost always; a home connection gets blocked for an hour or two after heavy use. When that happens:

- **Videos you opened before still work.** They come from the local cache.
- **Use the browser extension.** Its button reads the captions from the YouTube page you have open, so the server doesn't need to reach YouTube at all.
- **The app tries a second route (yt-dlp) automatically** before showing the error.
- **Paste the transcript.** On YouTube, click *…more* → *Show transcript*, select all of it, copy, and paste it in the **Text** tab. The timestamps are kept. Uploading an `.srt` or `.vtt` file works too.
- **Permanent fix, option 1: a proxy.** Set `WEBSHARE_PROXY_USERNAME` and `WEBSHARE_PROXY_PASSWORD` for Webshare rotating residential proxies, or `YT_PROXY_HTTP` / `YT_PROXY_HTTPS` for any other proxy.
- **Permanent fix, option 2: your YouTube cookies.** Export a `cookies.txt` from a browser where you're signed in to YouTube (with a "Get cookies.txt" extension), save it outside the project, and set `YT_COOKIES_FILE` to its path in `.env`. The second route then fetches as you. Treat that file like a password and never commit it.

If the page and the API live on different domains, open ⚙ Settings in the app and enter the server address, or add `?api=https://your-server` to the page URL.

## Project layout

```
main.py              FastAPI app: API routes + serves the frontend
backend/
  youtube.py         video IDs, transcripts, languages, metadata, playlists, friendly errors
  nlp.py             Classic engine: TF-IDF + LexRank, chapters, flashcards, quiz, mind map
  ai.py              AI engine (Claude): structured notes + tutor chat
  pipeline.py        ties it together, streams progress to the page
  extract.py         PDF / TXT / MD / SRT / VTT uploads
  store.py           SQLite cache (data/cache.sqlite3)
  ratelimit.py       per-IP rate limiting
static/              index.html, style.css, app.js (no build step)
extension/           Chrome/Edge extension
```

## API

| Method | Path | What it does |
|---|---|---|
| GET | `/api/status` | server and AI availability |
| GET | `/api/meta?url=` | video title, channel, and thumbnail |
| GET | `/api/languages?url=` | transcript languages and translation targets |
| POST | `/api/process` | `{source: youtube\|playlist\|text, url, text, length, mode, language, translate}` → streams progress as NDJSON, then the result |
| POST | `/api/upload` | multipart `file` → extracted text or subtitle segments |
| POST | `/api/chat` | `{doc_id, question, history, mode}` → `{answer}` |

Your original files are in `_original_backup/`.
