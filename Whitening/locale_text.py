"""The UI selects a locale at launch and informs long-lived workers of changes."""

import json
import os
from pathlib import Path

SUPPORTED = {"zh-Hans", "zh-Hant", "en", "fr", "de", "es", "ja", "ko"}


def _catalog(language):
    if language == "zh-Hans":
        return {}
    root = Path(__file__).resolve().parent
    if not (root / "Locales").is_dir():
        root = root.parent
    return json.loads(
        (root / "Locales" / f"{language}.json").read_text(encoding="utf8")
    )


def set_language(code):
    global LANGUAGE, _strings
    language = code if code in SUPPORTED else "en"
    # Replace the whole dictionary so render threads always see a complete catalog.
    _strings = _catalog(language)
    LANGUAGE = language


set_language(os.getenv("SCANNER_LANG", "zh-Hans"))


def tr(source, *args):
    template = _strings.get(source, source)
    return template.format(*args) if args else template
