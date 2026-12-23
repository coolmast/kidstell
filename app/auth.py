"""Optional Google sign-in. Adults sign in and form a family; the children pick an animal profile.

Without GOOGLE_CLIENT_ID none of this is active. Accounts and memberships may change; profiles are
only ever hidden, and which family a story belongs to is stored once (append-only)."""
import hashlib
import re
import secrets
import time

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from .config import Config
from .db import DB, new_id, now

SESSION_SECONDS = 180 * 86400
ANIMALS = ("🦊", "🐼", "🐰", "🦁", "🐸", "🐱", "🐶", "🦄", "🐯", "🐨", "🐵", "🐧", "🐙", "🦋", "🐢", "🐬")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,120}\.[^@\s]{2,}$")


async def verify_google(credential: str, client_id: str) -> tuple[str, str]:
    """Checks a Google ID token with Google's tokeninfo service; returns (email, name)."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post("https://oauth2.googleapis.com/tokeninfo", data={"id_token": credential})
        token = r.json() if r.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "google_unreachable")
    if (token.get("aud") != client_id
            or token.get("iss") not in ("accounts.google.com", "https://accounts.google.com")
            or str(token.get("email_verified")) != "true"
            or int(token.get("exp", 0)) < time.time()):
        raise HTTPException(401, "login_failed")
    return token["email"].lower(), token.get("given_name") or token.get("name") or ""


class CredentialIn(BaseModel):
    credential: str


class EmailIn(BaseModel):
    email: str


class GroupIn(BaseModel):
    group_id: str


class ProfileIn(BaseModel):
    emoji: str | None = None
    hidden: bool | None = None


class Auth:
    def __init__(self, config: Config, db: DB, verify=verify_google):
        self.config, self.db, self.verify = config, db, verify
        self.enabled = bool(config.google_client_id)

    # ---- Who is asking? ----
    def session(self, request: Request) -> dict | None:
        token = request.cookies.get("sid")
        if not token:
            return None
        row = self.db.one("SELECT * FROM sessions WHERE token_hash=?", digest(token))
        return row if row and time.time() - row["created"] < SESSION_SECONDS else None

    def user(self, request: Request) -> dict:
        session = self.session(request)
        if not session:
            raise HTTPException(401, "login")
        return session

    def member(self, request: Request) -> dict:
        """The signed-in person together with their family."""
        session = self.user(request)
        row = self.db.one("SELECT m.group_id, g.admin FROM members m JOIN groups g ON g.id=m.group_id "
                          "WHERE m.email=?", session["email"])
        if not row:
            raise HTTPException(403, "no_family")
        return {"email": session["email"], "name": session["name"], **row,
                "is_admin": row["admin"] == session["email"]}

    def admin(self, request: Request) -> dict:
        member = self.member(request)
        if not member["is_admin"]:
            raise HTTPException(403, "admin_only")
        return member

    def profile(self, request: Request) -> dict | None:
        """The child that is playing. None when sign-in is switched off."""
        if not self.enabled:
            return None
        member = self.member(request)
        row = self.db.one("SELECT * FROM profiles WHERE id=? AND group_id=? AND hidden=0",
                          request.cookies.get("profile", ""), member["group_id"])
        if not row:
            raise HTTPException(403, "no_profile")
        return row

    # ---- Which stories? ----
    def first_group(self) -> str | None:
        row = self.db.one("SELECT id FROM groups ORDER BY created_at, rowid LIMIT 1")
        return row["id"] if row else None

    def check_story(self, request: Request, story_id: str):
        """A story of another family does not exist. Stories from before sign-in belong to the first family."""
        if not self.enabled:
            return
        group_id = self.member(request)["group_id"]
        owner = self.db.one("SELECT group_id FROM story_owners WHERE story_id=?", story_id)
        if (owner["group_id"] if owner else self.first_group()) != group_id:
            raise HTTPException(404)

    def own(self, story_id: str, profile: dict | None):
        if profile and not self.db.one("SELECT 1 FROM story_owners WHERE story_id=?", story_id):
            self.db.insert("story_owners", story_id=story_id, group_id=profile["group_id"],
                           profile_id=profile["id"], created_at=now())

    def shelf(self, request: Request) -> list[dict]:
        profile = self.profile(request)
        if not profile:
            return self.db.all("SELECT * FROM stories ORDER BY created_at DESC")
        return self.db.all(
            "SELECT s.* FROM stories s LEFT JOIN story_owners o ON o.story_id=s.id "
            "WHERE o.profile_id=? OR (o.story_id IS NULL AND ?=?) ORDER BY s.created_at DESC",
            profile["id"], profile["group_id"], self.first_group())

    # ---- Families ----
    def may_start_family(self) -> bool:
        return self.config.family_signup == "open" or not self.first_group()

    def new_group(self, email: str):
        group_id = new_id()
        self.db.insert("groups", id=group_id, admin=email, created_at=now())
        self.db.insert("members", email=email, group_id=group_id, created_at=now())

    def me(self, session: dict) -> dict:
        email = session["email"]
        with self.db.lock:
            member = self.db.one("SELECT group_id FROM members WHERE email=?", email)
            invites = self.db.all("SELECT i.group_id, g.admin FROM invites i JOIN groups g ON g.id=i.group_id "
                                  "WHERE i.email=?", email)
            if not member and not invites and self.may_start_family():
                self.new_group(email)
                member = self.db.one("SELECT group_id FROM members WHERE email=?", email)
        if not member:
            return {"email": email, "family": None,
                    "invites": [{"group_id": i["group_id"], "by": i["admin"]} for i in invites]}
        group_id = member["group_id"]
        admin = self.db.one("SELECT admin FROM groups WHERE id=?", group_id)["admin"]
        is_admin = admin == email
        profiles = self.db.all("SELECT id, emoji, hidden FROM profiles WHERE group_id=? "
                               "ORDER BY created_at, rowid", group_id)
        return {"email": email, "family": {
            "admin": admin, "is_admin": is_admin,
            "members": [r["email"] for r in self.db.all(
                "SELECT email FROM members WHERE group_id=? ORDER BY created_at, rowid", group_id)],
            "invites": [r["email"] for r in self.db.all(
                "SELECT email FROM invites WHERE group_id=?", group_id)] if is_admin else [],
            "profiles": [p for p in profiles if is_admin or not p["hidden"]]}}

    # ---- API ----
    def router(self) -> APIRouter:
        api = APIRouter(prefix="/api")
        db = self.db

        @api.post("/login")
        async def login(body: CredentialIn, request: Request, response: Response):
            email, name = await self.verify(body.credential, self.config.google_client_id)
            token = secrets.token_urlsafe(32)
            db.execute("DELETE FROM sessions WHERE created<?", time.time() - SESSION_SECONDS)
            db.insert("sessions", token_hash=digest(token), email=email, name=name, created=time.time())
            https = "https" in (request.url.scheme, request.headers.get("x-forwarded-proto"))
            response.set_cookie("sid", token, max_age=SESSION_SECONDS, httponly=True, samesite="lax",
                                secure=https)
            return {"ok": True}

        @api.post("/logout")
        def logout(request: Request, response: Response):
            db.execute("DELETE FROM sessions WHERE token_hash=?", digest(request.cookies.get("sid", "")))
            response.delete_cookie("sid")
            response.delete_cookie("profile")
            return {"ok": True}

        @api.get("/me")
        def me(request: Request):
            return self.me(self.user(request))

        @api.post("/group/join")
        def join(body: GroupIn, request: Request):
            email = self.user(request)["email"]
            with db.lock:
                if db.one("SELECT 1 FROM members WHERE email=?", email):
                    raise HTTPException(409, "has_family")
                if not db.one("SELECT 1 FROM invites WHERE group_id=? AND email=?", body.group_id, email):
                    raise HTTPException(404, "no_invite")
                db.insert("members", email=email, group_id=body.group_id, created_at=now())
                db.execute("DELETE FROM invites WHERE email=?", email)
            return {"ok": True}

        @api.post("/group/invite")
        def invite(body: EmailIn, request: Request):
            group_id = self.admin(request)["group_id"]
            email = body.email.strip().lower()
            if not EMAIL.match(email):
                raise HTTPException(422, "email")
            with db.lock:
                if db.one("SELECT 1 FROM members WHERE email=?", email):
                    raise HTTPException(409, "has_family")
                db.execute("INSERT OR IGNORE INTO invites(group_id, email, created_at) VALUES(?,?,?)",
                           group_id, email, now())
            return {"ok": True}

        @api.post("/group/remove")
        def remove(body: EmailIn, request: Request):
            """Takes away a membership or an invitation, never any stories."""
            member = self.admin(request)
            email = body.email.strip().lower()
            db.execute("DELETE FROM invites WHERE group_id=? AND email=?", member["group_id"], email)
            if email != member["email"]:
                db.execute("DELETE FROM members WHERE group_id=? AND email=?", member["group_id"], email)
            return {"ok": True}

        @api.post("/group/leave")
        def leave(request: Request):
            member = self.member(request)
            if member["is_admin"]:
                raise HTTPException(409, "admin_stays")
            db.execute("DELETE FROM members WHERE email=?", member["email"])
            return {"ok": True}

        def check_emoji(emoji: str | None, group_id: str, profile_id: str = ""):
            if emoji not in ANIMALS:
                raise HTTPException(422, "emoji")
            if db.one("SELECT 1 FROM profiles WHERE group_id=? AND emoji=? AND id<>? AND hidden=0",
                      group_id, emoji, profile_id):
                raise HTTPException(409, "emoji_taken")

        @api.post("/profiles")
        def create_profile(body: ProfileIn, request: Request):
            group_id = self.member(request)["group_id"]
            with db.lock:
                check_emoji(body.emoji, group_id)
                profile_id = new_id()
                db.insert("profiles", id=profile_id, group_id=group_id, emoji=body.emoji, created_at=now())
            return {"id": profile_id}

        @api.post("/profiles/{profile_id}")
        def change_profile(profile_id: str, body: ProfileIn, request: Request):
            member = self.admin(request)
            with db.lock:
                row = db.one("SELECT * FROM profiles WHERE id=? AND group_id=?", profile_id, member["group_id"])
                if not row:
                    raise HTTPException(404)
                hidden = row["hidden"] if body.hidden is None else int(body.hidden)
                emoji = body.emoji or row["emoji"]
                if not hidden:
                    taken = {r["emoji"] for r in db.all(
                        "SELECT emoji FROM profiles WHERE group_id=? AND id<>? AND hidden=0",
                        member["group_id"], profile_id)}
                    if not body.emoji and emoji in taken:  # restored, but the animal was given away meanwhile
                        emoji = next((a for a in ANIMALS if a not in taken), emoji)
                    check_emoji(emoji, member["group_id"], profile_id)
                db.execute("UPDATE profiles SET emoji=?, hidden=? WHERE id=?", emoji, hidden, profile_id)
            return {"ok": True}

        return api


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
