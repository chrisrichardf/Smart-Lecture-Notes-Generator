// Shared by popup.js and background.js.
// readCaptionsFromPage runs INSIDE the YouTube tab (world: MAIN) and reads the captions of the
// video that is open there, the same captions YouTube shows you. It is the failsafe for when the
// EduMind server can't fetch transcripts itself.

/* eslint-disable no-unused-vars */
async function readCaptionsFromPage() {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const url = new URL(location.href);
  const vid = url.searchParams.get('v') || ((url.pathname.match(/\/(?:shorts|live)\/([\w-]{11})/) || [])[1]) || '';
  if (!vid) return { ok: false, error: 'No video on this page.' };

  // The player's data for the video that is actually playing (also right after in-page navigation).
  let pr = null;
  try { pr = document.getElementById('movie_player')?.getPlayerResponse?.() || null; } catch (e) { pr = null; }
  if (!pr || pr.videoDetails?.videoId !== vid) pr = window.ytInitialPlayerResponse || null;
  if (pr && pr.videoDetails?.videoId !== vid) pr = null;

  const out = {
    video_id: vid,
    title: pr?.videoDetails?.title || document.title.replace(/ - YouTube$/, ''),
    author: pr?.videoDetails?.author || '',
    language: '', language_code: '', generated: false, segments: [],
  };

  const tracks = pr?.captions?.playerCaptionsTracklistRenderer?.captionTracks || [];
  const isEn = (t) => /^en\b/.test(t.languageCode || '');
  const track = tracks.find((t) => isEn(t) && t.kind !== 'asr') || tracks.find(isEn)
    || tracks.find((t) => t.kind !== 'asr') || tracks[0] || null;

  // Route 1: caption files. Prefer the ones the player itself already loaded on this page,
  // then the track list.
  const loaded = performance.getEntriesByType('resource').map((e) => e.name)
    .filter((n) => n.includes('/api/timedtext') && n.includes('v=' + vid)).reverse();
  const candidates = [...loaded, ...(track ? [track.baseUrl] : [])];
  for (const raw of candidates) {
    try {
      const u = new URL(raw, location.origin);
      u.searchParams.set('fmt', 'json3');
      const res = await fetch(u.toString(), { credentials: 'include' });
      const text = res.ok ? await res.text() : '';
      if (!text) continue;
      const events = (JSON.parse(text).events || []).filter((e) => e.segs);
      const segments = events.map((e) => ({
        text: e.segs.map((s) => s.utf8 || '').join('').replace(/\s+/g, ' ').trim(),
        start: (e.tStartMs || 0) / 1000,
        duration: (e.dDurationMs || 0) / 1000,
      })).filter((s) => s.text);
      if (segments.length >= 3) {
        const lang = u.searchParams.get('lang') || track?.languageCode || '';
        const t = tracks.find((x) => x.languageCode === lang) || track;
        out.language_code = lang;
        out.language = t?.name?.simpleText || t?.name?.runs?.map((r) => r.text).join('') || lang;
        out.generated = u.searchParams.get('kind') === 'asr' || t?.kind === 'asr';
        out.segments = segments;
        return { ok: true, route: 'captions', ...out };
      }
    } catch (e) { /* try the next one */ }
  }

  // Route 2: the "Show transcript" panel under the video.
  const readPanel = () => [...document.querySelectorAll('ytd-transcript-segment-renderer')].map((el) => {
    const stamp = (el.querySelector('.segment-timestamp')?.textContent || '').trim();
    const text = (el.querySelector('.segment-text')?.textContent || '').replace(/\s+/g, ' ').trim();
    const secs = stamp.split(':').reduce((acc, x) => acc * 60 + (parseInt(x, 10) || 0), 0);
    return { text, start: secs, duration: 0 };
  }).filter((s) => s.text);

  let segments = readPanel();
  if (!segments.length) {
    document.querySelector('ytd-text-inline-expander #expand')?.click();
    await sleep(300);
    const btn = document.querySelector('ytd-video-description-transcript-section-renderer button')
      || [...document.querySelectorAll('button')].find((b) => /show transcript/i.test(b.textContent || ''));
    if (btn) {
      btn.click();
      for (let i = 0; i < 40 && !segments.length; i++) { await sleep(250); segments = readPanel(); }
    }
  }
  if (segments.length >= 3) {
    for (let i = 0; i < segments.length - 1; i++) segments[i].duration = Math.max(segments[i + 1].start - segments[i].start, 0);
    out.segments = segments;
    out.language = track?.name?.simpleText || '';
    out.language_code = track?.languageCode || '';
    out.generated = track?.kind === 'asr';
    return { ok: true, route: 'transcript panel', ...out };
  }
  return { ok: false, error: tracks.length ? "Couldn't read the captions on this page." : 'This video has no captions.' };
}

const DEFAULT_APP = 'http://127.0.0.1:8000';

async function appBase() {
  const { app } = await chrome.storage.sync.get({ app: DEFAULT_APP });
  return (app || DEFAULT_APP).replace(/\/+$/, '');
}

// Reads the captions in `tab`, hands them to the EduMind server, and returns the URL to open.
// Never throws: if anything fails, the plain link is returned and the server tries on its own.
async function notesUrlFor(tab, videoUrl, onStatus = () => {}) {
  const base = await appBase();
  const plain = `${base}/?url=${encodeURIComponent(videoUrl)}`;
  try {
    onStatus('Reading the captions from this video…');
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id }, world: 'MAIN', func: readCaptionsFromPage,
    });
    if (!result || !result.ok) { onStatus((result && result.error) || 'No captions found.'); return plain; }
    onStatus(`Sending ${result.segments.length} caption lines to EduMind…`);
    const { ok, route, ...payload } = result;
    const res = await fetch(`${base}/api/captions`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    });
    if (!res.ok) return plain;
    const { token } = await res.json();
    return `${plain}&captions=${encodeURIComponent(token)}`;
  } catch (e) {
    return plain;
  }
}
