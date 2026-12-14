"""Languages and fun writing styles the notes can be written in ("Write notes in" menu)."""
from __future__ import annotations

# 50 languages. Codes match YouTube's translation codes, so they also work without AI for videos.
LANGUAGES = {
    "en": "English", "ta": "Tamil", "hi": "Hindi", "te": "Telugu", "kn": "Kannada", "ml": "Malayalam",
    "mr": "Marathi", "bn": "Bengali", "gu": "Gujarati", "pa": "Punjabi", "ur": "Urdu", "or": "Odia",
    "ne": "Nepali", "si": "Sinhala", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
    "pt": "Portuguese", "nl": "Dutch", "sv": "Swedish", "no": "Norwegian", "da": "Danish", "fi": "Finnish",
    "pl": "Polish", "cs": "Czech", "hu": "Hungarian", "ro": "Romanian", "el": "Greek", "ru": "Russian",
    "uk": "Ukrainian", "tr": "Turkish", "ar": "Arabic", "he": "Hebrew", "fa": "Persian", "zh-Hans": "Chinese (Simplified)",
    "zh-Hant": "Chinese (Traditional)", "ja": "Japanese", "ko": "Korean", "id": "Indonesian", "ms": "Malay",
    "fil": "Filipino", "vi": "Vietnamese", "th": "Thai", "sw": "Swahili", "af": "Afrikaans", "bg": "Bulgarian",
    "hr": "Croatian", "sr": "Serbian", "sk": "Slovak",
}

_SAFE = ("Keep every fact, number, name and term accurate, keep it easy to understand, and keep it clean "
         "(no swearing, nothing mean about real people). Quiz options, answers and flashcard backs must stay clear and correct.")

# Styles need AI: Classic mode can only pick sentences, not rewrite them.
STYLES = {
    "genz": ("Gen Z 🧢",
             "English, rewritten in Gen Z slang so Gen Z students get it instantly: casual and fun, using words like "
             "'no cap', 'lowkey', 'highkey', 'fr', 'it's giving', 'slay', 'bestie', 'main character', 'the way...', "
             "'understood the assignment', 'rizz', 'in its ___ era', '___-core' (e.g. 'photosynthesis-core'), "
             "'Kenergy', 'giving Swiftie energy', 'situationship' (for things that are loosely connected), "
             "'the vibes are immaculate', 'ate and left no crumbs', and a few emojis. Across the notes, use several of the newer words too (rizz, era, -core, Kenergy, situationship), "
             "mixed in naturally; don't cram every word into every line. " + _SAFE),
    "gossip": ("Gossip diva 💅",
               "English, rewritten as a dramatic gossip diva spilling the tea: sassy and theatrical, like the topic is "
               "the hottest scandal in town, using phrases like 'Okay sis, grab your tea ☕', 'the DRAMA', 'honey', "
               "'iconic', 'periodt', 'and I oop—', 'not them...', 'the rizz on this one', 'entering their villain era', "
               "'a total situationship', 'nepo baby energy', 'the Kenergy is off the charts', 'Swifties would be shook', "
               "with a few emojis. Across the notes, use several of the newer phrases too (rizz, era, situationship, nepo baby, Kenergy, Swifties); don't cram every phrase into every line. " + _SAFE),
}


def is_valid(choice: str) -> bool:
    return not choice or choice in LANGUAGES or choice in STYLES


def label(choice: str) -> str:
    """Short name for badges, e.g. 'Tamil' or 'Gen Z 🧢'."""
    if choice in STYLES:
        return STYLES[choice][0]
    return LANGUAGES.get(choice, choice)


def instruction(choice: str) -> str:
    """What goes after 'Write everything in ...' in the AI prompt."""
    if choice in STYLES:
        return STYLES[choice][1]
    return LANGUAGES.get(choice, choice)


def menu() -> dict:
    return {
        "styles": [{"code": c, "name": n} for c, (n, _) in STYLES.items()],
        "languages": [{"code": c, "name": n} for c, n in sorted(LANGUAGES.items(), key=lambda kv: kv[1])],
    }
