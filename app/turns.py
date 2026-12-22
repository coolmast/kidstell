"""One storytelling turn: transcribe -> write -> read aloud. Every step is stored right away, so a retry
continues where the last attempt stopped."""
import asyncio
import json
import logging
import re

from . import providers
from .config import BLOCKS, Config
from .db import DB, new_id, now
from .pictures import Pictures, current_figures
from .providers.base import ProviderError
from .storage import Storage

log = logging.getLogger("kidstell")
ACTIVE = ("queued", "transcribing", "writing", "speaking")

# Start pictures: key -> wording used in the story prompt
MOTIFS = {
    "castle": "a castle", "dragon": "a dragon", "princess": "a princess", "girl_knight": "a girl knight",
    "knight": "a knight", "forest": "a forest", "horse": "a horse", "unicorn": "a unicorn",
}
# Keys stored by early development versions
LEGACY_MOTIFS = {
    "burg": "castle", "drache": "dragon", "prinzessin": "princess", "ritterin": "girl_knight",
    "ritter": "knight", "wald": "forest", "pferd": "horse", "einhorn": "unicorn",
}


class Turns:
    def __init__(self, config: Config, db: DB, storage: Storage):
        self.config, self.db, self.storage = config, db, storage
        self.tasks: set[asyncio.Task] = set()
        self.pictures = Pictures(self)

    def provider_name(self, block: str) -> str:
        row = self.db.one("SELECT value FROM settings WHERE key=? ORDER BY id DESC LIMIT 1",
                          f"provider_{block}")
        return row["value"] if row else self.config.providers[block]

    def provider(self, block: str):
        return providers.build(block, self.provider_name(block), self.config)

    def check(self) -> dict:
        problems = {}
        for block in BLOCKS:
            try:
                self.provider(block)
            except ProviderError as e:
                problems[block] = str(e)
        return problems

    def check_codes(self) -> dict:
        """Like check(), but with error codes the UI can translate."""
        codes = {}
        for block in BLOCKS:
            try:
                self.provider(block)
            except ProviderError as e:
                codes[block] = e.code
        return codes

    def current_sections(self, story_id: str) -> list[dict]:
        """The newest version of every position."""
        return self.db.all(
            "SELECT * FROM sections s WHERE story_id=? AND version="
            "(SELECT MAX(version) FROM sections WHERE story_id=s.story_id AND position=s.position) "
            "ORDER BY position", story_id)

    def start(self, job_id: str):
        task = asyncio.create_task(self.run(job_id))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def resume(self):
        for job in self.db.all(f"SELECT id FROM jobs WHERE status IN ({','.join('?' * len(ACTIVE))})", *ACTIVE):
            self.start(job["id"])

    async def run(self, job_id: str):
        try:
            await self._run(job_id)
            self.db.update_job(job_id, status="done", error=None)
        except ProviderError as e:
            log.warning("job %s: %s", job_id, e)
            self.db.update_job(job_id, status="failed", error=e.code)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("job %s", job_id)
            self.db.update_job(job_id, status="failed", error="internal")

    async def _run(self, job_id: str):
        job = self.db.one("SELECT * FROM jobs WHERE id=?", job_id)
        section_id = job["section_id"]
        if not section_id:
            section_id = await self._write(job)
        if not self.db.one("SELECT 1 FROM audio WHERE section_id=?", section_id):
            await self._speak(job, section_id)

    async def _idea(self, job: dict) -> str:
        if job["kind"] == "motif":
            motif = LEGACY_MOTIFS.get(job["motif"], job["motif"])
            return f"The story should include: {MOTIFS[motif]}."
        if job["kind"] == "rewrite":
            old = self.db.one("SELECT idea FROM sections WHERE story_id=? AND position=? "
                              "ORDER BY version DESC LIMIT 1", job["story_id"], job["position"])
            return old["idea"]
        rec = self.db.one("SELECT * FROM recordings WHERE id=?", job["recording_id"])
        row = self.db.one("SELECT text FROM transcripts WHERE recording_id=? ORDER BY created_at DESC LIMIT 1",
                          rec["id"])
        if row:
            text = row["text"]
        else:
            self.db.update_job(job["id"], status="transcribing")
            stt = self.provider("stt")
            path = self.storage.path(rec["path"])
            if not path.exists():  # removed by RECORDING_RETENTION before it could be transcribed
                raise ProviderError("expired", "The recording has expired.")
            text = await stt.transcribe(path.read_bytes(), path.name, rec["mime"])
            self.db.insert("transcripts", id=new_id(), recording_id=rec["id"], text=text,
                           provider=stt.name, model=stt.model, created_at=now())
        if not re.search(r"\w", text):
            raise ProviderError("silence", "Nothing understood.")
        return text

    async def _write(self, job: dict) -> str:
        idea = await self._idea(job)
        self.db.update_job(job["id"], status="writing")
        writer = self.provider("story")
        sections = self.current_sections(job["story_id"])
        so_far = [s["text"] for s in sections if s["position"] < job["position"]]
        sheet = current_figures(self.db, job["story_id"], sections, before=job["position"])
        fields = ("name", "appearance", "clothing", "traits")
        english = ("appearance_en", "clothing_en")
        section = await writer.write(so_far, idea, [{k: f[k] for k in fields + english} for f in sheet])
        known = {f["name"]: {k: f[k] for k in fields} for f in sheet}
        section_id = new_id()
        with self.db.lock:
            version = self.db.one("SELECT COALESCE(MAX(version),0)+1 AS v FROM sections "
                                  "WHERE story_id=? AND position=?", job["story_id"], job["position"])["v"]
            self.db.insert("sections", id=section_id, story_id=job["story_id"], position=job["position"],
                           version=version, title=section.title, text=section.text,
                           question=section.question, idea=idea, provider=writer.name,
                           model=writer.model, created_at=now())
            self.db.insert("scenes", section_id=section_id, scene=section.scene,
                           figure_names=json.dumps(section.scene_figures, ensure_ascii=False))
            for figure in section.figures:
                # only changes in the story language count: a reworded translation is not a new character
                if known.get(figure["name"]) != {k: figure[k] for k in fields}:
                    self.db.insert("figures", id=new_id(), story_id=job["story_id"], section_id=section_id,
                                   created_at=now(), **{k: figure.get(k, "") for k in fields + english})
            self.db.update_job(job["id"], section_id=section_id)
        self.pictures.enqueue(section_id)  # runs on the side, the story does not wait for it
        return section_id

    async def _speak(self, job: dict, section_id: str):
        self.db.update_job(job["id"], status="speaking")
        s = self.db.one("SELECT * FROM sections WHERE id=?", section_id)
        tts = self.provider("tts")
        speech = await tts.speak(f"{s['text']}\n\n{s['question']}")
        audio_id = new_id()
        rel = self.storage.write_new(f"stories/{s['story_id']}/audio/{audio_id}.wav", speech.wav)
        self.db.insert("audio", id=audio_id, section_id=section_id, path=rel, spoken_text=speech.spoken_text,
                       provider=tts.name, model=tts.model, created_at=now())
