from dataclasses import dataclass, field
from typing import Protocol


class ProviderError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class Section:
    title: str
    text: str
    question: str
    scene: str = ""  # English, for the image model
    scene_figures: list[str] = field(default_factory=list)
    figures: list[dict] = field(default_factory=list)
    cast: list[dict] = field(default_factory=list)  # who is where at the end of the section
    setting_used: list[str] = field(default_factory=list)  # suggestions a new story was built on


@dataclass
class Picture:
    data: bytes
    usage: dict


@dataclass
class Speech:
    wav: bytes
    spoken_text: str  # what the provider says it actually spoke


class SpeechToText(Protocol):
    name: str
    model: str

    async def transcribe(self, audio: bytes, filename: str, mime: str) -> str: ...


class StoryWriter(Protocol):
    name: str
    model: str

    async def write(self, so_far: list[str], idea: str, figures: list[dict],
                    context: dict | None = None) -> Section: ...


class TextToSpeech(Protocol):
    name: str
    model: str
    voice: str

    async def speak(self, text: str) -> Speech: ...


class ImageMaker(Protocol):
    name: str
    model: str

    async def draw(self, prompt: str, references: list[bytes], size: str, fmt: str) -> Picture: ...
