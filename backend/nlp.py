"""Classic (offline) note engine: TF-IDF + LexRank + simple topic segmentation.

Works on "units": short passages with an optional start time in seconds.
"""
from __future__ import annotations

import bisect
import html
import math
import re
from dataclasses import dataclass

import numpy as np

LENGTHS = {
    #            notes, key pts, summary sents, flashcards, questions
    "short":    (6, 4, 3, 6, 5),
    "medium":   (10, 6, 4, 10, 7),
    "detailed": (16, 9, 6, 15, 9),
}

NLTK_LANGS = {
    "en": "english", "es": "spanish", "fr": "french", "de": "german", "it": "italian",
    "pt": "portuguese", "nl": "dutch", "ru": "russian", "sv": "swedish", "no": "norwegian",
    "da": "danish", "fi": "finnish", "tr": "turkish", "hu": "hungarian", "ro": "romanian",
    "id": "indonesian", "ar": "arabic", "el": "greek", "sl": "slovene", "kk": "kazakh",
    "ne": "nepali", "az": "azerbaijani", "tg": "tajik",
}

# Spoken-language filler that TF-IDF otherwise loves.
SPOKEN_FILLER = {
    "gonna", "wanna", "gotta", "yeah", "yes", "okay", "ok", "um", "uh", "uhm", "like", "know",
    "really", "actually", "basically", "literally", "just", "thing", "things", "stuff", "kind",
    "sort", "lot", "lots", "got", "get", "gets", "getting", "say", "says", "said", "saying",
    "think", "way", "something", "anything", "everything", "mean", "means", "well", "also",
    "one", "would", "could", "should", "let", "see", "look", "looking", "make", "makes",
    "go", "goes", "going", "come", "comes", "coming", "take", "takes", "need", "want", "wants",
    "right", "maybe", "pretty", "much", "many", "even", "still", "guys", "guy", "today",
    "now", "here", "there", "able", "use", "used", "using", "good", "great", "little", "bit",
    "first", "second", "next", "back", "put", "time", "times", "people", "video", "talk",
    "talking", "doing", "done", "did", "does", "dont", "don", "didn", "isn", "aren", "won",
    "ll", "ve", "re", "hey", "oh", "wow", "hmm", "alright", "subscribe", "channel",
    "might", "may", "must", "perhaps", "probably", "quite", "rather", "sure", "certain", "specific",
    "particular", "whatever", "someone", "else", "every", "another", "others", "different", "same",
    "new", "big", "small", "ones", "hope", "remember", "imagine", "consider", "whole", "simply",
    "course", "instead", "yet", "though", "although", "around", "kinda", "sorta", "corresponds",
    "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "hundred", "thousand", "called",
}


def _norm(term: str) -> str:
    """Crude singular form for de-duplicating keywords (neurons -> neuron)."""
    return " ".join(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in term.lower().split())

_SOUND_TAG = re.compile(
    r"\[[^\]]{0,40}\]"
    r"|\((?:laughs?|laughter|laughing|applause|music|inaudible|crosstalk|cheering|silence|sighs?|chuckles?|coughs?|upbeat music|music playing)[^)]{0,20}\)"
    r"|[♪♫]+|>>",
    re.IGNORECASE,
)
_TOKEN_PATTERN = r"(?u)\b[^\W\d_][^\W\d_'’-]{2,}\b"


@dataclass
class Unit:
    text: str
    start: float | None = None


# ─────────────────────────────────────────────
# Language helpers
# ─────────────────────────────────────────────
def nltk_language(code: str) -> str:
    return NLTK_LANGS.get((code or "en").split("-")[0].lower(), "english")


def detect_language(text: str) -> str:
    """Rough language guess by counting common stopwords. Returns a 2-letter code."""
    try:
        from nltk.corpus import stopwords
    except Exception:  # noqa: BLE001
        return "en"
    words = re.findall(r"[^\W\d_]+", text[:20000].lower())
    if not words:
        return "en"
    best, best_hits = "en", 0
    for code, name in NLTK_LANGS.items():
        try:
            sw = set(stopwords.words(name))
        except Exception:  # noqa: BLE001
            continue
        hits = sum(1 for w in words if w in sw)
        if hits > best_hits:
            best, best_hits = code, hits
    return best


def stop_words(code: str) -> list[str]:
    words: set[str] = set()
    try:
        from nltk.corpus import stopwords

        words |= set(stopwords.words(nltk_language(code)))
    except Exception:  # noqa: BLE001
        from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS

        words |= set(ENGLISH_STOP_WORDS)
    if nltk_language(code) == "english":
        words |= SPOKEN_FILLER
    return sorted(words)


def _sent_tokenize(text: str, code: str) -> list[str]:
    try:
        from nltk.tokenize import sent_tokenize

        return sent_tokenize(text, language=nltk_language(code))
    except Exception:  # noqa: BLE001
        try:
            from nltk.tokenize import sent_tokenize

            return sent_tokenize(text)
        except Exception:  # noqa: BLE001
            return re.split(r"(?<=[.!?])\s+", text)


# ─────────────────────────────────────────────
# Cleaning
# ─────────────────────────────────────────────
def clean_fragment(text: str) -> str:
    text = html.unescape(text or "")
    text = _SOUND_TAG.sub(" ", text)
    # "end of sentence.Start of next" -> add the missing space (only after real punctuation,
    # so words like "iPhone" or "McDonald" are left alone).
    text = re.sub(r"([.!?])([A-Z])", r"\1 \2", text)
    return re.sub(r"\s+", " ", text).strip()


def _tidy_sentence(s: str, code: str) -> str:
    s = s.strip(" -–—")
    if not s:
        return s
    if nltk_language(code) == "english":
        s = re.sub(r"^(?:(?:so|and|now|well|okay|ok|alright|um|uh|yeah|of course|you know)[,.]?\s+)+", "", s, flags=re.I)
        s = re.sub(r"\bi\b", "I", s)
        s = re.sub(r"\bi'(m|ll|ve|d)\b", lambda m: "I'" + m.group(1), s)
        if not s:
            return s
    s = s[0].upper() + s[1:]  # only touch the first letter: keep NASA, Python, etc. intact
    if s[-1] not in ".!?…\"'”":
        s += "."
    return s


def _is_punctuated(text: str) -> bool:
    words = max(len(text.split()), 1)
    marks = len(re.findall(r"[.!?。！？](?:\s|$)", text))
    return marks / words > 1 / 45


def _split_long(text: str, start: float | None, max_words: int = 60) -> list[Unit]:
    words = text.split()
    if len(words) <= max_words:
        return [Unit(text, start)]
    out = []
    for i in range(0, len(words), 35):
        out.append(Unit(" ".join(words[i:i + 35]), start))
    return out


# ─────────────────────────────────────────────
# Building units
# ─────────────────────────────────────────────
def units_from_segments(segments: list[dict], code: str = "en") -> list[Unit]:
    cleaned = []
    for seg in segments:
        t = clean_fragment(seg.get("text", ""))
        if t:
            cleaned.append((t, float(seg.get("start", 0) or 0)))
    if not cleaned:
        return []

    joined_preview = " ".join(t for t, _ in cleaned)
    units: list[Unit] = []

    if _is_punctuated(joined_preview):
        # Real punctuation: split into sentences and map each back to its timestamp.
        char_starts, times, parts, pos = [], [], [], 0
        for t, st in cleaned:
            char_starts.append(pos)
            times.append(st)
            parts.append(t)
            pos += len(t) + 1
        joined = " ".join(parts)
        cursor = 0
        for sent in _sent_tokenize(joined, code):
            idx = joined.find(sent, cursor)
            if idx == -1:
                idx = cursor
            cursor = idx + len(sent)
            ts = times[max(bisect.bisect_right(char_starts, idx) - 1, 0)]
            for piece in _split_long(sent, ts):
                units.append(Unit(_tidy_sentence(piece.text, code), piece.start))
    else:
        # Auto-captions with no punctuation: group caption lines into ~20-word passages.
        buf, buf_start = [], None
        for t, st in cleaned:
            if buf_start is None:
                buf_start = st
            buf.append(t)
            if sum(len(b.split()) for b in buf) >= 20:
                units.append(Unit(_tidy_sentence(" ".join(buf), code), buf_start))
                buf, buf_start = [], None
        if buf:
            units.append(Unit(_tidy_sentence(" ".join(buf), code), buf_start))

    return [u for u in units if len(u.text.split()) >= 4]


def units_from_text(text: str, code: str = "en") -> list[Unit]:
    text = clean_fragment(text)
    if not text:
        return []
    units: list[Unit] = []
    if _is_punctuated(text):
        for sent in _sent_tokenize(text, code):
            for piece in _split_long(sent, None):
                units.append(Unit(_tidy_sentence(piece.text, code)))
    else:
        words = text.split()
        for i in range(0, len(words), 20):
            units.append(Unit(_tidy_sentence(" ".join(words[i:i + 20]), code)))
    return [u for u in units if len(u.text.split()) >= 4]


# ─────────────────────────────────────────────
# Core analysis
# ─────────────────────────────────────────────
_TOKEN_RE = re.compile(_TOKEN_PATTERN)


def _analyzer(code: str, ngram=(1, 1)):
    """Tokens without stopwords; two-word phrases only from words that are really next to each other
    (so "activations of the layer" never becomes the fake phrase "activations layer")."""
    stops = set(stop_words(code))
    want_uni, want_bi = ngram[0] <= 1, ngram[1] >= 2

    def analyze(doc: str) -> list[str]:
        toks = [t.replace("’", "'") for t in _TOKEN_RE.findall(doc.lower())]
        out = [t for t in toks if t not in stops] if want_uni else []
        if want_bi:
            out += [f"{a} {b}" for a, b in zip(toks, toks[1:]) if a not in stops and b not in stops and a != b]
        return out

    return analyze


def _vectorizer(code: str, ngram=(1, 1), max_features=None) -> "TfidfVectorizer":
    from sklearn.feature_extraction.text import TfidfVectorizer  # loaded on first use: it makes startup slow

    return TfidfVectorizer(analyzer=_analyzer(code, ngram), sublinear_tf=True, max_features=max_features)


def _safe_fit(vec: "TfidfVectorizer", texts: list[str]):
    try:
        return vec.fit_transform(texts)
    except ValueError:  # empty vocabulary
        return None


def _normalize(arr: np.ndarray) -> np.ndarray:
    if arr.size == 0:
        return arr
    lo, hi = float(arr.min()), float(arr.max())
    return (arr - lo) / (hi - lo) if hi > lo else np.ones_like(arr)


def _score_units(X) -> np.ndarray:
    """Importance = information density + centrality (similarity to the whole document)."""
    n = X.shape[0]
    if X is None or n == 0:
        return np.zeros(0)
    density = np.asarray(X.sum(axis=1)).ravel()
    nnz = np.diff(X.indptr) if hasattr(X, "indptr") else np.ones(n)
    density = density / np.power(np.maximum(nnz, 1), 0.35)
    centroid = np.asarray(X.mean(axis=0)).ravel()
    norm = np.linalg.norm(centroid)
    central = (X @ (centroid / norm)) if norm > 0 else np.zeros(n)
    central = np.asarray(central).ravel()
    return 0.5 * _normalize(density) + 0.5 * _normalize(central)


def _mmr(scores: np.ndarray, sim: np.ndarray, k: int, lam: float = 0.7, allowed=None) -> list[int]:
    """Maximal marginal relevance: pick important units that aren't near-duplicates."""
    candidates = list(range(len(scores))) if allowed is None else list(allowed)
    chosen: list[int] = []
    while candidates and len(chosen) < k:
        best, best_val = None, -math.inf
        for i in candidates:
            redundancy = max((sim[i, j] for j in chosen), default=0.0)
            if redundancy > 0.75:
                continue
            val = lam * scores[i] - (1 - lam) * redundancy
            if val > best_val:
                best, best_val = i, val
        if best is None:
            break
        chosen.append(best)
        candidates.remove(best)
    return chosen


def extract_keywords(units: list[Unit], code: str, top_n: int = 10) -> tuple[list[str], dict[str, float]]:
    vec = _vectorizer(code, ngram=(1, 2))
    X = _safe_fit(vec, [u.text for u in units])
    if X is None:
        return [], {}
    weights = np.asarray(X.sum(axis=0)).ravel()
    terms = vec.get_feature_names_out()
    # Bigrams must appear at least twice to count as a real phrase.
    counts = np.asarray((X > 0).sum(axis=0)).ravel()
    # Real phrases ("weighted sum", "neural network") are more useful than single words.
    boosted = np.array([w * (1.8 if " " in t else 1.0) for w, t in zip(weights, terms)])
    ranked = sorted(range(len(terms)), key=lambda i: boosted[i], reverse=True)
    picked: list[str] = []
    for i in ranked:
        term = terms[i]
        words = _norm(term).split()
        if len(words) == 2 and (counts[i] < (2 if len(units) < 40 else 3) or words[0] == words[1]):
            continue
        norms = [_norm(p) for p in picked]
        if _norm(term) in norms:
            continue  # plural/singular duplicate
        if len(words) == 1 and any(words[0] in n.split() for n in norms):
            continue  # already covered by a picked phrase
        if len(words) == 2:
            picked = [p for p in picked if _norm(p) not in words]  # phrase replaces its single words
        picked.append(term)
        if len(picked) >= top_n:
            break
    weight_map = {terms[i]: float(weights[i]) for i in ranked[:200]}
    return picked, weight_map


def lexrank_summary(units: list[Unit], code: str, count: int) -> str:
    text = " ".join(u.text for u in units)
    try:
        from sumy.nlp.tokenizers import Tokenizer
        from sumy.parsers.plaintext import PlaintextParser
        from sumy.summarizers.lex_rank import LexRankSummarizer

        lang = nltk_language(code)
        try:
            parser = PlaintextParser.from_string(text, Tokenizer(lang))
        except Exception:  # noqa: BLE001
            parser = PlaintextParser.from_string(text, Tokenizer("english"))
        summarizer = LexRankSummarizer()
        summarizer.stop_words = stop_words(code)
        picked = [str(s) for s in summarizer(parser.document, count)]
        if picked:
            return " ".join(picked)
    except Exception:  # noqa: BLE001
        pass
    return " ".join(u.text for u in units[:count])


def _chapters(units: list[Unit], X, scores: np.ndarray, code: str, duration: float | None) -> list[dict]:
    n = len(units)
    if n < 8:
        return []
    if duration:
        k = int(round(duration / 60 / 4))
    else:
        k = n // 12
    k = max(2, min(10, k, n // 4))

    dense = X.toarray()
    w = 3
    gaps = []
    for i in range(w, n - w + 1):
        left = dense[i - w:i].mean(axis=0)
        right = dense[i:i + w].mean(axis=0)
        denom = np.linalg.norm(left) * np.linalg.norm(right)
        gaps.append((float(left @ right / denom) if denom else 0.0, i))
    gaps.sort()
    min_len = max(3, n // (k * 2))
    bounds: list[int] = []
    for _, i in gaps:
        if len(bounds) >= k - 1:
            break
        if i < min_len or n - i < min_len:
            continue
        if all(abs(i - b) >= min_len for b in bounds):
            bounds.append(i)
    edges = [0] + sorted(bounds) + [n]

    # Title each chapter with the terms that are frequent in it but rarer elsewhere.
    from sklearn.feature_extraction.text import CountVectorizer

    chapter_texts = [" ".join(u.text for u in units[a:b]) for a, b in zip(edges, edges[1:])]
    cv = CountVectorizer(analyzer=_analyzer(code, (1, 2)))
    try:
        C = cv.fit_transform(chapter_texts).toarray().astype(float)
    except ValueError:
        C = None
    titles = []
    if C is not None:
        terms = cv.get_feature_names_out()
        df = (C > 0).sum(axis=0)
        idf = np.log((1 + len(chapter_texts)) / (1 + df)) + 1
        phrase = np.array([1.6 if " " in t else 1.0 for t in terms])
        for row in C:
            score = np.where(row >= 2, (1 + np.log(np.maximum(row, 1))) * idf * phrase, 0)
            top: list[str] = []
            for idx in np.argsort(-score):
                if score[idx] <= 0 or len(top) == 2:
                    break
                t = terms[idx]
                if any(_norm(t) in _norm(p) or _norm(p) in _norm(t) for p in top):
                    continue
                top.append(t)
            titles.append(" & ".join(x.title() for x in top))

    chapters = []
    for ci, (a, b) in enumerate(zip(edges, edges[1:])):
        chunk = units[a:b]
        title = (titles[ci] if ci < len(titles) else "") or f"Part {ci + 1}"
        best = sorted(range(a, b), key=lambda i: scores[i], reverse=True)[:2]
        summary = " ".join(units[i].text for i in sorted(best))
        chapters.append({"title": title, "start": chunk[0].start, "summary": summary})
    return chapters


def _cloze(sentence: str, terms: list[str]) -> tuple[str, str] | None:
    for term in terms:
        m = re.search(rf"\b{re.escape(term)}\b", sentence, re.IGNORECASE)
        if m:
            front = sentence[:m.start()] + "_____" + sentence[m.end():]
            return front, m.group(0)
    return None


def _shorten(s: str, limit: int = 110) -> str:
    if len(s) <= limit:
        return s.rstrip(".")
    cut = s[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:.") + "…"


def _questions(keywords: list[str], key_units: list[Unit], cooc: list[tuple[str, str]], kind: str, n: int) -> list[str]:
    noun = "video" if kind == "video" else "text"
    qs: list[str] = []
    for kw in keywords[:3]:
        qs.append(f"What is {kw.title()}, and why does it matter in this {noun}?")
    for a, b in cooc[:2]:
        qs.append(f"How are {a.title()} and {b.title()} connected?")
    for u in key_units[:2]:
        qs.append(f"Explain in your own words: “{_shorten(u.text)}”")
    if len(keywords) > 3:
        qs.append(f"What examples or evidence are given for {keywords[3].title()}?")
    qs.append(f"Which idea from this {noun} would you apply first, and how?")
    qs.append(f"What would someone who disagrees with this {noun} argue?")
    seen, out = set(), []
    for q in qs:
        if q not in seen:
            seen.add(q)
            out.append(q)
    return out[:n]


def _mindmap(title: str, units: list[Unit], keywords: list[str], weight_map: dict[str, float], code: str) -> dict:
    center = _shorten(title or "Main topic", 48)
    branches = []
    if not keywords:
        return {"center": center, "branches": []}
    vec = _vectorizer(code, ngram=(1, 2))
    X = _safe_fit(vec, [u.text for u in units])
    if X is None:
        return {"center": center, "branches": [{"label": k.title(), "children": []} for k in keywords[:6]]}
    index = {t: i for i, t in enumerate(vec.get_feature_names_out())}
    B = (X > 0).astype(np.float32).tocsc()
    # Children come from the document's most important terms that aren't branch labels themselves.
    used = {_norm(k) for k in keywords[:6]}
    candidates = [t for t in sorted(weight_map, key=lambda t: -weight_map[t])
                  if t in index and _norm(t) not in used][:50]
    for kw in keywords[:6]:
        children = []
        if kw in index:
            col = B[:, index[kw]]
            scored = []
            for t in candidates:
                together = float((col.multiply(B[:, index[t]])).sum())
                if together > 0:
                    scored.append((together * weight_map[t], t))
            for _, t in sorted(scored, reverse=True):
                nt = _norm(t)
                used_words = {w for u in used for w in u.split()}
                if nt in used or any(w in used_words for w in nt.split()):
                    continue
                children.append(t.title())
                used.add(nt)
                if len(children) == 3:
                    break
        branches.append({"label": kw.title(), "children": children})
    return {"center": center, "branches": branches}


def _quiz(flashcards: list[dict], keywords: list[str]) -> list[dict]:
    """Multiple choice from the fill-in-the-blank cards; wrong options come from other key terms."""
    pool = []
    for t in [c["back"] for c in flashcards] + keywords:
        if t.lower() not in {p.lower() for p in pool}:
            pool.append(t)
    quiz = []
    for n, card in enumerate(flashcards):
        answer = card["back"]
        wrong = [p for p in pool if p.lower() != answer.lower()]
        if len(wrong) < 3:
            continue
        # Deterministic shuffle so the same notes always give the same quiz.
        offset = (n * 7) % len(wrong)
        options = (wrong[offset:] + wrong[:offset])[:3]
        pos = (n * 3) % 4
        options.insert(pos, answer)
        options = [o if o[:1].isupper() else o.title() for o in options]
        quiz.append({
            "question": f"Fill in the blank: {card['front']}",
            "options": options,
            "answer": pos,
            "explanation": f"The missing term is “{answer}”.",
            "start": card["start"],
        })
    return quiz


def analyze(units: list[Unit], *, title: str, kind: str, length: str = "medium",
            code: str = "en", duration: float | None = None) -> dict:
    if not units:
        raise ValueError("Couldn't find enough readable sentences to take notes from.")
    n_notes, n_kp, n_sum, n_cards, n_q = LENGTHS.get(length, LENGTHS["medium"])
    scale = max(len(units) // 3, 3)
    n_notes, n_kp, n_cards = min(n_notes, scale), min(n_kp, scale), min(n_cards, scale)

    vec = _vectorizer(code)
    X = _safe_fit(vec, [u.text for u in units])
    if X is None:
        raise ValueError("The transcript is too short or has no meaningful words.")
    scores = _score_units(X)
    sim = (X @ X.T).toarray()

    keywords, kw_weights = extract_keywords(units, code, top_n=10)

    note_idx = sorted(_mmr(scores, sim, n_notes))
    kp_idx = _mmr(scores, sim, n_kp, lam=0.85)

    notes = [{"text": units[i].text, "start": units[i].start} for i in note_idx]
    key_points = [{"text": units[i].text, "start": units[i].start} for i in kp_idx]

    # Flashcards: blank out the most important term in high-scoring sentences.
    card_terms = sorted(set(keywords) | set(list(kw_weights)[:40]), key=lambda t: -kw_weights.get(t, 0))
    flashcards, seen_answers = [], set()
    for i in _mmr(scores, sim, n_cards * 2, lam=0.75):
        made = _cloze(units[i].text, [t for t in card_terms if t.lower() not in seen_answers])
        if made:
            front, back = made
            seen_answers.add(back.lower())
            flashcards.append({"front": front, "back": back, "start": units[i].start})
        if len(flashcards) >= n_cards:
            break

    # Keyword pairs that show up together (for questions).
    cooc = []
    for a_i, a in enumerate(keywords[:6]):
        for b in keywords[a_i + 1:6]:
            together = sum(1 for u in units if re.search(rf"\b{re.escape(a)}\b", u.text, re.I) and re.search(rf"\b{re.escape(b)}\b", u.text, re.I))
            if together:
                cooc.append((together, a, b))
    cooc = [(a, b) for _, a, b in sorted(cooc, reverse=True)]

    word_count = sum(len(u.text.split()) for u in units)
    return {
        "mode": "classic",
        "summary": lexrank_summary(units, code, n_sum),
        "notes": notes,
        "key_points": key_points,
        "keywords": [k.title() for k in keywords],
        "questions": _questions(keywords, [units[i] for i in kp_idx], cooc, kind, n_q),
        "flashcards": flashcards,
        "quiz": _quiz(flashcards, keywords),
        "chapters": _chapters(units, X, scores, code, duration),
        "mindmap": _mindmap(title, units, keywords, kw_weights, code),
        "stats": study_stats(" ".join(u.text for u in units), len(units), len(keywords),
                             len(flashcards), len(flashcards), code),
    }


# ─────────────────────────────────────────────
# Difficulty and study time
# ─────────────────────────────────────────────
def _syllables(word: str) -> int:
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 0
    groups = re.findall(r"[aeiouy]+", w)
    n = len(groups) - (1 if w.endswith("e") and len(groups) > 1 and not w.endswith("le") else 0)
    return max(1, n)


def study_stats(text: str, n_sentences: int, n_keywords: int, n_cards: int, n_quiz: int, code: str = "en") -> dict:
    """Words, reading time, an estimated study time, and a lecture difficulty level.

    Difficulty mixes the Flesch-Kincaid grade (long sentences, long words) with how
    many long, technical words appear (share of words with 3+ syllables).
    """
    words = re.findall(r"[A-Za-z\u00C0-\u024F'-]+", text)
    n_words = max(1, len(text.split()))
    reading = max(1, round(n_words / 230))
    # Reading the notes, then about 20 s per flashcard and 30 s per quiz question.
    study = max(reading, round(reading * 0.6 + n_cards / 3 + n_quiz / 2 + n_keywords / 4))
    level, grade = "", None
    if code == "en" and len(words) >= 50:
        sents = max(1, n_sentences)
        syl = sum(_syllables(w) for w in words)
        grade = 0.39 * (len(words) / sents) + 11.8 * (syl / len(words)) - 15.59
        complex_share = sum(1 for w in words if _syllables(w) >= 3) / len(words)
        score = grade + complex_share * 40
        level = "Beginner" if score < 12 else "Intermediate" if score < 17 else "Advanced"
        grade = round(max(grade, 1), 1)
    return {"words": n_words, "reading_minutes": reading, "study_minutes": study,
            "difficulty": level, "grade": grade}


# ─────────────────────────────────────────────
# Retrieval for offline "chat"
# ─────────────────────────────────────────────
def retrieve(units: list[Unit], question: str, code: str = "en", k: int = 3) -> list[Unit]:
    if not units:
        return []
    vec = _vectorizer(code, ngram=(1, 2))
    X = _safe_fit(vec, [u.text for u in units] + [question])
    if X is None:
        return []
    q = X[-1]
    sims = np.asarray((X[:-1] @ q.T).toarray()).ravel()
    order = [i for i in np.argsort(-sims) if sims[i] > 0][:k]
    return [units[i] for i in sorted(order)]
