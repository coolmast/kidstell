"""Spoken hints, generated with the configured text-to-speech provider and cached on disk."""
import hashlib


async def hint_path(turns, key: str):
    tts = turns.provider("tts")
    text = turns.config.locale["spoken"][key]
    digest = hashlib.sha256(f"{tts.name}|{tts.model}|{tts.voice}|{text}".encode()).hexdigest()[:16]
    rel = f"hints/{key}-{digest}.wav"
    if not turns.storage.path(rel).exists():
        speech = await tts.speak(text)
        try:
            turns.storage.write_new(rel, speech.wav)
        except FileExistsError:
            pass
    return turns.storage.path(rel)
