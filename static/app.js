/* EduMind frontend: no build step, no dependencies. */
(() => {
  'use strict';

  /* ═══════════════ Helpers ═══════════════ */
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const LS = {
    get(key, fallback) { try { const v = localStorage.getItem('scriptorium.' + key); return v === null ? fallback : JSON.parse(v); } catch { return fallback; } },
    set(key, value) { localStorage.setItem('scriptorium.' + key, JSON.stringify(value)); },
  };

  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  function inline(s) {
    return esc(s).replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/(^|[^*])\*([^*\n]+?)\*/g, '$1<em>$2</em>');
  }
  function fmtTime(sec) {
    if (sec === null || sec === undefined || isNaN(sec)) return '';
    sec = Math.floor(sec);
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
  }
  function parseTime(str) {
    const p = str.split(':').map(Number);
    return p.length === 3 ? p[0] * 3600 + p[1] * 60 + p[2] : p[0] * 60 + p[1];
  }
  function fmtDate(ts) {
    try { return new Date(ts * 1000).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }); } catch { return ''; }
  }
  function toast(msg) {
    const t = $('#toast');
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(toast._t);
    toast._t = setTimeout(() => t.classList.remove('show'), 2200);
  }
  function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
  function download(filename, text, type = 'text/plain') {
    const blob = new Blob([text], { type: type + ';charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  function safeName(s) { return (s || 'notes').replace(/[\\/:*?"<>|]+/g, '').replace(/\s+/g, ' ').trim().slice(0, 80) || 'notes'; }
  function isPlaylistUrl(u) { return /[?&]list=/.test(u) && !/[?&]v=|youtu\.be\//.test(u); }

  /* ═══════════════ API ═══════════════ */
  function apiBase() {
    const saved = LS.get('api', '');
    if (saved) return saved.replace(/\/+$/, '');
    const q = new URLSearchParams(location.search).get('api');
    if (q) return q.replace(/\/+$/, '');
    if (location.protocol.startsWith('http')) return '';
    return 'http://127.0.0.1:8000';
  }
  async function apiJSON(path, opts = {}) {
    let res;
    try { res = await fetch(apiBase() + path, opts); }
    catch { throw new Error(`Can't reach the server at ${apiBase() || location.origin}. Is the backend running? (See ⚙ Settings.)`); }
    let data = null;
    try { data = await res.json(); } catch { /* not JSON */ }
    if (!res.ok) throw new Error((data && (data.error || data.detail)) || `Server error (${res.status}).`);
    return data;
  }
  async function apiStream(path, body, onEvent) {
    let res;
    try {
      res = await fetch(apiBase() + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    } catch {
      throw new Error(`Can't reach the server at ${apiBase() || location.origin}. Is the backend running? (See ⚙ Settings.)`);
    }
    if (!res.ok || !res.body) {
      let msg = `Server error (${res.status}).`;
      try { const d = await res.json(); msg = d.error || (typeof d.detail === 'string' ? d.detail : 'Invalid request.'); } catch { /* ignore */ }
      throw new Error(msg);
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '', result = null;
    for (;;) {
      const { value, done } = await reader.read();
      if (value) buf += dec.decode(value, { stream: true });
      let nl;
      while ((nl = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (!line) continue;
        const ev = JSON.parse(line);
        if (ev.type === 'error') throw new Error(ev.message);
        if (ev.type === 'result') result = ev.data;
        onEvent(ev);
      }
      if (done) break;
    }
    if (!result) throw new Error('The server stopped before the notes were finished. Please try again.');
    return result;
  }

  /* ═══════════════ State ═══════════════ */
  const state = {
    source: 'youtube',
    length: LS.get('length', 'medium'),
    mode: LS.get('mode', 'classic'),
    ai: { available: false, reason: '' },
    file: null,              // {title, text} or {title, segments}
    current: null,           // result being shown
    parentPlaylist: null,    // when drilling into a playlist video
    tab: 'notes',
    player: null,            // {videoId, ready}
    busy: false,
  };

  /* ═══════════════ Page transitions ═══════════════ */
  function enterApp() {
    const landing = $('#landing'), app = $('#app');
    landing.style.transition = 'opacity 0.45s ease, transform 0.45s ease';
    landing.style.opacity = '0';
    landing.style.transform = 'translateY(-14px)';
    setTimeout(() => {
      landing.style.display = 'none';
      app.style.opacity = '0';
      app.style.display = 'flex';
      requestAnimationFrame(() => requestAnimationFrame(() => { app.style.transition = 'opacity 0.5s ease'; app.style.opacity = '1'; }));
      $('#url-input').focus();
    }, 440);
    LS.set('entered', true);
  }
  function goLanding() {
    const landing = $('#landing'), app = $('#app');
    app.style.transition = 'opacity 0.38s ease';
    app.style.opacity = '0';
    setTimeout(() => {
      app.style.display = 'none';
      landing.style.display = '';
      landing.style.opacity = '0';
      landing.style.transform = 'translateY(0)';
      requestAnimationFrame(() => requestAnimationFrame(() => { landing.style.opacity = '1'; }));
    }, 360);
  }
  function showAppInstantly() {
    $('#landing').style.display = 'none';
    $('#app').style.display = 'flex';
    $('#app').style.opacity = '1';
  }

  /* ═══════════════ Theme ═══════════════ */
  function setTheme(dark) {
    if (dark) document.documentElement.setAttribute('data-theme', 'dark');
    else document.documentElement.removeAttribute('data-theme');
    $('#theme-btn').textContent = dark ? '☀' : '☾';
    LS.set('theme', dark ? 'dark' : 'light');
  }

  /* ═══════════════ Input: tabs & options ═══════════════ */
  function setSource(src) {
    state.source = src;
    $$('#source-tabs .tab').forEach(t => t.classList.toggle('active', t.dataset.source === src));
    $$('.source-pane').forEach(p => p.classList.toggle('hidden', p.dataset.pane !== src));
  }
  function setSegment(id, value) {
    $$(`#${id} button`).forEach(b => b.classList.toggle('active', b.dataset.value === value));
  }
  function setMode(mode) {
    if (mode === 'ai' && !state.ai.available) {
      toast('AI mode is not set up on the server yet.');
      mode = 'classic';
    }
    state.mode = mode;
    LS.set('mode', mode);
    setSegment('mode-seg', mode);
  }
  function renderAiHint() {
    const btn = $('#mode-seg button[data-value="ai"]');
    const hint = $('#ai-hint');
    if (state.ai.available) {
      btn.disabled = false;
      hint.classList.add('hidden');
    } else {
      btn.disabled = true;
      btn.title = 'AI mode unavailable: ' + (state.ai.reason || 'not configured');
      hint.innerHTML = `AI ✦ mode is off: ${esc(state.ai.reason || 'not configured')}`;
      hint.classList.remove('hidden');
      if (state.mode === 'ai') setMode('classic');
    }
  }

  /* URL preview + languages */
  const loadPreview = debounce(async () => {
    const url = $('#url-input').value.trim();
    const box = $('#preview');
    if (!url) { box.classList.add('hidden'); resetLangs(); return; }
    if (isPlaylistUrl(url)) {
      box.classList.remove('hidden');
      box.innerHTML = `<div><div class="preview-title">That's a playlist link.</div><div class="preview-author"><a href="#" id="switch-pl">Switch to the Playlist tab →</a></div></div>`;
      $('#switch-pl').onclick = e => { e.preventDefault(); $('#playlist-input').value = url; setSource('playlist'); };
      return;
    }
    try {
      const meta = await apiJSON('/api/meta?url=' + encodeURIComponent(url));
      if (url !== $('#url-input').value.trim()) return;
      box.classList.remove('hidden');
      box.innerHTML = `<img src="${esc(meta.thumbnail)}" alt="">
        <div><div class="preview-title">${esc(meta.title || 'YouTube video')}</div>
        <div class="preview-author">${esc(meta.author || '')}</div></div>`;
      loadLanguages(url);
    } catch (e) {
      box.classList.remove('hidden');
      box.innerHTML = `<div class="preview-author">${esc(e.message)}</div>`;
      resetLangs();
    }
  }, 450);

  function resetLangs() {
    $('#lang-select').innerHTML = '<option value="">Auto</option>';
  }
  async function loadLanguages(url) {
    resetLangs();
    try {
      const data = await apiJSON('/api/languages?url=' + encodeURIComponent(url));
      if (url !== $('#url-input').value.trim()) return;
      $('#lang-select').innerHTML = '<option value="">Auto</option>' + data.available
        .map(l => `<option value="${esc(l.code)}">${esc(l.name)}${l.generated ? ' (auto)' : ''}</option>`).join('');
    } catch { /* languages are optional */ }
  }

  /* "Write notes in": languages and fun styles (from the server) */
  function fillWriteIn(menu) {
    const sel = $('#translate-select');
    const keep = sel.value;
    const opts = list => list.map(l => `<option value="${esc(l.code)}">${esc(l.name)}</option>`).join('');
    sel.innerHTML = '<option value="">Same as the source</option>'
      + `<optgroup label="Fun styles (AI)">${opts(menu.styles || [])}</optgroup>`
      + `<optgroup label="Languages">${opts(menu.languages || [])}</optgroup>`;
    sel.value = keep;
  }

  /* File upload */
  async function handleFile(file) {
    if (!file) return;
    const label = $('#file-name');
    label.textContent = `Reading ${file.name}…`;
    state.file = null;
    const form = new FormData();
    form.append('file', file);
    try {
      const data = await apiJSON('/api/upload', { method: 'POST', body: form });
      state.file = data;
      const words = data.text ? data.text.split(/\s+/).length : data.segments.length + ' caption lines';
      label.textContent = `✓ ${file.name} — ${typeof words === 'number' ? words.toLocaleString() + ' words' : words}. Ready.`;
    } catch (e) {
      label.textContent = '✕ ' + e.message;
    }
  }

  function videoIdOf(url) {
    const m = String(url).match(/(?:v=|youtu\.be\/|shorts\/|embed\/|live\/)([A-Za-z0-9_-]{11})/);
    return m ? m[1] : (/^[A-Za-z0-9_-]{11}$/.test(url) ? url : '');
  }

  /* ═══════════════ Generate ═══════════════ */
  function buildRequest() {
    const base = { length: state.length, mode: state.mode, translate: $('#translate-select').value };
    switch (state.source) {
      case 'youtube': {
        const url = $('#url-input').value.trim();
        if (!url) return flagEmpty('#url-input');
        if (isPlaylistUrl(url)) return { ...base, source: 'playlist', url };
        const req = { ...base, source: 'youtube', url, language: $('#lang-select').value };
        // Captions sent by the browser extension for this video (used when the server can't reach YouTube).
        if (state.captions && videoIdOf(url) === state.captions.video) req.captions = state.captions.token;
        return req;
      }
      case 'playlist': {
        const url = $('#playlist-input').value.trim();
        if (!url) return flagEmpty('#playlist-input');
        return { ...base, source: 'playlist', url };
      }
      case 'text': {
        const text = $('#text-input').value.trim();
        if (!text) return flagEmpty('#text-input');
        return { ...base, source: 'text', text, title: $('#text-title').value.trim() };
      }
      case 'file': {
        if (!state.file) { toast('Choose a file first.'); return null; }
        return { ...base, source: 'text', title: state.file.title, text: state.file.text || '', segments: state.file.segments || null };
      }
    }
    return null;
  }
  function flagEmpty(sel) {
    const el = $(sel);
    el.classList.add('error'); el.focus();
    setTimeout(() => el.classList.remove('error'), 700);
    return null;
  }

  async function generate() {
    if (state.busy) return;
    const req = buildRequest();
    if (!req) return;
    state.busy = true;
    const btn = $('#gen-btn');
    btn.disabled = true;
    btn.innerHTML = '⏳ &nbsp; Working…';
    const out = $('#output-section');
    out.innerHTML = '';
    const loading = $('#loading');
    const list = $('#stage-list');
    list.innerHTML = '';
    loading.classList.add('visible');

    try {
      const result = await apiStream('/api/process', req, ev => {
        if (ev.type !== 'stage') return;
        $$('li', list).forEach(li => { li.classList.remove('current'); li.classList.add('done'); });
        const li = document.createElement('li');
        li.className = 'current';
        li.textContent = ev.message;
        list.appendChild(li);
      });
      state.parentPlaylist = null;
      libraryAdd(result);
      showResult(result);
    } catch (e) {
      out.innerHTML = `<div class="err-card"><strong>Couldn't make notes —</strong> ${esc(e.message)}</div>`;
      if (/Show transcript/.test(e.message) && state.source === 'youtube') {
        const url = $('#url-input').value.trim();
        const row = document.createElement('div');
        row.className = 'err-actions';
        row.innerHTML = `<a class="icon-btn" target="_blank" rel="noopener" href="${esc(url)}">Open the video on YouTube ↗</a>
          <button class="icon-btn" type="button">Paste the transcript instead</button>`;
        row.querySelector('button').onclick = () => {
          const t = $('#preview .preview-title')?.textContent || '';
          if (t && !$('#text-title').value) $('#text-title').value = t;
          setSource('text');
          $('#text-input').focus();
        };
        out.querySelector('.err-card').appendChild(row);
      }
    } finally {
      loading.classList.remove('visible');
      btn.disabled = false;
      btn.innerHTML = '✦ &nbsp; Generate Notes';
      state.busy = false;
    }
  }

  /* ═══════════════ Result rendering ═══════════════ */
  const TABS = [
    ['notes', '📜 Notes'], ['chapters', '🧭 Chapters'], ['flashcards', '🃏 Flashcards'], ['quiz', '✎ Quiz'],
    ['mindmap', '🕸 Mind Map'], ['chat', '🕯 Ask'], ['transcript', '📃 Transcript'],
  ];

  function hasVideo(r) { return r && r.source && r.source.type === 'youtube'; }

  function showResult(result, { keepTab = false } = {}) {
    state.current = result;
    state.player = null;
    if (!keepTab) state.tab = 'notes';
    const out = $('#output-section');
    if (result.kind === 'playlist') { renderPlaylist(result, out); return; }

    const src = result.source || {};
    const badges = [
      result.mode === 'ai' ? '<span class="badge ai">AI ✦</span>' : '<span class="badge">Classic</span>',
      `<span class="badge">${esc(result.length || 'medium')}</span>`,
      result.duration ? `<span class="badge">${fmtTime(result.duration)}</span>` : '',
      src.language ? `<span class="badge">${esc(src.language)}</span>` : '',
      src.translated_to ? `<span class="badge">→ ${esc(src.translated_label || src.translated_to)}</span>` : '',
      result.stats ? `<span class="badge">${result.stats.words.toLocaleString()} words · ${result.stats.reading_minutes} min read</span>` : '',
      result.stats?.study_minutes ? `<span class="badge" title="Reading the notes plus the flashcards and quiz">⏱ ~${result.stats.study_minutes} min to study</span>` : '',
      result.stats?.difficulty ? `<span class="badge diff-${result.stats.difficulty.toLowerCase()}" title="Estimated from sentence length and how many long, technical words are used (reading grade ${result.stats.grade})">${result.stats.difficulty} level</span>` : '',
    ].join('');

    const tabs = TABS.filter(([k]) => {
      if (k === 'chapters') return result.chapters && result.chapters.length;
      if (k === 'flashcards') return result.flashcards && result.flashcards.length;
      if (k === 'quiz') return result.quiz && result.quiz.length;
      if (k === 'mindmap') return result.mindmap && result.mindmap.branches && result.mindmap.branches.length;
      if (k === 'transcript') return result.transcript && result.transcript.length;
      if (k === 'chat') return !!result.doc_id;
      return true;
    });
    if (!tabs.find(([k]) => k === state.tab)) state.tab = 'notes';

    out.innerHTML = `
      ${state.parentPlaylist ? `<button class="icon-btn" id="back-pl" style="margin-bottom:1rem">← Back to “${esc(state.parentPlaylist.title)}”</button>` : ''}
      <div class="result-head">
        ${src.thumbnail ? `<img class="result-thumb" src="${esc(src.thumbnail)}" alt="" id="thumb">` : ''}
        <div style="flex:1;min-width:0">
          <h2 class="result-title">${esc(result.title)}</h2>
          ${src.author ? `<div class="result-sub">${esc(src.author)}</div>` : ''}
          <div class="badges">${badges}</div>
          <div class="actions">
            ${hasVideo(result) ? '<button class="icon-btn" data-act="video">💬 Captions</button>' : ''}
            <button class="icon-btn" data-act="copy">⧉ Copy</button>
            <button class="icon-btn" data-act="md">⬇ .md</button>
            <button class="icon-btn" data-act="txt">⬇ .txt</button>
            <button class="icon-btn" data-act="pdf">⎙ PDF</button>
            <button class="icon-btn" data-act="save">★ Save to notebook</button>
          </div>
        </div>
      </div>
      ${result.notice ? `<div class="notice">${esc(result.notice)}</div>` : ''}
      <div id="player-slot"></div>
      <div class="tabs" id="result-tabs">${tabs.map(([k, label]) => `<button class="tab ${k === state.tab ? 'active' : ''}" data-tab="${k}">${label}</button>`).join('')}</div>
      <div id="tab-body"></div>`;

    $('#back-pl') && ($('#back-pl').onclick = () => { const p = state.parentPlaylist; state.parentPlaylist = null; showResult(p); });
    $('#thumb') && hasVideo(result) && ($('#thumb').onclick = () => togglePlayer(true));
    $$('#result-tabs .tab').forEach(t => t.onclick = () => { state.tab = t.dataset.tab; $$('#result-tabs .tab').forEach(x => x.classList.toggle('active', x === t)); renderTab(); });
    $$('.actions [data-act]').forEach(b => b.onclick = () => resultAction(b.dataset.act));
    renderTab();
    out.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function tsChip(start, r = state.current) {
    if (start === null || start === undefined) return '';
    if (hasVideo(r)) return `<a class="ts" data-seek="${start}" title="Jump to ${fmtTime(start)}">▶ ${fmtTime(start)}</a>`;
    return `<span class="ts static">${fmtTime(start)}</span>`;
  }
  function bindSeeks(root) {
    $$('[data-seek]', root).forEach(el => el.onclick = e => { e.preventDefault(); seek(parseFloat(el.dataset.seek), el); });
  }
  function card(icon, title, body, extraHead = '') {
    return `<div class="out-card"><div class="card-head"><span class="card-head-icon">${icon}</span><span class="card-head-title">${title}</span><span class="spacer"></span>${extraHead}</div><div class="card-body">${body}</div></div>`;
  }

  function renderTab() {
    const r = state.current;
    const body = $('#tab-body');
    const fn = {
      notes: renderNotes, chapters: renderChapters, flashcards: renderFlashcards, quiz: renderQuiz,
      mindmap: renderMindmap, chat: renderChat, transcript: renderTranscript,
    }[state.tab] || renderNotes;
    fn(r, body);
    bindSeeks(body);
  }

  function notesHTML(r) {
    const notes = (r.notes || []).map(n => `<div class="note-row"><span class="bull">◆</span><span>${tsChip(n.start, r)}${inline(n.text)}</span></div>`).join('');
    const kps = (r.key_points || []).map(n => `<div class="kp-row"><span class="kp-icon">◈</span><span>${tsChip(n.start, r)}${inline(n.text)}</span></div>`).join('');
    const tags = (r.keywords || []).map(k => `<span class="tag">${esc(k)}</span>`).join('');
    const qs = (r.questions || []).map((q, i) => `<div class="q-row"><span class="q-num">${String(i + 1).padStart(2, '0')}.</span><span>${inline(q)}</span></div>`).join('');
    return `<div class="output-cards">
      ${card('🗒️', 'Summary', `<div class="summary-body"><p>${inline(r.summary || '')}</p></div>`)}
      ${notes ? card('📜', 'Notes', notes) : ''}
      ${kps || tags ? card('🔑', 'Key Points', kps + (tags ? `<div class="concepts-block"><p class="concepts-label">Key Concepts</p><div class="tag-list">${tags}</div></div>` : '')) : ''}
      ${qs ? card('🕯️', 'Questions to Consider', qs) : ''}
    </div>`;
  }
  function renderNotes(r, el) { el.innerHTML = notesHTML(r); }

  function renderChapters(r, el) {
    el.innerHTML = card('🧭', 'Chapters', (r.chapters || []).map((c, i) => `
      <div class="chapter">
        <div class="chapter-title"><span class="chapter-num">${['I','II','III','IV','V','VI','VII','VIII','IX','X','XI','XII'][i] || i + 1}.</span>${tsChip(c.start, r)}${esc(c.title)}</div>
        <div>${inline(c.summary)}</div>
      </div>`).join(''));
  }

  /* Flashcards */
  function renderFlashcards(r, el) {
    let cards = [...(r.flashcards || [])];
    const draw = () => {
      el.innerHTML = `<div class="fc-toolbar">
          <button class="icon-btn" id="fc-shuffle">⤮ Shuffle</button>
          <button class="icon-btn" id="fc-flip">↻ Flip all</button>
          <button class="icon-btn" id="fc-csv" title="Import into Anki or Quizlet">⬇ Export (Anki/Quizlet)</button>
          <span class="hint" style="margin:0">Click a card to flip it.</span>
        </div>
        <div class="fc-grid">${cards.map(c => `
          <div class="fc"><div class="fc-inner">
            <div class="fc-face fc-front"><span class="fc-tag">Q</span>${inline(c.front)}${c.start != null ? `<div style="margin-top:.6rem">${tsChip(c.start, r)}</div>` : ''}</div>
            <div class="fc-face fc-back"><span class="fc-tag">A</span>${inline(c.back)}</div>
          </div></div>`).join('')}</div>`;
      $$('.fc', el).forEach(c => c.onclick = e => { if (!e.target.closest('[data-seek]')) c.classList.toggle('flipped'); });
      $('#fc-shuffle').onclick = () => { cards.sort(() => Math.random() - 0.5); draw(); bindSeeks(el); };
      $('#fc-flip').onclick = () => { const any = $$('.fc', el).some(c => !c.classList.contains('flipped')); $$('.fc', el).forEach(c => c.classList.toggle('flipped', any)); };
      $('#fc-csv').onclick = () => download(safeName(r.title) + ' flashcards.txt', cards.map(c => `${c.front.replace(/\t|\n/g, ' ')}\t${c.back.replace(/\t|\n/g, ' ')}`).join('\n'));
    };
    draw();
  }

  /* Quiz */
  function renderQuiz(r, el) {
    const qs = r.quiz || [];
    let i = 0, score = 0, answered = false;
    const draw = () => {
      if (i >= qs.length) {
        const pct = Math.round(score / qs.length * 100);
        el.innerHTML = card('✎', 'Quiz', `<div class="quiz-score"><div class="big">${score} / ${qs.length}</div>
          <p>${pct >= 80 ? 'Splendid scholarship! 🎓' : pct >= 50 ? 'A solid effort — review the cards and try again.' : 'Time to revisit the notes, then have another go.'}</p>
          <div class="quiz-nav" style="justify-content:center"><button class="icon-btn active" id="qz-retry">↻ Try again</button></div></div>`);
        $('#qz-retry').onclick = () => { i = 0; score = 0; answered = false; draw(); };
        return;
      }
      const q = qs[i];
      answered = false;
      el.innerHTML = card('✎', 'Quiz', `
        <div class="quiz-progress">Question ${i + 1} of ${qs.length} · Score ${score}</div>
        <div class="quiz-q">${inline(q.question)}</div>
        <div class="quiz-opts">${q.options.map((o, k) => `<button class="quiz-opt" data-k="${k}">${String.fromCharCode(65 + k)}. ${inline(o)}</button>`).join('')}</div>
        <div id="qz-after"></div>`);
      $$('.quiz-opt', el).forEach(b => b.onclick = () => {
        if (answered) return;
        answered = true;
        const k = +b.dataset.k;
        if (k === q.answer) score++;
        $$('.quiz-opt', el).forEach(x => { x.disabled = true; if (+x.dataset.k === q.answer) x.classList.add('correct'); });
        if (k !== q.answer) b.classList.add('wrong');
        $('#qz-after').innerHTML = `<div class="quiz-expl">${k === q.answer ? '✓ Correct. ' : '✕ Not quite. '}${inline(q.explanation || '')} ${tsChip(q.start, r)}</div>
          <div class="quiz-nav"><button class="icon-btn active" id="qz-next">${i + 1 < qs.length ? 'Next →' : 'See score'}</button></div>`;
        bindSeeks(el);
        $('#qz-next').onclick = () => { i++; draw(); };
      });
    };
    draw();
  }

  /* Mind map (radial SVG) */
  function mindmapSVG(mm) {
    const W = 960, H = 640, cx = W / 2, cy = H / 2;
    const branches = mm.branches || [];
    const n = Math.max(branches.length, 1);
    const RX = 250, RY = 205;
    let lines = '', nodes = '';
    const textW = (t, size) => t.length * size * 0.55;
    const wrap = (t, max = 22) => {
      const words = String(t).split(/\s+/), out = [''];
      words.forEach(w => { if ((out[out.length - 1] + ' ' + w).trim().length > max) out.push(w); else out[out.length - 1] = (out[out.length - 1] + ' ' + w).trim(); });
      return out.filter(Boolean).slice(0, 3);
    };
    branches.forEach((b, i) => {
      // Start a little off-vertical so no branch sits exactly above/below the centre.
      const ang = -Math.PI / 2 + Math.PI / n / 2 + (i / n) * Math.PI * 2;
      const bx = cx + Math.cos(ang) * RX, by = cy + Math.sin(ang) * RY;
      const right = Math.cos(ang) >= 0;
      lines += `<path class="mm-line" stroke-width="2" d="M${cx},${cy} C${(cx + bx) / 2},${cy} ${(cx + bx) / 2},${by} ${bx},${by}"/>`;
      const label = wrap(b.label, 18);
      const w = Math.max(...label.map(l => textW(l, 13))) + 24, h = 16 * label.length + 12;
      // Sub-topics stack vertically on the outer side of their branch.
      const kids = b.children || [];
      kids.forEach((c, j) => {
        const lx = bx + (right ? 1 : -1) * (w / 2 + 46);
        const ly = by + (j - (kids.length - 1) / 2) * 24;
        const ex = bx + (right ? 1 : -1) * (w / 2);
        lines += `<path class="mm-line" stroke-width="1" d="M${ex},${by} C${(ex + lx) / 2},${by} ${(ex + lx) / 2},${ly} ${lx},${ly}"/>`;
        nodes += `<circle class="mm-leaf-dot" cx="${lx}" cy="${ly}" r="3.5"/>
          <text class="mm-leaf-text" x="${lx + (right ? 8 : -8)}" y="${ly + 4}" text-anchor="${right ? 'start' : 'end'}">${esc(String(c).slice(0, 30))}</text>`;
      });
      nodes += `<rect class="mm-branch" x="${bx - w / 2}" y="${by - h / 2}" width="${w}" height="${h}" rx="4"/>` +
        label.map((l, k) => `<text class="mm-branch-text" x="${bx}" y="${by - h / 2 + 20 + k * 16}" text-anchor="middle">${esc(l)}</text>`).join('');
    });
    const cl = wrap(mm.center || 'Topic', 20);
    const cw = Math.max(...cl.map(l => textW(l, 13))) + 36, ch = 18 * cl.length + 18;
    nodes += `<rect class="mm-center" x="${cx - cw / 2}" y="${cy - ch / 2}" width="${cw}" height="${ch}" rx="6"/>` +
      cl.map((l, k) => `<text class="mm-center-text" x="${cx}" y="${cy - ch / 2 + 23 + k * 18}" text-anchor="middle">${esc(l.toUpperCase())}</text>`).join('');
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Mind map">${lines}${nodes}</svg>`;
  }
  function renderMindmap(r, el) {
    el.innerHTML = card('🕸', 'Mind Map', `<div class="mindmap-wrap" id="mm">${mindmapSVG(r.mindmap)}</div>`,
      '<button class="icon-btn mini" id="mm-dl">⬇ SVG</button>');
    $('#mm-dl').onclick = () => {
      const svg = $('#mm svg').cloneNode(true);
      const cs = getComputedStyle(document.documentElement);
      const v = n => cs.getPropertyValue(n).trim();
      svg.insertAdjacentHTML('afterbegin', `<style>
        .mm-line{stroke:${v('--border-mid')};fill:none}.mm-center{fill:${v('--ink')}}.mm-center-text{fill:${v('--cream')};font:13px serif;letter-spacing:.06em}
        .mm-branch{fill:${v('--parchment-2')};stroke:${v('--gold')};stroke-width:1.3}.mm-branch-text{fill:${v('--ink')};font:600 13px serif}
        .mm-leaf-text{fill:${v('--ink-light')};font:12.5px serif}.mm-leaf-dot{fill:${v('--gold')}}</style>
        <rect width="100%" height="100%" fill="${v('--cream')}"/>`);
      download(safeName(r.title) + ' mind map.svg', svg.outerHTML, 'image/svg+xml');
    };
  }

  /* Chat */
  function mdLite(s, r) {
    const blocks = esc(s).split(/\n{2,}/);
    const html = blocks.map(b => {
      const lines = b.split('\n');
      if (lines.every(l => /^\s*[-*•]\s+/.test(l))) return '<ul>' + lines.map(l => `<li>${l.replace(/^\s*[-*•]\s+/, '')}</li>`).join('') + '</ul>';
      return '<p>' + lines.map(l => /^\s*[-*•]\s+/.test(l) ? '• ' + l.replace(/^\s*[-*•]\s+/, '') : l).join('<br>') + '</p>';
    }).join('');
    return html
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*<]+?)\*/g, '$1<em>$2</em>')
      .replace(/\[(\d{1,2}:\d{2}(?::\d{2})?)\]/g, (m, t) => hasVideo(r) ? `<a class="ts" data-seek="${parseTime(t)}">▶ ${t}</a>` : `<span class="ts static">${t}</span>`);
  }
  function renderChat(r, el) {
    r.chat = r.chat || [];
    const aiOn = state.ai.available;
    const suggestions = [
      'What is the main point?', 'Explain this like I\'m 12', 'What are the key terms I should know?',
      ...(r.keywords || []).slice(0, 2).map(k => `What does it say about ${k}?`),
    ];
    el.innerHTML = card('🕯', 'Ask the Tutor', `
      ${!aiOn ? '<p class="hint" style="margin-top:0">AI mode is off, so answers show the most relevant passages. Set up AI ✦ for written answers.</p>' : ''}
      <div class="chat-suggest">${suggestions.map(s => `<button class="icon-btn" data-q="${esc(s)}">${esc(s)}</button>`).join('')}</div>
      <div class="chat-log" id="chat-log">${r.chat.map(m => `<div class="msg ${m.role}">${m.role === 'user' ? esc(m.content) : mdLite(m.content, r)}</div>`).join('') || '<div class="empty">Ask anything about this material.</div>'}</div>
      <div class="chat-row">
        <input class="url-input" id="chat-input" placeholder="Ask a question…" autocomplete="off" />
        <button class="gen-btn" id="chat-send">Ask</button>
      </div>`, r.chat.length ? '<button class="icon-btn mini" id="chat-clear">Clear</button>' : '');
    const log = $('#chat-log');
    log.scrollTop = log.scrollHeight;
    const send = async (q) => {
      q = (q || $('#chat-input').value).trim();
      if (!q) return;
      $('#chat-input').value = '';
      const history = r.chat.slice(-10);
      r.chat.push({ role: 'user', content: q });
      if (log.querySelector('.empty')) log.innerHTML = '';
      log.insertAdjacentHTML('beforeend', `<div class="msg user">${esc(q)}</div><div class="msg assistant" id="pending"><em>Thinking…</em></div>`);
      log.scrollTop = log.scrollHeight;
      $('#chat-send').disabled = true;
      try {
        const res = await apiJSON('/api/chat', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ doc_id: r.doc_id, question: q, history, mode: aiOn ? 'ai' : 'classic' }),
        });
        const text = (res.notice ? `*${res.notice}*\n\n` : '') + res.answer;
        r.chat.push({ role: 'assistant', content: text });
        $('#pending').outerHTML = `<div class="msg assistant">${mdLite(text, r)}</div>`;
        libraryUpdate(r);
      } catch (e) {
        r.chat.pop();
        $('#pending').outerHTML = `<div class="msg assistant err-card" style="padding:.6rem 1rem">${esc(e.message)}</div>`;
      } finally {
        $('#chat-send') && ($('#chat-send').disabled = false);
        bindSeeks(log);
        log.scrollTop = log.scrollHeight;
      }
    };
    $('#chat-send').onclick = () => send();
    $('#chat-input').onkeydown = e => { if (e.key === 'Enter') send(); };
    $$('[data-q]', el).forEach(b => b.onclick = () => send(b.dataset.q));
    $('#chat-clear') && ($('#chat-clear').onclick = () => { r.chat = []; libraryUpdate(r); renderTab(); });
  }

  /* Transcript */
  function renderTranscript(r, el) {
    el.innerHTML = card('📃', 'Transcript', `
      <input type="search" class="text-input tr-search" id="tr-search" placeholder="Search the transcript…" />
      <div class="tr-list" id="tr-list"></div>`, '<button class="icon-btn mini" id="tr-dl">⬇ .txt</button>');
    const list = $('#tr-list');
    const draw = (q) => {
      const re = q ? new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi') : null;
      const rows = r.transcript.filter(s => !re || re.test(s.text)).slice(0, 3000);
      list.innerHTML = rows.map(s => {
        let t = esc(s.text);
        if (q) t = t.replace(new RegExp(esc(q).replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi'), m => `<mark>${m}</mark>`);
        return `<div class="tr-line">${tsChip(s.start, r)}<span>${t}</span></div>`;
      }).join('') || '<div class="empty">No matches.</div>';
      bindSeeks(list);
    };
    draw('');
    $('#tr-search').oninput = debounce(e => draw(e.target.value.trim()), 200);
    $('#tr-dl').onclick = () => download(safeName(r.title) + ' transcript.txt', r.transcript.map(s => `[${fmtTime(s.start)}] ${s.text}`).join('\n'));
  }

  /* Playlist view */
  function renderPlaylist(pl, out) {
    const tags = (pl.keywords || []).map(k => `<span class="tag">${esc(k)}</span>`).join('');
    out.innerHTML = `
      <div class="result-head">
        ${pl.source.thumbnail ? `<img class="result-thumb" src="${esc(pl.source.thumbnail)}" alt="">` : ''}
        <div style="flex:1">
          <h2 class="result-title">${esc(pl.title)}</h2>
          <div class="badges"><span class="badge">Playlist</span><span class="badge">${pl.videos.length} videos</span>
            ${pl.mode === 'ai' ? '<span class="badge ai">AI ✦</span>' : '<span class="badge">Classic</span>'}</div>
          <div class="actions">
            <button class="icon-btn" data-act="copy">⧉ Copy</button>
            <button class="icon-btn" data-act="md">⬇ .md</button>
            <button class="icon-btn" data-act="txt">⬇ .txt</button>
            <button class="icon-btn" data-act="pdf">⎙ PDF</button>
            <button class="icon-btn" data-act="save">★ Save to notebook</button>
          </div>
        </div>
      </div>
      <div class="output-cards" style="margin-bottom:1.6rem">
        ${card('🗺', 'Study Guide Overview', `<div class="summary-body"><p>${inline(pl.summary)}</p></div>` +
          (tags ? `<div class="concepts-block"><p class="concepts-label">Themes</p><div class="tag-list">${tags}</div></div>` : ''))}
        ${pl.errors && pl.errors.length ? card('⚠', 'Skipped Videos', pl.errors.map(e => `<div class="q-row"><span>${esc(e.title)} — <em>${esc(e.error)}</em></span></div>`).join('')) : ''}
      </div>
      ${pl.videos.map((v, i) => `
        <details class="pl-video">
          <summary><span class="pl-num">${i + 1}.</span><img src="${esc(v.source.thumbnail)}" alt="">
            <span style="flex:1"><span class="preview-title">${esc(v.title)}</span><br><span class="preview-author">${fmtTime(v.duration)}</span></span></summary>
          <div class="pl-body">
            <p style="margin-bottom:.8rem"><button class="icon-btn" data-open="${i}">Open full view (video, chapters, quiz, chat) →</button></p>
            ${notesHTML(v)}
          </div>
        </details>`).join('')}`;
    $$('[data-open]', out).forEach(b => b.onclick = () => { state.parentPlaylist = pl; showResult(pl.videos[+b.dataset.open]); });
    $$('.actions [data-act]', out).forEach(b => b.onclick = () => resultAction(b.dataset.act));
    $$('.pl-video [data-seek]', out).forEach(el => el.onclick = e => {
      e.preventDefault();
      const idx = $$('.pl-video', out).indexOf(el.closest('.pl-video'));
      state.parentPlaylist = pl;
      showResult(pl.videos[idx]);
      setTimeout(() => seek(parseFloat(el.dataset.seek)), 50);
    });
    state.current = pl;
    out.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  /* ═══════════════ Caption card (shown instead of an embedded player) ═══════════════ */
  // Shows the video's title and the caption spoken at a moment, with a link to watch it on YouTube.
  function captionIndex(r, t) {
    const tr = r.transcript || [];
    let i = 0;
    while (i + 1 < tr.length && tr[i + 1].start <= t + 0.01) i++;
    return i;
  }
  function renderCaptionCard(t, fallbackText) {
    const slot = $('#player-slot');
    const r = state.current;
    if (!slot || !hasVideo(r)) return;
    const tr = r.transcript || [];
    let lines = '', at = t || 0;
    if (tr.length) {
      const i = captionIndex(r, at);
      at = tr[i].start;
      const line = (k, cls) => tr[k] ? `<p class="${cls}" data-cc="${k}">${esc(tr[k].text)}</p>` : '';
      lines = line(i - 1, 'cc-side') + line(i, 'cc-now') + line(i + 1, 'cc-side');
      state.player = { index: i };
    } else {
      lines = `<p class="cc-now">${esc(fallbackText || "The captions aren't stored with this saved note.")}</p>`;
      state.player = { index: -1 };
    }
    const src = r.source || {};
    const yt = `https://www.youtube.com/watch?v=${encodeURIComponent(src.video_id)}&t=${Math.floor(at)}s`;
    slot.innerHTML = `<div class="caption-card">
        <div class="cc-head">
          <div style="min-width:0"><div class="cc-title">${esc(r.title || 'YouTube video')}</div>
            ${src.author ? `<div class="cc-author">${esc(src.author)}</div>` : ''}</div>
          <button class="icon-btn" data-cc-act="close" title="Close">✕</button>
        </div>
        <div class="cc-time">▶ ${fmtTime(at)}</div>
        <div class="cc-lines">${lines}</div>
        <div class="cc-nav">
          ${tr.length ? '<button class="icon-btn" data-cc-act="prev">‹ Previous</button><button class="icon-btn" data-cc-act="next">Next ›</button>' : ''}
          <a class="icon-btn" href="${esc(yt)}" target="_blank" rel="noopener">Watch on YouTube at ${fmtTime(at)} ↗</a>
        </div>
      </div>`;
    $$('[data-cc-act]', slot).forEach(btn => btn.onclick = () => {
      const act = btn.dataset.ccAct;
      if (act === 'close') { slot.innerHTML = ''; state.player = null; return; }
      const k = state.player.index + (act === 'next' ? 1 : -1);
      if (tr[k]) renderCaptionCard(tr[k].start);
    });
    $$('[data-cc]', slot).forEach(el => el.onclick = () => renderCaptionCard(tr[+el.dataset.cc].start));
  }
  function togglePlayer(forceOpen) {
    const slot = $('#player-slot');
    if (!slot || !hasVideo(state.current)) return;
    if (slot.innerHTML && !forceOpen) { slot.innerHTML = ''; state.player = null; return; }
    if (!slot.innerHTML) renderCaptionCard(0);
  }
  function seek(t, el) {
    if (!hasVideo(state.current)) return;
    const box = el && el.closest('li, p, .card, div');
    renderCaptionCard(t, box ? box.textContent.trim() : '');
    $('#player-slot').scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  /* ═══════════════ Export ═══════════════ */
  function toMarkdown(r, level = 1) {
    const h = n => '#'.repeat(level + n - 1) + ' ';
    const t = s => (s != null && hasVideo(r)) ? `[${fmtTime(s)}](https://www.youtube.com/watch?v=${r.source.video_id}&t=${Math.floor(s)}s) ` : (s != null ? `[${fmtTime(s)}] ` : '');
    if (r.kind === 'playlist') {
      let md = `${h(1)}${r.title}\n\n${r.source.url}\n\n${h(2)}Overview\n\n${r.summary}\n\n`;
      if (r.keywords && r.keywords.length) md += `**Themes:** ${r.keywords.join(', ')}\n\n`;
      r.videos.forEach((v, i) => { md += toMarkdown({ ...v, title: `${i + 1}. ${v.title}` }, level + 1) + '\n'; });
      return md;
    }
    let md = `${h(1)}${r.title}\n\n`;
    if (r.source && r.source.url) md += `${r.source.url}\n\n`;
    md += `${h(2)}Summary\n\n${r.summary}\n\n`;
    if (r.notes && r.notes.length) md += `${h(2)}Notes\n\n${r.notes.map(n => `- ${t(n.start)}${n.text}`).join('\n')}\n\n`;
    if (r.key_points && r.key_points.length) md += `${h(2)}Key Points\n\n${r.key_points.map(n => `- ${t(n.start)}${n.text}`).join('\n')}\n\n`;
    if (r.keywords && r.keywords.length) md += `**Key concepts:** ${r.keywords.join(', ')}\n\n`;
    if (r.chapters && r.chapters.length) md += `${h(2)}Chapters\n\n${r.chapters.map(c => `- ${t(c.start)}**${c.title}** — ${c.summary}`).join('\n')}\n\n`;
    if (r.questions && r.questions.length) md += `${h(2)}Questions to Consider\n\n${r.questions.map((q, i) => `${i + 1}. ${q}`).join('\n')}\n\n`;
    if (r.flashcards && r.flashcards.length) md += `${h(2)}Flashcards\n\n${r.flashcards.map(c => `- **Q:** ${c.front}\n  **A:** ${c.back}`).join('\n')}\n\n`;
    if (r.quiz && r.quiz.length) md += `${h(2)}Quiz\n\n${r.quiz.map((q, i) => `${i + 1}. ${q.question}\n${q.options.map((o, k) => `   ${String.fromCharCode(65 + k)}. ${o}`).join('\n')}\n   *Answer: ${String.fromCharCode(65 + q.answer)}*`).join('\n')}\n\n`;
    return md;
  }
  function toPlain(r) {
    return toMarkdown(r).replace(/\[([^\]]+)\]\([^)]+\)/g, '[$1]').replace(/\*\*/g, '').replace(/^#+\s*/gm, '').replace(/^\s*\*([^*]+)\*$/gm, '$1');
  }
  function printPDF(r) {
    const md = toMarkdown(r);
    const html = esc(md).split('\n').map(line => {
      let m;
      if ((m = line.match(/^(#{1,4}) (.*)$/))) return `<h${Math.min(m[1].length, 3)}>${m[2]}</h${Math.min(m[1].length, 3)}>`;
      if ((m = line.match(/^\s*- (.*)$/))) return `<li>${m[1]}</li>`;
      if ((m = line.match(/^\s*(\d+|[A-D])\. (.*)$/))) return `<p style="margin-left:${/^\s+/.test(line) ? '18pt' : '0'}">${m[1]}. ${m[2]}</p>`;
      return line.trim() ? `<p>${line}</p>` : '';
    }).join('\n')
      .replace(/\[([^\]]+)\]\(([^)]+)\)/g, '[$1]')
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/\*(.+?)\*/g, '<em>$1</em>')
      .replace(/(<li>[\s\S]*?<\/li>\n?)+/g, m => `<ul>${m}</ul>`);
    $('#print-view').innerHTML = html;
    window.print();
  }
  async function resultAction(act) {
    const r = state.current;
    if (!r) return;
    if (act === 'video') return togglePlayer(false);
    if (act === 'copy') {
      try { await navigator.clipboard.writeText(toMarkdown(r)); toast('Copied to clipboard.'); }
      catch { toast('Your browser blocked clipboard access.'); }
    }
    if (act === 'md') download(safeName(r.title) + '.md', toMarkdown(r), 'text/markdown');
    if (act === 'txt') download(safeName(r.title) + '.txt', toPlain(r));
    if (act === 'pdf') printPDF(r);
    if (act === 'save') saveToNotebook(r);
  }

  /* ═══════════════ Library (localStorage) ═══════════════ */
  // entry: {id, title, kind, thumb, created, folder, tags[], result}
  const RECENT_LIMIT = 40;
  function library() { return LS.get('library', []); }
  function folders() { return LS.get('folders', ['Favourites']); }
  function storeLibrary(items) {
    for (;;) {
      try { LS.set('library', items); return; }
      catch {
        // Storage full: drop the oldest entry that isn't in a notebook.
        const idx = items.map(e => !e.folder).lastIndexOf(true);
        if (idx < 0) { toast('Your browser storage is full. Delete some saved notes.'); return; }
        items.splice(idx, 1);
      }
    }
  }
  function slimResult(r) {
    // Transcripts can be large; the server can rebuild them, so don't keep them in the browser.
    const copy = JSON.parse(JSON.stringify(r));
    delete copy.transcript;
    if (copy.videos) copy.videos.forEach(v => delete v.transcript);
    return copy;
  }
  function libraryAdd(r) {
    let items = library();
    const existing = items.find(e => e.id === r.id);
    const entry = {
      id: r.id, title: r.title, kind: r.kind, thumb: (r.source && r.source.thumbnail) || '', created: r.created || Date.now() / 1000,
      folder: existing ? existing.folder : null, tags: existing ? existing.tags : [], result: slimResult(r),
    };
    if (existing && existing.result && existing.result.chat) entry.result.chat = existing.result.chat;
    items = [entry, ...items.filter(e => e.id !== r.id)];
    let unsorted = 0;
    items = items.filter(e => e.folder || ++unsorted <= RECENT_LIMIT);
    storeLibrary(items);
    renderLibrary();
  }
  function libraryUpdate(r) {
    const items = library();
    const e = items.find(x => x.id === r.id);
    if (!e) return;
    const transcript = r.transcript;
    e.result = slimResult(r);
    r.transcript = transcript;
    storeLibrary(items);
  }
  function saveToNotebook(r) {
    const fs = folders();
    const name = prompt(`Save to which notebook?\nExisting: ${fs.join(', ')}`, fs[0] || 'Favourites');
    if (!name || !name.trim()) return;
    const folder = name.trim().slice(0, 40);
    if (!fs.includes(folder)) LS.set('folders', [...fs, folder]);
    libraryAdd(r);
    const items = library();
    const e = items.find(x => x.id === r.id);
    if (e) { e.folder = folder; storeLibrary(items); }
    renderLibrary();
    toast(`Saved to “${folder}”.`);
  }
  function openLibrary(open) {
    $('#library').classList.toggle('open', open);
    $('#backdrop').classList.toggle('open', open || $('#settings').classList.contains('open'));
    if (open) { renderLibrary(); $('#lib-search').focus(); }
  }
  function renderLibrary() {
    const sel = $('#lib-folder');
    const current = sel.value || 'all';
    const fs = folders();
    sel.innerHTML = `<option value="all">All notes</option><option value="recent">Recent (unsorted)</option>` +
      fs.map(f => `<option value="f:${esc(f)}">📓 ${esc(f)}</option>`).join('');
    sel.value = [...sel.options].some(o => o.value === current) ? current : 'all';

    const q = $('#lib-search').value.trim().toLowerCase();
    const items = library().filter(e => {
      if (sel.value === 'recent' && e.folder) return false;
      if (sel.value.startsWith('f:') && e.folder !== sel.value.slice(2)) return false;
      if (!q) return true;
      const hay = [e.title, (e.tags || []).join(' '), e.result && e.result.summary, e.result && (e.result.keywords || []).join(' ')].join(' ').toLowerCase();
      return hay.includes(q);
    });
    const list = $('#lib-list');
    if (!items.length) { list.innerHTML = `<div class="empty">${q ? 'Nothing matches your search.' : 'Notes you make will appear here.'}</div>`; return; }
    list.innerHTML = items.map(e => `
      <div class="lib-item" data-id="${esc(e.id)}">
        ${e.thumb ? `<img src="${esc(e.thumb)}" alt="">` : `<div class="lib-ph">${e.kind === 'text' ? '📄' : '❧'}</div>`}
        <div class="lib-main">
          <div class="lib-title" data-act="open">${esc(e.title)}</div>
          <div class="lib-meta">${fmtDate(e.created)} · ${e.kind === 'playlist' ? 'Playlist' : e.kind === 'text' ? 'Text' : 'Video'}${e.folder ? ' · 📓 ' + esc(e.folder) : ''}</div>
          ${(e.tags || []).length ? `<div class="tag-list" style="margin-bottom:.3rem">${e.tags.map(t => `<span class="tag small">#${esc(t)}</span>`).join('')}</div>` : ''}
          <div class="lib-actions">
            <button data-act="open">Open</button>
            <button data-act="tags">Tags</button>
            <select data-act="move"><option value="">Move to…</option><option value="__none">— Unsorted</option>${fs.map(f => `<option value="${esc(f)}">${esc(f)}</option>`).join('')}</select>
            <button data-act="delete">Delete</button>
          </div>
        </div>
      </div>`).join('');
    $$('.lib-item', list).forEach(row => {
      const id = row.dataset.id;
      $$('[data-act="open"]', row).forEach(b => b.onclick = () => {
        const e = library().find(x => x.id === id);
        if (!e) return;
        state.parentPlaylist = null;
        showResult(e.result);
        openLibrary(false);
      });
      $('[data-act="tags"]', row).onclick = () => {
        const items = library(); const e = items.find(x => x.id === id);
        const v = prompt('Tags (comma separated):', (e.tags || []).join(', '));
        if (v === null) return;
        e.tags = v.split(',').map(t => t.trim().replace(/^#/, '')).filter(Boolean).slice(0, 12);
        storeLibrary(items); renderLibrary();
      };
      $('[data-act="move"]', row).onchange = ev => {
        const items = library(); const e = items.find(x => x.id === id);
        e.folder = ev.target.value === '__none' ? null : ev.target.value;
        storeLibrary(items); renderLibrary();
      };
      $('[data-act="delete"]', row).onclick = () => {
        if (!confirm('Delete these notes from your library?')) return;
        storeLibrary(library().filter(x => x.id !== id)); renderLibrary();
      };
    });
  }

  /* ═══════════════ Settings ═══════════════ */
  function openSettings(open) {
    $('#settings').classList.toggle('open', open);
    $('#backdrop').classList.toggle('open', open || $('#library').classList.contains('open'));
    if (open) {
      $('#set-api').value = LS.get('api', '');
      $('#set-status').textContent = state.ai.available ? `Connected. AI ✦ is on (${state.ai.model}).` : (state.connected ? 'Connected. AI ✦ is off.' : 'Not connected to a server.');
    }
  }
  async function checkStatus() {
    try {
      const st = await apiJSON('/api/status');
      state.connected = true;
      state.ai = st.ai;
      if (st.write_in) fillWriteIn(st.write_in);
      if (st.limits) $('#playlist-hint').textContent = `Every video gets its own notes (up to ${st.limits.playlist_max_videos} videos), plus one overview for the whole playlist.`;
    } catch {
      state.connected = false;
      state.ai = { available: false, reason: "can't reach the server" };
    }
    renderAiHint();
  }

  /* ═══════════════ Wire up ═══════════════ */
  function init() {
    setTheme(document.documentElement.getAttribute('data-theme') === 'dark');
    setSegment('length-seg', state.length);
    setSegment('mode-seg', state.mode);

    $('#enter-btn').onclick = enterApp;
    $('#logo').onclick = goLanding;
    $('#theme-btn').onclick = () => setTheme(document.documentElement.getAttribute('data-theme') !== 'dark');
    $('#library-btn').onclick = () => openLibrary(true);
    $('#library-close').onclick = () => openLibrary(false);
    $('#settings-btn').onclick = () => openSettings(true);
    $('#set-cancel').onclick = () => openSettings(false);
    $('#backdrop').onclick = () => { openLibrary(false); openSettings(false); };
    $('#set-save').onclick = async () => {
      LS.set('api', $('#set-api').value.trim());
      await checkStatus();
      openSettings(false);
      toast(state.connected ? 'Connected to the server.' : "Couldn't reach that server.");
    };
    $('#set-clear').onclick = () => {
      if (!confirm('Delete every saved note and notebook from this browser?')) return;
      LS.set('library', []); LS.set('folders', ['Favourites']); renderLibrary(); toast('Library cleared.');
    };
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape') { openLibrary(false); openSettings(false); }
    });

    $$('#source-tabs .tab').forEach(t => t.onclick = () => setSource(t.dataset.source));
    $$('#length-seg button').forEach(b => b.onclick = () => { state.length = b.dataset.value; LS.set('length', state.length); setSegment('length-seg', state.length); });
    $$('#mode-seg button').forEach(b => b.onclick = () => setMode(b.dataset.value));
    $('#gen-btn').onclick = generate;
    $('#url-input').addEventListener('input', loadPreview);
    $('#url-input').addEventListener('keydown', e => { if (e.key === 'Enter') generate(); });
    $('#playlist-input').addEventListener('keydown', e => { if (e.key === 'Enter') generate(); });
    $('#text-input').addEventListener('keydown', e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) generate(); });

    const dz = $('#dropzone'), fi = $('#file-input');
    dz.onclick = () => fi.click();
    dz.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') fi.click(); };
    fi.onchange = () => handleFile(fi.files[0]);
    ['dragenter', 'dragover'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.add('drag'); }));
    ['dragleave', 'drop'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.remove('drag'); }));
    dz.addEventListener('drop', e => handleFile(e.dataTransfer.files[0]));
    $('#lib-search').oninput = debounce(renderLibrary, 150);
    $('#lib-folder').onchange = renderLibrary;
    $('#lib-new-folder').onclick = () => {
      const name = prompt('Name your new notebook:');
      if (!name || !name.trim()) return;
      const fs = folders();
      if (!fs.includes(name.trim())) LS.set('folders', [...fs, name.trim().slice(0, 40)]);
      renderLibrary();
      $('#lib-folder').value = 'f:' + name.trim().slice(0, 40);
      renderLibrary();
    };

    // Deep link from the browser extension: ?url=<youtube link>&go=1
    const params = new URLSearchParams(location.search);
    const linkUrl = params.get('url') || params.get('v');
    if (linkUrl && params.get('captions')) state.captions = { video: videoIdOf(linkUrl), token: params.get('captions') };
    checkStatus().then(() => {
      if (linkUrl) {
        showAppInstantly();
        if (isPlaylistUrl(linkUrl)) { setSource('playlist'); $('#playlist-input').value = linkUrl; }
        else { setSource('youtube'); $('#url-input').value = linkUrl; loadPreview(); }
        if (params.get('go') !== '0') generate();
      }
    });
  }

  init();
})();
