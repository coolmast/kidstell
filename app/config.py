"""All settings come from environment variables. Keys never leave the backend."""
import os
import re
from dataclasses import dataclass, field
from datetime import timedelta
from functools import cached_property
from pathlib import Path

from . import i18n

BLOCKS = ("stt", "story", "tts", "image")


def _env(name: str, default: str = "") -> str:
    # tolerate inline comments from .env files ("openai   # ...")
    return os.environ.get(name, default).split(" #")[0].strip() or default


@dataclass
class Config:
    app_language: str = field(default_factory=lambda: _env("APP_LANGUAGE", "en"))
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", "data")))
    providers: dict = field(default_factory=lambda: {b: _env(f"{b.upper()}_PROVIDER", "local") for b in BLOCKS})
    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY"))
    openai_base_url: str = field(default_factory=lambda: _env("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY"))
    openai_stt_model: str = field(default_factory=lambda: _env("OPENAI_STT_MODEL", "gpt-transcribe"))
    openai_tts_model: str = field(default_factory=lambda: _env("OPENAI_TTS_MODEL", "gpt-realtime-2.1-mini"))
    openai_tts_voice: str = field(default_factory=lambda: _env("OPENAI_TTS_VOICE", "marin"))
    anthropic_story_model: str = field(default_factory=lambda: _env("ANTHROPIC_STORY_MODEL", "claude-sonnet-5-6"))
    openai_story_model: str = field(default_factory=lambda: _env("OPENAI_STORY_MODEL", "gpt-6-luna"))
    local_image_url: str = field(default_factory=lambda: _env("LOCAL_IMAGE_URL"))
    local_image_model: str = field(default_factory=lambda: _env("LOCAL_IMAGE_MODEL"))
    openai_image_model: str = field(default_factory=lambda: _env("OPENAI_IMAGE_MODEL", "gpt-image-2.6-flare"))
    openai_image_quality: str = field(default_factory=lambda: _env("OPENAI_IMAGE_QUALITY", "low"))
    illustration_size: str = field(default_factory=lambda: _env("ILLUSTRATION_SIZE", "1008x672"))
    recording_retention: str = field(default_factory=lambda: _env("RECORDING_RETENTION", "forever"))
    story_max_sections: int = field(default_factory=lambda: int(_env("STORY_MAX_SECTIONS", "10")))  # 0: no limit
    parent_pin: str = field(default_factory=lambda: _env("PARENT_PIN"))

    google_client_id: str = field(default_factory=lambda: _env("GOOGLE_CLIENT_ID"))
    family_signup: str = field(default_factory=lambda: _env("FAMILY_SIGNUP", "first"))

    @cached_property
    def locale(self) -> dict:
        return i18n.load(self.app_language)

    @cached_property
    def recording_max_age(self) -> timedelta | None:
        """None means keep forever. Anything unclear is an error: a typo must never delete recordings."""
        value = self.recording_retention.lower()
        if value == "forever":
            return None
        match = re.fullmatch(r"([1-9][0-9]{0,5})([hd])", value)
        if not match:
            raise ValueError(f"RECORDING_RETENTION={value!r}: use 'forever', hours like '12h' or days like '30d'")
        number = int(match[1])
        return timedelta(hours=number) if match[2] == "h" else timedelta(days=number)
