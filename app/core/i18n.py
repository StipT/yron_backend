from app.core.config import get_settings


def parse_accept_language(header: str | None) -> list[str]:
    """Return language codes from an Accept-Language header ordered by preference."""
    if not header:
        return []
    weighted: list[tuple[float, int, str]] = []
    for index, part in enumerate(header.split(",")):
        piece = part.strip()
        if not piece:
            continue
        lang, _, params = piece.partition(";")
        quality = 1.0
        params = params.strip()
        if params.startswith("q="):
            try:
                quality = float(params[2:])
            except ValueError:
                quality = 0.0
        code = lang.strip().lower().split("-")[0]
        if code and code != "*" and quality > 0:
            weighted.append((-quality, index, code))
    weighted.sort()
    seen: list[str] = []
    for _, _, code in weighted:
        if code not in seen:
            seen.append(code)
    return seen


def negotiate_locale(header: str | None, explicit: str | None = None) -> str:
    settings = get_settings()
    candidates = [explicit.lower()] if explicit else []
    candidates += parse_accept_language(header)
    for code in candidates:
        if code in settings.supported_locales:
            return code
    return settings.default_locale


def locale_fallback_chain(locale: str) -> list[str]:
    default = get_settings().default_locale
    return [locale] if locale == default else [locale, default]


# Localized labels for exercise taxonomy keys (mirrors the app's l10n strings).
TAXONOMY_LABELS: dict[str, dict[str, dict[str, str]]] = {
    "muscle": {
        "chest": {"en": "Chest", "de": "Brust", "hr": "Prsa"},
        "back": {"en": "Back", "de": "Rücken", "hr": "Leđa"},
        "shoulders": {"en": "Shoulders", "de": "Schultern", "hr": "Ramena"},
        "biceps": {"en": "Biceps", "de": "Bizeps", "hr": "Biceps"},
        "triceps": {"en": "Triceps", "de": "Trizeps", "hr": "Triceps"},
        "forearms": {"en": "Forearms", "de": "Unterarme", "hr": "Podlaktice"},
        "quads": {"en": "Quads", "de": "Quadrizeps", "hr": "Kvadricepsi"},
        "hamstrings": {"en": "Hamstrings", "de": "Beinbeuger", "hr": "Stražnja loža"},
        "glutes": {"en": "Glutes", "de": "Gesäß", "hr": "Gluteusi"},
        "calves": {"en": "Calves", "de": "Waden", "hr": "Listovi"},
        "abs": {"en": "Abs", "de": "Bauch", "hr": "Trbuh"},
        "obliques": {"en": "Obliques", "de": "Seitliche Bauchmuskeln", "hr": "Kosi trbušni"},
        "traps": {"en": "Traps", "de": "Trapezmuskel", "hr": "Trapezius"},
        "lower_back": {"en": "Lower back", "de": "Unterer Rücken", "hr": "Donja leđa"},
    },
    "equipment": {
        "barbell": {"en": "Barbell", "de": "Langhantel", "hr": "Šipka"},
        "dumbbell": {"en": "Dumbbell", "de": "Kurzhantel", "hr": "Bučice"},
        "cable": {"en": "Cable", "de": "Kabelzug", "hr": "Sajla"},
        "machine": {"en": "Machine", "de": "Maschine", "hr": "Sprava"},
        "bodyweight": {"en": "Bodyweight", "de": "Körpergewicht", "hr": "Vlastita težina"},
        "kettlebell": {"en": "Kettlebell", "de": "Kettlebell", "hr": "Kettlebell"},
        "ez_bar": {"en": "EZ bar", "de": "SZ-Stange", "hr": "EZ šipka"},
        "smith_machine": {"en": "Smith machine", "de": "Multipresse", "hr": "Smith sprava"},
        "band": {"en": "Resistance band", "de": "Widerstandsband", "hr": "Elastična traka"},
    },
    "difficulty": {
        "beginner": {"en": "Beginner", "de": "Einsteiger", "hr": "Početnik"},
        "intermediate": {"en": "Intermediate", "de": "Mittelstufe", "hr": "Srednje"},
        "advanced": {"en": "Advanced", "de": "Fortgeschritten", "hr": "Napredno"},
    },
    "mechanics": {
        "compound": {"en": "Compound", "de": "Mehrgelenkig", "hr": "Višezglobna"},
        "isolation": {"en": "Isolation", "de": "Isolation", "hr": "Izolacijska"},
    },
}

MUSCLES = tuple(TAXONOMY_LABELS["muscle"].keys())
EQUIPMENT = tuple(TAXONOMY_LABELS["equipment"].keys())
DIFFICULTIES = tuple(TAXONOMY_LABELS["difficulty"].keys())
MECHANICS = tuple(TAXONOMY_LABELS["mechanics"].keys())
