"""Offline stand-ins, only for tests and for trying out the UI."""
import base64

from .base import Picture, Section, Speech
from .openai import SAMPLE_RATE, wav_bytes


class FakeSTT:
    name = model = "fake"

    async def transcribe(self, audio, filename, mime):
        return "The girl knight finds an egg that has to sneeze."


class FakeStory:
    name = model = "fake"

    async def write(self, so_far, idea, figures, context=None):
        n = len(so_far) + 1
        return Section("The sneezing egg", f"Section {n}. Mira listened. Once upon a time there was an idea: {idea} "
                       "Everyone was amazed. Then something wobbled in the tower.", "What happens now?",
                       "An egg wobbles in the tower.", ["Mira"],
                       [] if figures else [{"name": "Mira", "appearance": "red curls", "clothing": "blue armor",
                                            "traits": "brave", "appearance_en": "red curls",
                                            "clothing_en": "blue armor"}],
                       [{"name": "Mira", "status": "companion", "where": "in the tower"}],
                       list((context or {}).get("setting", {})))


class FakeTTS:
    name = model = voice = "fake"

    async def speak(self, text):
        return Speech(wav_bytes(b"\x00\x00" * (SAMPLE_RATE * 3)), text)


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhWpMIQAAAABJRU5ErkJggg==")


class FakeImage:
    name = model = "fake"
    print_size = "1536x1024"

    async def draw(self, prompt, references, size, fmt):
        return Picture(PNG, {})


FAKES = {"stt": FakeSTT, "story": FakeStory, "tts": FakeTTS, "image": FakeImage}
