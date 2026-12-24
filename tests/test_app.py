import asyncio
import base64
import io
import json
import re
import sqlite3
import time
import wave
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from websockets.asyncio.server import serve

from app import i18n, premises, retention
from app.config import Config
from app.main import create_app
from app.pictures import named_figures
from app.providers import anthropic_story, openai
from app.providers.base import ProviderError, Section
from app.providers.openai import wav_bytes
from app.turns import MOTIFS, join_wavs, speech_parts

FAKE = {"stt": "fake", "story": "fake", "tts": "fake", "image": "fake"}


def config(tmp_path, **kw):
    kw.setdefault("providers", dict(FAKE))
    kw.setdefault("app_language", "de")
    return Config(data_dir=tmp_path, parent_pin="4711", openai_api_key="sk-test",
                  anthropic_api_key="sk-ant-test", **kw)


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(config(tmp_path))) as c:
        yield c


def wait(client, job):
    for _ in range(100):
        job = client.get(f"/api/jobs/{job['id']}").json()
        if job["status"] in ("done", "failed"):
            return job
        time.sleep(0.05)
    raise AssertionError("timeout")


def upload(client, url, token):
    r = client.post(url, files={"audio": ("a", b"voice", "audio/webm;codecs=opus")}, data={"client_token": token})
    assert r.status_code == 200, r.text
    return r.json()


def test_tell_continue_rewrite_keeps_everything(client, tmp_path):
    job = wait(client, upload(client, "/api/stories", "t1"))
    assert job["status"] == "done"
    sid = job["story_id"]
    wait(client, upload(client, f"/api/stories/{sid}/recordings", "t2"))
    before = client.get(f"/api/stories/{sid}").json()["sections"]
    files_before = {p: p.read_bytes() for p in tmp_path.glob("stories/**/*.*")}
    wait(client, client.post(f"/api/stories/{sid}/rewrite", data={"client_token": "t3"}).json())
    after = client.get(f"/api/stories/{sid}").json()["sections"]
    assert [(s["position"], s["version"]) for s in after] == [(1, 1), (2, 2)]
    assert after[0] == before[0]
    assert client.get(before[1]["audio"]).status_code == 200  # the old version stays
    assert all(p.read_bytes() == data for p, data in files_before.items())
    assert len(list(tmp_path.glob("stories/*/recordings/*.webm"))) == 2
    assert client.get("/api/stories").json()[0]["sections"] == 2


def test_same_token_is_not_processed_twice(client, tmp_path):
    a = upload(client, "/api/stories", "same")
    wait(client, a)
    assert upload(client, "/api/stories", "same")["id"] == a["id"]
    assert len(list(tmp_path.glob("stories/*/recordings/*"))) == 1


def test_motif_start(client):
    job = wait(client, client.post("/api/motif", json={"motif": "dragon", "client_token": "m"}).json())
    assert job["status"] == "done"
    assert "a dragon" in client.get(f"/api/stories/{job['story_id']}").json()["sections"][0]["text"]
    assert client.get("/api/stories").json()[0]["motif"] == "dragon"


def test_no_delete_anywhere(client, tmp_path):
    for route in client.app.routes:
        assert "DELETE" not in (getattr(route, "methods", None) or set())
    wait(client, upload(client, "/api/stories", "d"))
    con = sqlite3.connect(tmp_path / "kidstell.db")
    for table in ("stories", "recordings", "transcripts", "sections", "audio", "figures", "scenes"):
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(f"DELETE FROM {table}")
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(f"UPDATE {table} SET rowid=rowid")


def test_local_provider_fails_without_switching(tmp_path, monkeypatch):
    async def forbidden(*a, **k):
        raise AssertionError("must not go online")
    monkeypatch.setattr(openai, "_post", forbidden)
    cfg = config(tmp_path, providers={"stt": "local", "story": "local", "tts": "local", "image": "local"})
    with TestClient(create_app(cfg)) as c:
        assert not c.get("/api/health").json()["ok"]
        job = wait(c, upload(c, "/api/stories", "l"))
        assert (job["status"], job["error"]) == ("failed", "not_built")
        assert len(list(tmp_path.glob("stories/*/recordings/*"))) == 1
        assert c.get("/api/stories").json()[0]["title"] == "…"


def test_retry_after_tts_failure_reuses_text(client, tmp_path, monkeypatch):
    from app.providers import fake

    async def broken(self, text):
        raise ProviderError("api", "broken")
    with monkeypatch.context() as m:
        m.setattr(fake.FakeTTS, "speak", broken)
        job = wait(client, upload(client, "/api/stories", "r"))
    assert job["status"] == "failed" and job["section_id"]
    again = wait(client, client.post(f"/api/jobs/{job['id']}/retry").json())
    assert again["status"] == "done" and again["section_id"] == job["section_id"]
    con = sqlite3.connect(tmp_path / "kidstell.db")
    assert con.execute("SELECT COUNT(*) FROM sections").fetchone()[0] == 1


def test_parent_area(client):
    assert client.get("/api/settings").status_code == 403
    assert client.get("/api/settings", headers={"X-Parent-Pin": "0"}).status_code == 403
    ok = {"X-Parent-Pin": "4711"}
    r = client.post("/api/settings", headers=ok, json={"providers": {"stt": "openai"}, "drawing_style": "crayon"})
    assert r.json()["providers"]["stt"] == "openai" and r.json()["drawing_style"] == "crayon"
    assert "sk-test" not in r.text and "sk-ant" not in r.text


# ---- Online adapters against simulated services ----

def test_openai_requests(tmp_path, monkeypatch):
    seen = []

    def handler(request):
        seen.append((request.url.path, request.read()))
        if request.url.path.endswith("transcriptions"):
            return httpx.Response(200, json={"text": " Ein Drache. "})
        body = json.dumps({"title": "T", "text": "x", "question": "?"})
        return httpx.Response(200, json={"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": body}]}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(openai.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    cfg = config(tmp_path)
    assert asyncio.run(openai.OpenAISTT(cfg).transcribe(b"a", "a.webm", "audio/webm")) == "Ein Drache."
    assert b'name="languages[]"' in seen[0][1] and b"gpt-transcribe" in seen[0][1]
    assert asyncio.run(openai.OpenAIStory(cfg).write([], "Idee", [])).title == "T"
    assert json.loads(seen[1][1])["text"]["format"]["strict"] is True


def test_openai_realtime_tts(tmp_path):
    received = []

    async def handler(ws):
        received.append(json.loads(await ws.recv()))
        received.append(json.loads(await ws.recv()))
        for event in ({"type": "response.output_audio.delta", "delta": base64.b64encode(b"\1\0" * 10).decode()},
                      {"type": "response.output_audio_transcript.done", "transcript": "Hallo"},
                      {"type": "response.done", "response": {"status": "completed"}}):
            await ws.send(json.dumps(event))

    async def run():
        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            cfg = config(tmp_path, openai_base_url=f"http://127.0.0.1:{port}/v1")
            return await openai.OpenAITTS(cfg).speak("Hallo")

    speech = asyncio.run(run())
    assert speech.wav.startswith(b"RIFF") and speech.spoken_text == "Hallo"
    assert received[0]["session"]["output_modalities"] == ["audio"]
    assert received[1]["response"]["conversation"] == "none"


def test_anthropic_request(tmp_path):
    writer = anthropic_story.AnthropicStory(config(tmp_path))
    seen = {}

    async def create(**kw):
        seen.update(kw)
        text = json.dumps({"title": "T", "text": "x", "question": "?"})
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])

    writer.client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    assert asyncio.run(writer.write([], "Idee", [])).question == "?"
    assert seen["model"] == "claude-sonnet-5-6" and seen["output_config"]["effort"] == "low"


# ---- Bilder ----

def drawn(client, story_id):
    for _ in range(100):
        sections = client.get(f"/api/stories/{story_id}").json()["sections"]
        if not any(s["drawing"] for s in sections):
            return sections
        time.sleep(0.05)
    raise AssertionError("timeout")


def test_pictures_and_figures(client, tmp_path):
    sid = wait(client, upload(client, "/api/stories", "p1"))["story_id"]
    first = drawn(client, sid)[0]
    assert client.get(first["image"]).status_code == 200
    assert first["coloring"] is None  # only on request
    for _ in range(2):  # a double tap is only drawn once
        assert client.post(f"/api/sections/{first['id']}/coloring").status_code == 200
    for _ in range(100):
        coloring = client.get(f"/api/stories/{sid}").json()["sections"][0]["coloring"]
        if coloring:
            break
        time.sleep(0.05)
    assert client.get(coloring).status_code == 200
    wait(client, upload(client, f"/api/stories/{sid}/recordings", "p2"))
    drawn(client, sid)
    con = sqlite3.connect(tmp_path / "kidstell.db")
    count = lambda t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    assert (count("figures"), count("figure_refs"), count("images")) == (1, 1, 3)  # the reference sheet is reused
    assert client.get("/api/stories").json()[0]["cover"] == first["image"]


def test_picture_failure_leaves_story_usable_and_can_be_caught_up(client, monkeypatch):
    from app.providers import fake

    async def refused(self, *args):
        raise ProviderError("refused", "nein")
    with monkeypatch.context() as m:
        m.setattr(fake.FakeImage, "draw", refused)
        job = wait(client, upload(client, "/api/stories", "f1"))
        assert job["status"] == "done"
        assert drawn(client, job["story_id"])[0]["image"] is None
    r = client.post("/api/pictures/missing", headers={"X-Parent-Pin": "4711"})
    assert r.json() == {"queued": 1}
    assert drawn(client, job["story_id"])[0]["image"]
    assert client.post("/api/pictures/missing").status_code == 403


def test_openai_image_requests(tmp_path, monkeypatch):
    seen = []

    def handler(request):
        seen.append((request.url.path, request.read()))
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(b"img").decode()}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(openai.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    painter = openai.OpenAIImage(config(tmp_path))
    assert asyncio.run(painter.draw("p", [], "1024x1024", "jpeg")).data == b"img"
    asyncio.run(painter.draw("p", [b"\x89PNG1", b"jpg"], "1536x1024", "png"))
    assert seen[0][0].endswith("/images/generations") and seen[1][0].endswith("/images/edits")
    assert seen[1][1].count(b'name="image[]"') == 2


def test_empty_quota_is_its_own_error(tmp_path, monkeypatch):
    real = httpx.AsyncClient
    body = {"error": {"type": "insufficient_quota"}}
    monkeypatch.setattr(openai.httpx, "AsyncClient", lambda **kw: real(
        transport=httpx.MockTransport(lambda r: httpx.Response(429, json=body)), **kw))
    with pytest.raises(ProviderError) as e:
        asyncio.run(openai.OpenAIImage(config(tmp_path)).draw("p", [], "1024x1024", "jpeg"))
    assert e.value.code == "quota"


def test_local_image_provider(tmp_path, monkeypatch):
    from app.providers import local_image
    seen = []
    expected = None

    def handler(request):
        seen.append(request.url.path)
        if request.method == "POST":
            body = json.loads(request.content)
            assert len(body["ref_images"]) == 1 and body["width"] == 1008
            assert body.get("model") == expected
            return httpx.Response(202, json={"id": "j1"})
        return httpx.Response(200, json={"status": "completed",
                                         "result": {"images": [{"b64_json": base64.b64encode(b"img").decode()}]}})

    real = httpx.AsyncClient
    monkeypatch.setattr(local_image.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(local_image, "POLL", 0)
    painter = local_image.LocalImage(config(tmp_path, local_image_url="http://sd.test:1234"))
    assert asyncio.run(painter.draw("p", [b"x"], "1008x672", "jpeg")).data == b"img"
    assert seen == ["/sdcpp/v1/img_gen", "/sdcpp/v1/jobs/j1"]

    expected = {"recipe": "flux2-klein-4b", "models": {"diffusion_model": "diffusion_models/a.gguf"}}
    pinned = local_image.LocalImage(config(tmp_path, local_image_url="http://sd.test:1234",
                                           local_image_model=json.dumps(expected)))
    assert asyncio.run(pinned.draw("p", [b"x"], "1008x672", "jpeg")).data == b"img"


def test_locales_are_complete():
    english = i18n.load("en")
    for language in i18n.available():
        locale = i18n.load(language)
        assert locale.keys() == english.keys(), language
        for part in ("ui", "spoken"):
            assert locale[part].keys() == english[part].keys(), (language, part)
        assert set(MOTIFS) <= set(locale["spoken"])


@pytest.mark.parametrize("language,name", [("de", "German"), ("en", "English")])
def test_language_setting(tmp_path, language, name):
    cfg = config(tmp_path, app_language=language)
    with TestClient(create_app(cfg)) as c:
        assert c.get("/api/config").json()["language"] == language
        assert c.get("/manifest.webmanifest").json()["lang"] == language
        assert c.get("/api/hints/what_about").status_code == 200
    assert anthropic_story.AnthropicStory(cfg).system.startswith(f"You write a story together with young children, in {name}.")


def test_unknown_language_fails_at_start(tmp_path):
    with pytest.raises(ValueError):
        create_app(config(tmp_path, app_language="xx"))


def test_old_motif_keys_still_show(client):
    job = wait(client, client.post("/api/motif", json={"motif": "dragon", "client_token": "o"}).json())
    client.app.state.turns.db.con.execute("UPDATE jobs SET motif='drache'")
    assert client.get("/api/stories").json()[0]["motif"] == "dragon" and job["status"] == "done"


def test_retention_setting(tmp_path):
    assert config(tmp_path).recording_max_age is None
    assert config(tmp_path, recording_retention="12h").recording_max_age == timedelta(hours=12)
    assert config(tmp_path, recording_retention="30D").recording_max_age == timedelta(days=30)
    for bad in ("0d", "30", "30 days", "-1h", "1w"):
        with pytest.raises(ValueError):
            create_app(config(tmp_path, recording_retention=bad))


def test_retention_removes_only_old_recordings(client, tmp_path):
    job = wait(client, upload(client, "/api/stories", "r"))
    db, storage = client.app.state.turns.db, client.app.state.turns.storage
    others = {p for p in tmp_path.glob("stories/**/*.*") if p.parent.name != "recordings"}
    later = datetime.now(timezone.utc) + timedelta(days=2)
    assert retention.purge(db, storage, timedelta(days=3), now=later) == 0
    db.con.execute("UPDATE jobs SET status='transcribing'")
    assert retention.purge(db, storage, timedelta(days=1), now=later) == 0  # still in use
    db.con.execute("UPDATE jobs SET status='done'")
    assert retention.purge(db, storage, timedelta(days=1), now=later) == 1
    assert not list(tmp_path.glob("stories/*/recordings/*"))
    assert all(p.exists() for p in others)
    assert db.one("SELECT COUNT(*) n FROM recordings")["n"] == db.one("SELECT COUNT(*) n FROM transcripts")["n"] == 1
    assert client.get(f"/api/stories/{job['story_id']}").json()["sections"][0]["audio"]


def test_expired_recording_cannot_be_retried(tmp_path):
    cfg = config(tmp_path, providers={**FAKE, "stt": "local"})
    with TestClient(create_app(cfg)) as c:
        job = wait(c, upload(c, "/api/stories", "x"))
        turns = c.app.state.turns
        assert retention.purge(turns.db, turns.storage, timedelta(0)) == 1
        turns.config.providers["stt"] = "fake"
        job = wait(c, c.post(f"/api/jobs/{job['id']}/retry").json())
        assert (job["status"], job["error"]) == ("failed", "expired")


def test_frontend_is_never_served_stale(client):
    page = client.get("/")
    assert page.headers["cache-control"] == "no-cache"
    for name in ("style.css", "app.js"):
        url = re.search(rf'"(/{name}\?v=[0-9a-f]{{12}})"', page.text)[1]
        assert client.get(url).headers["cache-control"] == "no-cache"


def test_old_sections_without_scene_get_named_references(client):
    job = wait(client, upload(client, "/api/stories", "n"))
    db, sid = client.app.state.turns.db, job["story_id"]
    sections = client.app.state.turns.current_sections(sid)
    names = lambda text: [f["name"] for f in named_figures(db, sid, sections, text)]
    assert names("Then Mira laughed.") == ["Mira"]
    assert names("Nobody was there, only a miracle.") == []


# ---- Google sign-in, families and profiles ----
async def fake_google(credential, client_id):
    return credential, credential.split("@")[0]


def signed_in(app, email):
    c = TestClient(app)
    assert c.post("/api/login", json={"credential": email}).status_code == 200
    return c, c.get("/api/me").json()


def play_as(c, emoji):
    c.cookies.set("profile", c.post("/api/profiles", json={"emoji": emoji}).json()["id"])


def family_app(tmp_path, **kw):
    return create_app(config(tmp_path, google_client_id="client", **kw), verify=fake_google)


def test_without_client_id_there_is_no_sign_in(client):
    assert client.post("/api/login", json={"credential": "a@example.org"}).status_code in (404, 405)
    assert client.get("/api/stories").status_code == 200


def test_only_invited_accounts_join_the_family(tmp_path):
    app = family_app(tmp_path)
    with TestClient(app) as anonymous:
        for url in ("/api/stories", "/api/hints/welcome", "/api/me"):
            assert anonymous.get(url).status_code == 401
        parent, me = signed_in(app, "a@example.org")
        assert me["family"]["is_admin"]
        stranger, me = signed_in(app, "x@example.org")
        assert me["family"] is None and me["invites"] == []
        assert stranger.get("/api/stories").status_code == 403
        assert stranger.get("/api/hints/welcome").status_code == 403

        # further accounts can be added at any time, also after being removed
        for email in ("b@example.org", "c@example.org", "b@example.org"):
            assert parent.post("/api/group/invite", json={"email": email.upper()}).status_code == 200
            second, me = signed_in(app, email)
            group_id = me["invites"][0]["group_id"]
            assert second.post("/api/group/join", json={"group_id": group_id}).status_code == 200
            assert not second.get("/api/me").json()["family"]["is_admin"]
            assert second.post("/api/group/invite", json={"email": "x@example.org"}).status_code == 403
            if email.startswith("b") and len(parent.get("/api/me").json()["family"]["members"]) == 2:
                assert parent.post("/api/group/remove", json={"email": email}).status_code == 200
                assert second.get("/api/stories").status_code == 403
        assert parent.get("/api/me").json()["family"]["members"] == [
            "a@example.org", "c@example.org", "b@example.org"]
        assert parent.post("/api/logout").status_code == 200
        assert parent.get("/api/me").status_code == 401


def test_each_profile_has_its_shelf_and_families_are_separate(tmp_path):
    with TestClient(create_app(config(tmp_path))) as before:  # a story from before sign-in was enabled
        old = wait(before, upload(before, "/api/stories", "old"))["story_id"]
    app = family_app(tmp_path, family_signup="open")
    with TestClient(app):
        parent, _ = signed_in(app, "a@example.org")
        assert parent.get("/api/stories").status_code == 403  # no profile chosen yet
        play_as(parent, "🦊")
        fox = parent.cookies["profile"]
        new = wait(parent, upload(parent, "/api/stories", "new"))["story_id"]
        assert {s["id"] for s in parent.get("/api/stories").json()} == {old, new}
        play_as(parent, "🐼")
        assert [s["id"] for s in parent.get("/api/stories").json()] == [old]

        other, _ = signed_in(app, "z@example.org")
        play_as(other, "🦊")
        assert other.get("/api/stories").json() == []
        section = parent.get(f"/api/stories/{new}").json()["sections"][0]
        for story_id in (old, new):
            assert other.get(f"/api/stories/{story_id}").status_code == 404
            assert other.post(f"/api/stories/{story_id}/motif",
                              json={"motif": "dragon", "client_token": "z"}).status_code == 404
        assert other.get(section["audio"]).status_code == 404
        assert other.post(f"/api/sections/{section['id']}/coloring").status_code == 404
        other.cookies.set("profile", fox)  # someone else's profile is worthless
        assert other.get("/api/stories").status_code == 403

        # hiding a profile deletes nothing
        assert parent.post(f"/api/profiles/{fox}", json={"hidden": True}).status_code == 200
        parent.cookies.set("profile", fox)
        assert parent.get("/api/stories").status_code == 403
        play_as(parent, "🦊")  # the animal is free again
        assert parent.post(f"/api/profiles/{fox}", json={"hidden": False}).status_code == 200
        parent.cookies.set("profile", fox)
        assert new in {s["id"] for s in parent.get("/api/stories").json()}


# ---- Endings, cast, settings, picture queue ----

def finish(client, sid, token):
    return client.post(f"/api/stories/{sid}/finish", data={"client_token": token})


def test_finished_story_cannot_be_continued(client, tmp_path):
    job = wait(client, upload(client, "/api/stories", "f1"))
    sid = job["story_id"]
    assert wait(client, finish(client, sid, "f2").json())["status"] == "done"
    story = client.get(f"/api/stories/{sid}").json()
    assert story["finished"] and story["sections"][-1]["question"] == "Ende."
    assert client.get("/api/stories").json()[0]["finished"]
    r = client.post(f"/api/stories/{sid}/recordings", files={"audio": ("a", b"v", "audio/webm")},
                    data={"client_token": "f3"})
    assert r.status_code == 409
    assert len(list(tmp_path.glob("stories/*/recordings/*"))) == 1
    assert client.post(f"/api/stories/{sid}/motif", json={"motif": "dragon", "client_token": "f4"}).status_code == 409
    assert finish(client, sid, "f5").status_code == 409
    # another ending is still an ending
    wait(client, client.post(f"/api/stories/{sid}/rewrite", data={"client_token": "f6"}).json())
    again = client.get(f"/api/stories/{sid}").json()
    assert again["finished"] and again["sections"][-1]["version"] == 2


def test_story_ends_by_itself(tmp_path):
    with TestClient(create_app(config(tmp_path, story_max_sections=2))) as c:
        sid = wait(c, upload(c, "/api/stories", "m1"))["story_id"]
        assert not c.get(f"/api/stories/{sid}").json()["finished"]
        wait(c, upload(c, f"/api/stories/{sid}/recordings", "m2"))
        assert c.get(f"/api/stories/{sid}").json()["finished"]


def test_forgotten_companion_is_asked_for_again(client, tmp_path, monkeypatch):
    from app.providers import fake
    sid = wait(client, upload(client, "/api/stories", "c1"))["story_id"]
    seen = []

    async def forgetful(self, so_far, idea, figures, context=None):
        seen.append(context)
        text = "Mira winks." if "forgotten" in context else "Nobody is here."
        if context["section_number"] < 4:
            text = "Nobody is here."
        return Section("t", text, "?")
    monkeypatch.setattr(fake.FakeStory, "write", forgetful)
    for token in ("c2", "c3", "c4"):
        wait(client, upload(client, f"/api/stories/{sid}/recordings", token))
    # two parts without Mira are fine, in the third she has to come back
    assert [c.get("bring_back") for c in seen] == [None, None, ["Mira"], ["Mira"]]
    assert [c.get("forgotten") for c in seen] == [None, None, None, ["Mira"]]
    assert seen[0]["setting"] and seen[0]["cast_before"][0]["name"] == "Mira"
    assert client.get(f"/api/stories/{sid}").json()["sections"][-1]["text"] == "Mira winks."
    con = sqlite3.connect(tmp_path / "kidstell.db")
    assert con.execute("SELECT COUNT(*) FROM casts WHERE members LIKE '%Mira%'").fetchone()[0] == 4


def test_settings_do_not_repeat():
    for options in premises.CATEGORIES.values():
        assert len(options) >= 20 and len(set(options)) == len(options)
    earlier = []
    for _ in range(20):
        earlier.append(premises.draw(earlier))
    for name in premises.CATEGORIES:
        assert len({p[name] for p in earlier}) == 20, name


def test_long_text_is_read_in_parts():
    text = "\n\n".join(["wort " * 100] * 4)
    assert len(speech_parts(text)) == 4 and "\n\n".join(speech_parts(text)) == text
    one = wav_bytes(b"\x00\x00" * 10)
    with wave.open(io.BytesIO(join_wavs([one, one]))) as w:
        assert w.getnframes() == 20


def test_picture_queue_positions(tmp_path):
    from app.pictures import COLORING, Pictures

    async def scenario():
        queue = Pictures(SimpleNamespace(db=None, storage=None))
        gate, done = asyncio.Event(), []

        async def run(section_id, table):
            await gate.wait()
            done.append(section_id)
        queue.run = run
        queue._start("a", "picture_jobs")
        await asyncio.sleep(0)
        queue._start("b", "picture_jobs")
        queue._start("c", "picture_jobs")
        queue._start("d", COLORING)  # a child is waiting: goes first
        assert [queue.position("a"), queue.position("d", COLORING), queue.position("b"), queue.position("c")] == [0, 1, 2, 3]
        gate.set()
        await queue.worker
        assert done == ["a", "d", "b", "c"] and queue.position("a") is None
    asyncio.run(scenario())


def test_childs_own_world_replaces_the_random_setting(client, tmp_path, monkeypatch):
    from app.providers import fake
    seen = []

    async def writer(self, so_far, idea, figures, context=None):
        seen.append(context.get("setting"))
        return Section("t", "x", "?", setting_used=[] if so_far else ["sky"])
    monkeypatch.setattr(fake.FakeStory, "write", writer)
    sid = wait(client, upload(client, "/api/stories", "o1"))["story_id"]
    wait(client, upload(client, f"/api/stories/{sid}/recordings", "o2"))
    assert set(seen[0]) == set(premises.CATEGORIES)  # everything offered at the start
    assert seen[1] == {"sky": seen[0]["sky"]}  # only what was used stays
