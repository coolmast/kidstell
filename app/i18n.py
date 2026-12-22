"""One JSON file per language in app/locales. To add a language, copy en.json and translate it."""
import json
from pathlib import Path

LOCALES = Path(__file__).parent / "locales"


def available() -> list[str]:
    return sorted(p.stem for p in LOCALES.glob("*.json"))


def load(language: str) -> dict:
    if language not in available():
        raise ValueError(f"APP_LANGUAGE={language!r} is not available, choose one of {available()}")
    return json.loads((LOCALES / f"{language}.json").read_text(encoding="utf-8"))
