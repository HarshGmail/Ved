LANGUAGE_NAMES = {"en": "English", "te": "Telugu", "hi": "Hindi"}
TELUGU_RANGE = range(0x0C00, 0x0C80)
DEVANAGARI_RANGE = range(0x0900, 0x0980)
DEFAULT_LANGUAGE = "en"


def voice_label(
    name: str, language: str, gender: str, accent: str | None = None
) -> str:
    spoken_language = accent or LANGUAGE_NAMES.get(language, language)
    return f"{name} ({spoken_language}, {gender})"


def script_language(text: str) -> str:
    telugu = sum(ord(character) in TELUGU_RANGE for character in text)
    devanagari = sum(ord(character) in DEVANAGARI_RANGE for character in text)
    if telugu == 0 and devanagari == 0:
        return DEFAULT_LANGUAGE
    return "te" if telugu >= devanagari else "hi"
