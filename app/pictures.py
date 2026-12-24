"""Background pictures, drawn one at a time so that the app knows each picture's place in the queue and
characters stay the same within a story. Coloring pages cost almost as much and are therefore only drawn
when a child taps for one; a child is waiting then, so they go first."""
import asyncio
import itertools
import json
import logging
import re

from .db import DB, new_id, now
from .prompts import COLORING_PROMPT, STYLES, reference_prompt, scene_prompt
from .providers.base import ProviderError

log = logging.getLogger("kidstell")
MAX_REFERENCES = 4
ILLUSTRATION, COLORING = "picture_jobs", "coloring_jobs"
SQUARE = "1024x1024"


def current_figures(db: DB, story_id: str, sections: list[dict], before: int | None = None) -> list[dict]:
    """Newest character sheet per name, taken only from the current versions of the sections."""
    valid = {s["id"] for s in sections if before is None or s["position"] < before}
    sheet = {}
    for row in db.all("SELECT * FROM figures WHERE story_id=? ORDER BY created_at", story_id):
        if row["section_id"] in valid:
            sheet[row["name"]] = row
    return list(sheet.values())


def named_figures(db: DB, story_id: str, sections: list[dict], text: str) -> list[dict]:
    """For sections written before there were scenes: the characters whose name (or its last word, as in
    "Frieda" for "Ritterin Frieda") occurs in the text, each with its earliest sheet, in order of appearance."""
    valid = {s["id"] for s in sections}
    first = {}
    for row in db.all("SELECT * FROM figures WHERE story_id=? ORDER BY created_at", story_id):
        if row["section_id"] in valid:
            first.setdefault(row["name"], row)
    found = []
    for name, row in first.items():
        match = re.search(rf"\b{re.escape(name.split()[-1])}", text)
        if match:
            found.append((match.start(), row))
    return [row for _, row in sorted(found, key=lambda item: item[0])]


class Pictures:
    def __init__(self, turns):
        self.turns, self.db, self.storage = turns, turns.db, turns.storage
        self.waiting: list[tuple[bool, int, str, str]] = []  # (not urgent, order of arrival, section, table)
        self.current: tuple[str, str] | None = None
        self.order = itertools.count()
        self.worker: asyncio.Task | None = None

    def style(self) -> str:
        row = self.db.one("SELECT value FROM settings WHERE key='drawing_style' ORDER BY id DESC LIMIT 1")
        return row["value"] if row else next(iter(STYLES))

    def enqueue(self, section_id: str, table: str = ILLUSTRATION):
        row = self.db.one(f"SELECT status FROM {table} WHERE section_id=?", section_id)
        if row and row["status"] in ("queued", "running"):
            return
        self.db.queue_picture_job(table, section_id)
        self._start(section_id, table)

    def resume(self):
        for table in (ILLUSTRATION, COLORING):
            for row in self.db.all(f"SELECT section_id FROM {table} WHERE status IN ('queued','running') "
                                   "ORDER BY created_at"):
                self._start(row["section_id"], table)

    def enqueue_missing(self) -> int:
        count = 0
        for story in self.db.all("SELECT id FROM stories ORDER BY created_at"):
            for s in self.turns.current_sections(story["id"]):
                if not self._image(s["id"], "illustration"):
                    self.enqueue(s["id"])
                    count += 1
        return count

    def _start(self, section_id: str, table: str):
        self.waiting.append((table != COLORING, next(self.order), section_id, table))
        if not self.worker or self.worker.done():
            self.worker = asyncio.create_task(self._work())

    async def _work(self):
        while self.waiting:
            item = min(self.waiting)
            self.waiting.remove(item)
            self.current = item[2:]
            await self.run(*self.current)
            self.current = None

    def position(self, section_id: str, table: str = ILLUSTRATION) -> int | None:
        """0: being drawn right now, 1: next in line, None: not queued."""
        if self.current == (section_id, table):
            return 0
        for place, item in enumerate(sorted(self.waiting), 1):
            if item[2:] == (section_id, table):
                return place
        return None

    async def run(self, section_id: str, table: str):
        await self._attempt(section_id, table, self._color if table == COLORING else self._draw)

    async def _attempt(self, section_id: str, table: str, work):
        self.db.set_picture_job(table, section_id, "running")
        try:
            try:
                await work(section_id)
            except ProviderError as e:
                if e.code != "api":
                    raise
                log.warning("pictures %s, second attempt: %s", section_id, e)
                await asyncio.sleep(10)
                await work(section_id)
            self.db.set_picture_job(table, section_id, "done")
        except ProviderError as e:
            log.warning("pictures %s: %s", section_id, e)
            self.db.set_picture_job(table, section_id, "failed", e.code)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("pictures %s", section_id)
            self.db.set_picture_job(table, section_id, "failed", "internal")

    async def _color(self, section_id: str):
        if self._image(section_id, "coloring"):
            return
        section = self.db.one("SELECT * FROM sections WHERE id=?", section_id)
        illustration = self._image(section_id, "illustration")
        source = self.storage.path(illustration["path"]).read_bytes()
        painter = self.turns.provider("image")
        await self._save(painter, section, "coloring", illustration["style"],
                         COLORING_PROMPT, [source],
                         painter.print_size, "png")

    async def _draw(self, section_id: str):
        """Reuses whatever is already stored, so a retry continues where it stopped."""
        section = self.db.one("SELECT * FROM sections WHERE id=?", section_id)
        story_id = section["story_id"]
        painter = self.turns.provider("image")
        if self._image(section_id, "illustration"):
            return
        style = self.style()
        scene = self.db.one("SELECT * FROM scenes WHERE section_id=?", section_id)
        # character sheets as of this section
        sections = [s for s in self.turns.current_sections(story_id) if s["position"] < section["position"]]
        sheet = {f["name"]: f for f in current_figures(self.db, story_id, sections + [section])}
        names = json.loads(scene["figure_names"]) if scene else []
        visible = [sheet[n] for n in names if n in sheet]
        if not scene:
            visible = named_figures(self.db, story_id, self.turns.current_sections(story_id), section["text"])
        references, referenced = [], []
        for figure in visible[:MAX_REFERENCES]:
            references.append(await self._reference(painter, story_id, figure, style))
            referenced.append(figure["name"])
        prompt = scene_prompt(scene["scene"] if scene and scene["scene"] else section["text"], style, visible, referenced)
        await self._save(painter, section, "illustration", style, prompt, references, self.turns.config.illustration_size, "jpeg")

    def _image(self, section_id: str, kind: str) -> dict | None:
        return self.db.one("SELECT * FROM images WHERE section_id=? AND kind=? ORDER BY created_at DESC LIMIT 1",
                           section_id, kind)

    async def _reference(self, painter, story_id: str, figure: dict, style: str) -> bytes:
        row = self.db.one("SELECT path FROM figure_refs WHERE figure_id=? AND style=? LIMIT 1",
                          figure["id"], style)
        if row:
            return self.storage.path(row["path"]).read_bytes()
        previous = self.db.one(
            "SELECT r.path FROM figure_refs r JOIN figures f ON f.id=r.figure_id "
            "WHERE f.story_id=? AND f.name=? ORDER BY r.created_at DESC LIMIT 1", story_id, figure["name"])
        base = [self.storage.path(previous["path"]).read_bytes()] if previous else []
        prompt = reference_prompt(figure, style, bool(base))
        picture = await painter.draw(prompt, base, SQUARE, "jpeg")
        ref_id = new_id()
        rel = self.storage.write_new(f"stories/{story_id}/figures/{ref_id}.jpg", picture.data)
        self.db.insert("figure_refs", id=ref_id, figure_id=figure["id"], style=style, path=rel,
                       provider=painter.name, model=painter.model, prompt=prompt,
                       usage=json.dumps(picture.usage), created_at=now())
        return picture.data

    async def _save(self, painter, section, kind, style, prompt, references, size, fmt):
        picture = await painter.draw(prompt, references, size, fmt)
        image_id = new_id()
        ext = "jpg" if fmt == "jpeg" else fmt
        rel = self.storage.write_new(f"stories/{section['story_id']}/images/{image_id}.{ext}", picture.data)
        self.db.insert("images", id=image_id, section_id=section["id"], kind=kind, style=style, path=rel,
                       provider=painter.name, model=painter.model, prompt=prompt,
                       usage=json.dumps(picture.usage), created_at=now())
