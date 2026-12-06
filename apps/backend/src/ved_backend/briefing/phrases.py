DEFAULT_LANGUAGE = "en"

GOOD_MORNING = {
    "en": "Good morning",
    "te": "శుభోదయం",
    "hi": "सुप्रभात",
}
GOOD_MORNING_NAMED = {
    "en": "Good morning, {name}",
    "te": "శుభోదయం, {name}",
    "hi": "सुप्रभात, {name}",
}
NOTHING_PLANNED = {
    "en": "Nothing on your list for today. Enjoy the day!",
    "te": "ఈరోజు మీ జాబితాలో ఏమీ లేదు. మీ రోజు బాగుండాలి!",
    "hi": "आज आपकी सूची में कुछ नहीं है। आपका दिन शुभ हो!",
}
BIRTHDAY_ALERT = {
    "en": "🎂 Today is {name}'s birthday",
    "te": "🎂 ఈరోజు {name} పుట్టినరోజు",
    "hi": "🎂 आज {name} का जन्मदिन है",
}
BIRTHDAY_GREETING = {
    "en": "🎂 Happy birthday, {name}! Wishing you a wonderful day.",
    "te": "🎂 పుట్టినరోజు శుభాకాంక్షలు, {name}! మీ రోజు చాలా బాగా గడవాలి.",
    "hi": "🎂 जन्मदिन मुबारक हो, {name}! आपका दिन बहुत अच्छा बीते।",
}


def phrase(table: dict[str, str], language: str | None) -> str:
    return table.get(language or DEFAULT_LANGUAGE, table[DEFAULT_LANGUAGE])


def greeting_title(name: str | None, language: str | None) -> str:
    if not name:
        return phrase(GOOD_MORNING, language)
    return phrase(GOOD_MORNING_NAMED, language).format(name=name)
