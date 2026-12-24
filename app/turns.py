"""One storytelling turn: transcribe -> write -> read aloud. Every step is stored right away, so a retry
continues where the last attempt stopped."""
import asyncio
import io
import json
import logging
import re
import wave

from . import premises, providers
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


PAUSE_SECTIONS = 2  # a companion may be missing from this many parts in a row
SPEECH_WORDS = 180  # longer texts are read in several parts: one request has a length limit


def missing_names(names: list[str], text: str) -> list[str]:
    """Names (or their last word, as in "Drache" for "kleiner Drache") that the text does not mention."""
    return [n for n in names if n.split() and not re.search(rf"\b{re.escape(n.split()[-1])}", text, re.IGNORECASE)]


def speech_parts(text: str) -> list[str]:
    parts, words = [], 0
    for paragraph in text.split("\n\n"):
        count = len(paragraph.split())
        if parts and words + count <= SPEECH_WORDS:
            parts[-1] += "\n\n" + paragraph
            words += count
        else:
            parts.append(paragraph)
            words = count
    return parts


def join_wavs(wavs: list[bytes]) -> bytes:
    if len(wavs) == 1:
        return wavs[0]
    out = io.BytesIO()
    with wave.open(out, "wb") as joined:
        for i, data in enumerate(wavs):
            with wave.open(io.BytesIO(data)) as part:
                if not i:
                    joined.setparams(part.getparams())
                joined.writeframes(part.readframes(part.getnframes()))
    return out.getvalue()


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

    def finished(self, story_id: str) -> bool:
        sections = self.current_sections(story_id)
        return bool(sections) and bool(self.db.one("SELECT 1 FROM endings WHERE section_id=?", sections[-1]["id"]))

    def cast_after(self, section: dict | None) -> list[dict]:
        row = section and self.db.one("SELECT members FROM casts WHERE section_id=?", section["id"])
        return json.loads(row["members"]) if row else []

    def premise(self, story_id: str, position: int) -> tuple[dict, bool]:
        """The random setting of a story and whether it is still only a suggestion (a story that begins).
        Stories from before have none."""
        row = self.db.one("SELECT data FROM premises WHERE story_id=?", story_id)
        if row or position != 1:
            return json.loads(row["data"]) if row else {}, False
        earlier = [json.loads(r["data"]) for r in self.db.all("SELECT data FROM premises")]
        return premises.draw(earlier), True

    def used_before(self, story_id: str) -> dict:
        titles = self.db.all("SELECT title FROM sections WHERE position=1 AND story_id!=? "
                             "ORDER BY created_at DESC LIMIT 30", story_id)
        names = self.db.all("SELECT name FROM figures WHERE story_id!=? GROUP BY name "
                            "ORDER BY MAX(created_at) DESC LIMIT 60", story_id)
        return {"titles": [r["title"] for r in titles], "names": [r["name"] for r in names]}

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
        if job["kind"] == "finish":
            return ""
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
        position, limit = job["position"], self.config.story_max_sections
        previous = next((s for s in sections if s["position"] == position - 1), None)
        cast_before = self.cast_after(previous)
        replaced = next((s for s in sections if s["position"] == position), None)
        final = (job["kind"] == "finish" or (limit > 0 and position >= limit)
                 or bool(replaced and self.db.one("SELECT 1 FROM endings WHERE section_id=?", replaced["id"])))
        context = {"section_number": position, "cast_before": cast_before,
                   "ending": "now" if final else "soon" if limit > 0 and position == limit - 1 else "none"}
        premise, suggested = self.premise(job["story_id"], position)
        if premise:
            context["setting"] = premise
        if position == 1:
            context["used_in_earlier_stories"] = self.used_before(job["story_id"])
        sheets = [{k: f[k] for k in fields + english} for f in sheet]
        # Nobody gets lost: companions who paused long enough (in the ending: everybody) must come back.
        expected = [m["name"] for m in cast_before if final or m["status"] == "companion"]
        if not final:
            recent = so_far[-PAUSE_SECTIONS:]
            expected = missing_names(expected, " ".join(recent)) if len(recent) == PAUSE_SECTIONS else []
        if expected:
            context["bring_back"] = expected
        section = await writer.write(so_far, idea, sheets, context)
        forgotten = missing_names(expected, section.text)
        if forgotten:
            log.info("job %s: second attempt, forgotten: %s", job["id"], forgotten)
            try:
                second = await writer.write(so_far, idea, sheets, context | {"forgotten": forgotten})
                if len(missing_names(expected, second.text)) < len(forgotten):
                    section = second
            except ProviderError as e:
                log.warning("job %s: keeping the first attempt: %s", job["id"], e)
        cast = {m["name"]: m for m in cast_before} | {m["name"]: m for m in section.cast}
        if final:
            section.question = self.config.locale["spoken"]["the_end"]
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
            if suggested:  # keep only what the story was built on: the child's own world stays untouched
                kept = {k: v for k, v in premise.items() if k in section.setting_used}
                self.db.insert("premises", story_id=job["story_id"], data=json.dumps(kept), created_at=now())
            self.db.insert("casts", section_id=section_id,
                           members=json.dumps(list(cast.values()), ensure_ascii=False))
            if final:
                self.db.insert("endings", section_id=section_id, created_at=now())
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
        spoken = [await tts.speak(part) for part in speech_parts(f"{s['text']}\n\n{s['question']}")]
        audio_id = new_id()
        rel = self.storage.write_new(f"stories/{s['story_id']}/audio/{audio_id}.wav", join_wavs([p.wav for p in spoken]))
        self.db.insert("audio", id=audio_id, section_id=section_id, path=rel, spoken_text=" ".join(p.spoken_text for p in spoken),
                       provider=tts.name, model=tts.model, created_at=now())
