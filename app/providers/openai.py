import asyncio
import base64
import io
import json
import wave

import httpx
import websockets

from ..config import Config
from ..prompts import STORY_SCHEMA, story_message, story_system, tts_instructions
from .base import Picture, ProviderError, Section, Speech

SAMPLE_RATE = 24000


def _auth(config: Config) -> dict:
    return {"Authorization": f"Bearer {config.openai_api_key}"}


async def _post(config: Config, path: str, timeout: float = 90.0, **kwargs) -> dict:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.post(f"{config.openai_base_url}{path}", headers=_auth(config), **kwargs)
    except httpx.HTTPError as e:
        raise ProviderError("api", f"OpenAI unreachable: {e!r}") from e
    if r.status_code >= 400:
        if "insufficient_quota" in r.text:
            raise ProviderError("quota", "OpenAI credit is used up.")
        if "moderation_blocked" in r.text:
            raise ProviderError("refused", "OpenAI refused the picture.")
        raise ProviderError("api", f"OpenAI {r.status_code}: {r.text[:500]}")
    return r.json()


class OpenAISTT:
    name = "openai"

    def __init__(self, config: Config):
        self.config, self.model = config, config.openai_stt_model

    async def transcribe(self, audio: bytes, filename: str, mime: str) -> str:
        result = await _post(
            self.config, "/audio/transcriptions",
            data={"model": self.model, "languages[]": [self.config.locale["code"]]},
            files={"file": (filename, audio, mime)},
        )
        return result["text"].strip()


class OpenAIStory:
    name = "openai"

    def __init__(self, config: Config):
        self.config, self.model = config, config.openai_story_model

    async def write(self, so_far: list[str], idea: str, figures: list[dict],
                    context: dict | None = None) -> Section:
        result = await _post(self.config, "/responses", json={
            "model": self.model,
            "store": False,
            "input": [
                {"role": "system", "content": story_system(self.config.locale["language_name"])},
                {"role": "user", "content": story_message(so_far, idea, figures, context)},
            ],
            "text": {"format": {"type": "json_schema", "name": "section", "strict": True,
                                "schema": STORY_SCHEMA}},
        })
        if result.get("status") != "completed":
            raise ProviderError("api", f"OpenAI: incomplete ({result.get('status')})")
        parts = [c for item in result["output"] if item["type"] == "message" for c in item["content"]]
        if any(c["type"] == "refusal" for c in parts):
            raise ProviderError("refused", "The model refused the idea.")
        return Section(**json.loads("".join(c["text"] for c in parts if c["type"] == "output_text")))


class OpenAIImage:
    name = "openai"
    print_size = "1536x1024"  # coloring pages get printed

    def __init__(self, config: Config):
        self.config = config
        self.model, self.quality = config.openai_image_model, config.openai_image_quality

    async def draw(self, prompt: str, references: list[bytes], size: str, fmt: str) -> Picture:
        body = {"model": self.model, "prompt": prompt, "size": size, "quality": self.quality,
                "output_format": fmt}
        if references:
            files = [("image[]", (f"ref{i}.{_suffix(r)}", r, f"image/{_suffix(r)}"))
                     for i, r in enumerate(references)]
            result = await _post(self.config, "/images/edits", timeout=300.0, data=body, files=files)
        else:
            result = await _post(self.config, "/images/generations", timeout=300.0, json=body)
        return Picture(base64.b64decode(result["data"][0]["b64_json"]), result.get("usage") or {})


def _suffix(data: bytes) -> str:
    return "png" if data.startswith(b"\x89PNG") else "jpeg"


class OpenAITTS:
    """Read aloud through the Realtime API (the speech endpoint models shut down on 2027-01-06)."""
    name = "openai"

    def __init__(self, config: Config):
        self.config = config
        self.model, self.voice = config.openai_tts_model, config.openai_tts_voice

    async def speak(self, text: str) -> Speech:
        base = self.config.openai_base_url.replace("https://", "wss://").replace("http://", "ws://")
        try:
            async with asyncio.timeout(180):
                async with websockets.connect(f"{base}/realtime?model={self.model}",
                                              additional_headers=_auth(self.config),
                                              max_size=None) as ws:
                    return await self._run(ws, text)
        except (OSError, TimeoutError, websockets.WebSocketException) as e:
            if "insufficient_quota" in str(e):
                raise ProviderError("quota", "OpenAI credit is used up.") from e
            raise ProviderError("api", f"OpenAI Realtime: {e!r}") from e

    async def _run(self, ws, text: str) -> Speech:
        await ws.send(json.dumps({"type": "session.update", "session": {
            "type": "realtime",
            "output_modalities": ["audio"],
            "audio": {"output": {"voice": self.voice,
                                 "format": {"type": "audio/pcm", "rate": SAMPLE_RATE}}},
        }}))
        await ws.send(json.dumps({"type": "response.create", "response": {
            "conversation": "none",
            "output_modalities": ["audio"],
            "instructions": tts_instructions(self.config.locale["language_name"]),
            "input": [{"type": "message", "role": "user",
                       "content": [{"type": "input_text", "text": text}]}],
        }}))
        pcm, spoken = bytearray(), ""
        async for raw in ws:
            event = json.loads(raw)
            kind = event["type"]
            if kind == "response.output_audio.delta":
                pcm += base64.b64decode(event["delta"])
            elif kind == "response.output_audio_transcript.done":
                spoken += event.get("transcript", "")
            elif kind == "error":
                raise ProviderError("api", f"OpenAI Realtime: {event['error'].get('message')}")
            elif kind == "response.done":
                if event["response"].get("status") != "completed" or not pcm:
                    raise ProviderError("api", "OpenAI Realtime: incomplete response")
                return Speech(wav_bytes(bytes(pcm)), spoken)
        raise ProviderError("api", "OpenAI Realtime: connection closed")


def wav_bytes(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)
    return out.getvalue()
