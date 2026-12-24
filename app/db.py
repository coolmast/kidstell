"""SQLite. Triggers block UPDATE and DELETE on all content tables."""
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

CONTENT_TABLES = ("stories", "recordings", "transcripts", "sections", "audio", "settings",
                  "scenes", "figures", "figure_refs", "images",
                  "story_owners", "casts", "premises", "endings")

SCHEMA = """
CREATE TABLE IF NOT EXISTS stories(
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL, client_token TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS recordings(
  id TEXT PRIMARY KEY, story_id TEXT NOT NULL REFERENCES stories(id),
  path TEXT NOT NULL, mime TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS transcripts(
  id TEXT PRIMARY KEY, recording_id TEXT NOT NULL REFERENCES recordings(id),
  text TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sections(
  id TEXT PRIMARY KEY, story_id TEXT NOT NULL REFERENCES stories(id),
  position INTEGER NOT NULL, version INTEGER NOT NULL,
  title TEXT NOT NULL, text TEXT NOT NULL, question TEXT NOT NULL, idea TEXT NOT NULL,
  provider TEXT NOT NULL, model TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(story_id, position, version));
CREATE TABLE IF NOT EXISTS audio(
  id TEXT PRIMARY KEY, section_id TEXT NOT NULL REFERENCES sections(id),
  path TEXT NOT NULL, spoken_text TEXT NOT NULL,
  provider TEXT NOT NULL, model TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(
  id INTEGER PRIMARY KEY, key TEXT NOT NULL, value TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS scenes(
  section_id TEXT PRIMARY KEY REFERENCES sections(id), scene TEXT NOT NULL, figure_names TEXT NOT NULL);
-- Character sheets: every change is a new row.
CREATE TABLE IF NOT EXISTS figures(
  id TEXT PRIMARY KEY, story_id TEXT NOT NULL REFERENCES stories(id),
  section_id TEXT NOT NULL REFERENCES sections(id), name TEXT NOT NULL, appearance TEXT NOT NULL,
  clothing TEXT NOT NULL, traits TEXT NOT NULL, created_at TEXT NOT NULL,
  appearance_en TEXT NOT NULL DEFAULT '', clothing_en TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS figure_refs(
  id TEXT PRIMARY KEY, figure_id TEXT NOT NULL REFERENCES figures(id), style TEXT NOT NULL,
  path TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, prompt TEXT NOT NULL,
  usage TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS images(
  id TEXT PRIMARY KEY, section_id TEXT NOT NULL REFERENCES sections(id), kind TEXT NOT NULL,
  style TEXT NOT NULL, path TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
  prompt TEXT NOT NULL, usage TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS picture_jobs(
  section_id TEXT PRIMARY KEY REFERENCES sections(id), status TEXT NOT NULL, error TEXT,
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS coloring_jobs(
  section_id TEXT PRIMARY KEY REFERENCES sections(id), status TEXT NOT NULL, error TEXT,
  created_at TEXT NOT NULL);
-- Who is part of the story after a section, the random setting of a story, and sections that end it.
CREATE TABLE IF NOT EXISTS casts(
  section_id TEXT PRIMARY KEY REFERENCES sections(id), members TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS premises(
  story_id TEXT PRIMARY KEY REFERENCES stories(id), data TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS endings(
  section_id TEXT PRIMARY KEY REFERENCES sections(id), created_at TEXT NOT NULL);
-- Accounts (only used with Google sign-in). Profiles are hidden, never deleted.
CREATE TABLE IF NOT EXISTS groups(
  id TEXT PRIMARY KEY, admin TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS members(
  email TEXT PRIMARY KEY, group_id TEXT NOT NULL REFERENCES groups(id), created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS invites(
  group_id TEXT NOT NULL REFERENCES groups(id), email TEXT NOT NULL, created_at TEXT NOT NULL,
  PRIMARY KEY(group_id, email));
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY, email TEXT NOT NULL, name TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS profiles(
  id TEXT PRIMARY KEY, group_id TEXT NOT NULL REFERENCES groups(id), emoji TEXT NOT NULL,
  hidden INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS profiles_no_delete BEFORE DELETE ON profiles
  BEGIN SELECT RAISE(ABORT, 'profiles are never deleted'); END;
CREATE TABLE IF NOT EXISTS story_owners(
  story_id TEXT PRIMARY KEY REFERENCES stories(id), group_id TEXT NOT NULL REFERENCES groups(id),
  profile_id TEXT NOT NULL REFERENCES profiles(id), created_at TEXT NOT NULL);
-- Work queue, not content: the status may change.
CREATE TABLE IF NOT EXISTS jobs(
  id TEXT PRIMARY KEY, story_id TEXT NOT NULL REFERENCES stories(id),
  kind TEXT NOT NULL, recording_id TEXT, motif TEXT, position INTEGER NOT NULL,
  section_id TEXT, status TEXT NOT NULL, error TEXT, client_token TEXT UNIQUE,
  created_at TEXT NOT NULL);
"""


def new_id() -> str:
    return uuid.uuid4().hex


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.con = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA foreign_keys=ON")
        self.con.execute("PRAGMA recursive_triggers=ON")  # also blocks INSERT OR REPLACE
        self.con.executescript(SCHEMA)
        for table in CONTENT_TABLES:
            for op in ("UPDATE", "DELETE"):
                self.con.execute(
                    f"CREATE TRIGGER IF NOT EXISTS {table}_no_{op.lower()} BEFORE {op} ON {table} "
                    f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END")

    def all(self, sql: str, *args) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.con.execute(sql, args).fetchall()]

    def one(self, sql: str, *args) -> dict | None:
        rows = self.all(sql, *args)
        return rows[0] if rows else None

    def insert(self, table: str, **values):
        cols = ",".join(values)
        marks = ",".join("?" * len(values))
        with self.lock:
            self.con.execute(f"INSERT INTO {table}({cols}) VALUES({marks})", tuple(values.values()))

    def execute(self, sql: str, *args):
        with self.lock:
            self.con.execute(sql, args)

    def queue_picture_job(self, table: str, section_id: str):
        with self.lock:
            self.con.execute(
                f"INSERT INTO {table}(section_id, status, created_at) VALUES(?, 'queued', ?) "
                "ON CONFLICT(section_id) DO UPDATE SET status='queued', error=NULL, created_at=excluded.created_at "
                "WHERE status IN ('done','failed')", (section_id, now()))

    def set_picture_job(self, table: str, section_id: str, status: str, error: str | None = None):
        with self.lock:
            self.con.execute(f"UPDATE {table} SET status=?, error=? WHERE section_id=?",
                             (status, error, section_id))

    def update_job(self, job_id: str, **values):
        sets = ",".join(f"{k}=?" for k in values)
        with self.lock:
            self.con.execute(f"UPDATE jobs SET {sets} WHERE id=?", (*values.values(), job_id))
