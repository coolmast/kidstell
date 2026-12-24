import asyncio
import hashlib
import logging
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import providers, retention
from .auth import ANIMALS, Auth, verify_google
from .config import BLOCKS, Config
from .db import DB, new_id, now
from .hints import hint_path
from .pictures import COLORING, ILLUSTRATION
from .providers.base import ProviderError
from .storage import Storage
from .turns import ACTIVE, LEGACY_MOTIFS, MOTIFS, Turns

STATIC = Path(__file__).resolve().parent.parent / "static"
MAX_UPLOAD = 24 * 1024 * 1024
EXTENSIONS = {"audio/webm": "webm", "audio/mp4": "mp4", "audio/ogg": "ogg",
              "audio/wav": "wav", "audio/mpeg": "mp3"}
DRAWING_STYLES = ("watercolor", "crayon")


class MotifIn(BaseModel):
    motif: str
    client_token: str


class SettingsIn(BaseModel):
    providers: dict[str, str] = {}
    drawing_style: str | None = None


def create_app(config: Config | None = None, verify=verify_google) -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = config or Config()
    locale = config.locale  # fails early for an unknown APP_LANGUAGE
    max_age = config.recording_max_age  # fails early for an unclear RECORDING_RETENTION
    storage = Storage(config.data_dir)
    db = DB(storage.root / "kidstell.db")
    turns = Turns(config, db, storage)
    if config.family_signup not in ("first", "open"):
        raise ValueError("FAMILY_SIGNUP: use 'first' or 'open'")
    auth = Auth(config, db, verify)

    @asynccontextmanager
    async def lifespan(app):
        for block, problem in turns.check().items():
            logging.getLogger("kidstell").warning("%s: %s", block, problem)
        turns.resume()
        turns.pictures.resume()
        cleaner = asyncio.create_task(retention.run(db, storage, max_age)) if max_age else None
        yield
        if cleaner:
            cleaner.cancel()

    app = FastAPI(title="KidsTell", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.turns = turns

    if auth.enabled:
        app.include_router(auth.router())

    def story_or_404(request: Request, story_id: str):
        if not db.one("SELECT 1 FROM stories WHERE id=?", story_id):
            raise HTTPException(404)
        auth.check_story(request, story_id)

    def section_story(request: Request, section_id: str):
        row = db.one("SELECT story_id FROM sections WHERE id=?", section_id)
        if not row:
            raise HTTPException(404)
        auth.check_story(request, row["story_id"])

    def job_view(job: dict) -> dict:
        return {k: job[k] for k in ("id", "story_id", "status", "error", "section_id", "position", "kind")}

    def new_story(request: Request, client_token: str) -> str:
        profile = auth.profile(request)
        with db.lock:
            row = db.one("SELECT id FROM stories WHERE client_token=?", client_token)
            if row:
                auth.check_story(request, row["id"])
                return row["id"]
            story_id = new_id()
            db.insert("stories", id=story_id, created_at=now(), client_token=client_token)
            auth.own(story_id, profile)
        return story_id

    def new_job(story_id: str, kind: str, client_token: str, **values) -> dict:
        """One turn per story at a time. Failed turns do not block."""
        with db.lock:
            existing = db.one("SELECT * FROM jobs WHERE client_token=?", client_token)
            if existing:
                if existing["story_id"] != story_id:
                    raise HTTPException(409, "token")
                return existing
            marks = ",".join("?" * len(ACTIVE))
            if db.one(f"SELECT 1 FROM jobs WHERE story_id=? AND status IN ({marks})", story_id, *ACTIVE):
                raise HTTPException(409, "busy")
            sections = turns.current_sections(story_id)
            last = sections[-1]["position"] if sections else 0
            if kind == "rewrite" and not last:
                raise HTTPException(409, "empty")
            if kind != "rewrite" and turns.finished(story_id):
                raise HTTPException(409, "finished")
            if kind == "finish" and not last:
                raise HTTPException(409, "empty")
            job_id = new_id()
            db.insert("jobs", id=job_id, story_id=story_id, kind=kind, status="queued",
                      position=last if kind == "rewrite" else last + 1,
                      client_token=client_token, created_at=now(), **values)
        turns.start(job_id)
        return db.one("SELECT * FROM jobs WHERE id=?", job_id)

    def newest_image(section_id: str, kind: str) -> str | None:
        row = db.one("SELECT id FROM images WHERE section_id=? AND kind=? ORDER BY created_at DESC LIMIT 1",
                     section_id, kind)
        return f"/api/images/{row['id']}" if row else None

    @app.get("/api/health")
    def health():
        problems = turns.check()
        return {"ok": not problems, "problems": problems}

    @app.get("/api/stories")
    def stories(request: Request):
        result = []
        for story in auth.shelf(request):
            sections = turns.current_sections(story["id"])
            if not sections:
                # First turn failed or still running: the recording stays findable.
                last = db.one("SELECT error FROM jobs WHERE story_id=? ORDER BY created_at DESC LIMIT 1",
                              story["id"])
                if not last or last["error"] in ("silence", "refused"):
                    continue
            motif = db.one("SELECT motif FROM jobs WHERE story_id=? AND motif IS NOT NULL "
                           "ORDER BY created_at LIMIT 1", story["id"])
            cover = None
            for s in sections:
                cover = newest_image(s["id"], "illustration")
                if cover:
                    break
            result.append({"id": story["id"], "title": sections[0]["title"] if sections else "…", "cover": cover,
                           "motif": LEGACY_MOTIFS.get(motif["motif"], motif["motif"]) if motif else None, "sections": len(sections),
                           "finished": turns.finished(story["id"])})
        return result

    @app.get("/api/stories/{story_id}")
    def story(story_id: str, request: Request):
        story_or_404(request, story_id)
        sections = []
        for s in turns.current_sections(story_id):
            audio = db.one("SELECT id FROM audio WHERE section_id=? ORDER BY created_at DESC LIMIT 1", s["id"])
            sections.append({"id": s["id"], "position": s["position"], "version": s["version"],
                             "title": s["title"], "text": s["text"], "question": s["question"],
                             "audio": f"/api/audio/{audio['id']}" if audio else None,
                             "image": newest_image(s["id"], "illustration"),
                             "coloring": newest_image(s["id"], "coloring"),
                             "drawing": bool(db.one("SELECT 1 FROM picture_jobs WHERE section_id=? "
                                                    "AND status IN ('queued','running')", s["id"])),
                             "coloring_busy": bool(db.one("SELECT 1 FROM coloring_jobs WHERE section_id=? "
                                                          "AND status IN ('queued','running')", s["id"])),
                             "queue": turns.pictures.position(s["id"], ILLUSTRATION),
                             "coloring_queue": turns.pictures.position(s["id"], COLORING)})
        job = db.one("SELECT * FROM jobs WHERE story_id=? ORDER BY created_at DESC LIMIT 1", story_id)
        return {"id": story_id, "sections": sections, "finished": turns.finished(story_id),
                "job": job_view(job) if job else None}

    async def read_upload(audio: UploadFile) -> tuple[bytes, str]:
        mime = (audio.content_type or "").split(";")[0].strip().lower()
        if mime not in EXTENSIONS:
            raise HTTPException(415, "audio type")
        data = await audio.read(MAX_UPLOAD + 1)
        if not data or len(data) > MAX_UPLOAD:
            raise HTTPException(413 if data else 400, "audio size")
        return data, mime

    def save_recording(story_id: str, data: bytes, mime: str, client_token: str) -> dict:
        existing = db.one("SELECT * FROM jobs WHERE client_token=?", client_token)
        if existing and existing["story_id"] == story_id:
            return job_view(existing)
        rec_id = new_id()
        # Save the original recording first, everything else afterwards.
        rel = storage.write_new(f"stories/{story_id}/recordings/{rec_id}.{EXTENSIONS[mime]}", data)
        db.insert("recordings", id=rec_id, story_id=story_id, path=rel, mime=mime, created_at=now())
        return job_view(new_job(story_id, "recording", client_token, recording_id=rec_id))

    @app.post("/api/stories")
    async def create_from_recording(request: Request, audio: UploadFile = File(...),
                                    client_token: str = Form(...)):
        data, mime = await read_upload(audio)
        return save_recording(new_story(request, client_token), data, mime, client_token)

    @app.post("/api/stories/{story_id}/recordings")
    async def continue_with_recording(story_id: str, request: Request, audio: UploadFile = File(...),
                                      client_token: str = Form(...)):
        story_or_404(request, story_id)
        if turns.finished(story_id) and not db.one("SELECT 1 FROM jobs WHERE client_token=?", client_token):
            raise HTTPException(409, "finished")
        data, mime = await read_upload(audio)
        return save_recording(story_id, data, mime, client_token)

    def check_motif(motif: str):
        if motif not in MOTIFS:
            raise HTTPException(422, "motif")

    @app.post("/api/motif")
    async def create_from_motif(body: MotifIn, request: Request):
        check_motif(body.motif)
        return job_view(new_job(new_story(request, body.client_token), "motif", body.client_token, motif=body.motif))

    @app.post("/api/stories/{story_id}/motif")
    async def continue_with_motif(story_id: str, body: MotifIn, request: Request):
        story_or_404(request, story_id)
        check_motif(body.motif)
        return job_view(new_job(story_id, "motif", body.client_token, motif=body.motif))

    @app.post("/api/stories/{story_id}/rewrite")
    async def rewrite(story_id: str, request: Request, client_token: str = Form(...)):
        story_or_404(request, story_id)
        return job_view(new_job(story_id, "rewrite", client_token))

    @app.post("/api/stories/{story_id}/finish")
    async def finish(story_id: str, request: Request, client_token: str = Form(...)):
        story_or_404(request, story_id)
        return job_view(new_job(story_id, "finish", client_token))

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str, request: Request):
        row = db.one("SELECT * FROM jobs WHERE id=?", job_id)
        if not row:
            raise HTTPException(404)
        auth.check_story(request, row["story_id"])
        return job_view(row)

    @app.post("/api/jobs/{job_id}/retry")
    async def retry(job_id: str, request: Request):
        with db.lock:
            row = db.one("SELECT * FROM jobs WHERE id=?", job_id)
            if not row:
                raise HTTPException(404)
            auth.check_story(request, row["story_id"])
            if row["status"] == "failed":
                latest = db.one("SELECT id FROM jobs WHERE story_id=? ORDER BY created_at DESC LIMIT 1",
                                row["story_id"])
                if latest["id"] != job_id:
                    raise HTTPException(409, "outdated")
                db.update_job(job_id, status="queued", error=None)
                turns.start(job_id)
        return job_view(db.one("SELECT * FROM jobs WHERE id=?", job_id))

    @app.get("/api/audio/{audio_id}")
    def audio(audio_id: str, request: Request):
        row = db.one("SELECT path, section_id FROM audio WHERE id=?", audio_id)
        if not row:
            raise HTTPException(404)
        section_story(request, row["section_id"])
        return FileResponse(storage.path(row["path"]), media_type="audio/wav")

    @app.post("/api/sections/{section_id}/coloring")
    async def coloring(section_id: str, request: Request):
        section_story(request, section_id)
        if not newest_image(section_id, "illustration"):
            raise HTTPException(409, "no illustration")
        if not newest_image(section_id, "coloring"):
            turns.pictures.enqueue(section_id, COLORING)
        return {"coloring": newest_image(section_id, "coloring")}

    @app.get("/api/images/{image_id}")
    def image(image_id: str, request: Request):
        row = db.one("SELECT path, section_id FROM images WHERE id=?", image_id)
        if not row:
            raise HTTPException(404)
        section_story(request, row["section_id"])
        media = "image/png" if row["path"].endswith(".png") else "image/jpeg"
        return FileResponse(storage.path(row["path"]), media_type=media,
                            headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @app.get("/api/hints/{key}")
    async def hint(key: str, request: Request):
        if auth.enabled:
            auth.member(request)  # creating a hint costs money on first use
        if key not in locale["spoken"]:
            raise HTTPException(404)
        try:
            path = await hint_path(turns, key)
        except ProviderError as e:
            raise HTTPException(503, e.code)
        return FileResponse(path, media_type="audio/wav")

    # ---- Parents' area ----
    failures: list[float] = []

    def require_pin(pin: str | None):
        cutoff = time.monotonic() - 300
        failures[:] = [t for t in failures if t > cutoff]
        if len(failures) >= 10:
            raise HTTPException(429, "too_many_attempts")
        if not config.parent_pin:
            raise HTTPException(403, "pin_not_set")
        if not secrets.compare_digest((pin or "").encode(), config.parent_pin.encode()):
            failures.append(time.monotonic())
            raise HTTPException(403, "wrong_pin")

    def require_parent(request: Request, pin: str | None):
        if auth.enabled:
            auth.member(request)
        require_pin(pin)

    def settings_view() -> dict:
        style = db.one("SELECT value FROM settings WHERE key='drawing_style' ORDER BY id DESC LIMIT 1")
        return {"providers": {b: turns.provider_name(b) for b in BLOCKS},
                "choices": providers.CHOICES, "problems": turns.check_codes(),
                "drawing_style": style["value"] if style else DRAWING_STYLES[0],
                "drawing_styles": DRAWING_STYLES}

    @app.get("/api/settings")
    def get_settings(request: Request, x_parent_pin: str | None = Header(None)):
        require_parent(request, x_parent_pin)
        return settings_view()

    @app.post("/api/settings")
    def post_settings(body: SettingsIn, request: Request, x_parent_pin: str | None = Header(None)):
        require_parent(request, x_parent_pin)
        changes = {}
        for block, name in body.providers.items():
            if name not in providers.CHOICES.get(block, ()):
                raise HTTPException(422, "provider")
            if name != turns.provider_name(block):
                changes[f"provider_{block}"] = name
        if body.drawing_style:
            if body.drawing_style not in DRAWING_STYLES:
                raise HTTPException(422, "style")
            changes["drawing_style"] = body.drawing_style
        for key, value in changes.items():
            db.insert("settings", key=key, value=value, created_at=now())
        return settings_view()

    @app.post("/api/pictures/missing")
    async def missing_pictures(request: Request, x_parent_pin: str | None = Header(None)):
        require_parent(request, x_parent_pin)
        if "image" in turns.check():
            raise HTTPException(409, turns.check_codes()["image"])
        return {"queued": turns.pictures.enqueue_missing()}

    @app.get("/api/config")
    def client_config():
        return {"language": locale["code"], "app_name": locale["app_name"], "ui": locale["ui"],
                "motif_names": {key: locale["spoken"][key] for key in MOTIFS},
                "google_client_id": config.google_client_id, "animals": ANIMALS}

    @app.get("/manifest.webmanifest")
    def manifest():
        return JSONResponse(media_type="application/manifest+json", content={
            "name": locale["app_name"], "short_name": locale["app_short_name"], "lang": locale["code"],
            "start_url": "/", "display": "standalone", "background_color": "#f7f0ff", "theme_color": "#5b3f8c",
            "icons": [{"src": f"/icons/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png"} for n in (192, 512)]})

    # Phones keep old stylesheets and scripts otherwise: version them by content and always revalidate.
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    for name in ("style.css", "app.js", "account.js"):
        version = hashlib.sha256((STATIC / name).read_bytes()).hexdigest()[:12]
        page = page.replace(f'"/{name}"', f'"/{name}?v={version}"')

    @app.get("/")
    def index():
        return HTMLResponse(page)

    @app.middleware("http")
    async def revalidate(request, call_next):
        response = await call_next(request)
        if not request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app
