"""Optional expiry of the children's voice recordings (RECORDING_RETENTION).

Only the recorded audio files are removed. Database rows, transcripts, stories, read-aloud audio and
pictures stay."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from .turns import ACTIVE

log = logging.getLogger("kidstell")
EVERY = 10 * 60


def purge(db, storage, max_age: timedelta, now: datetime | None = None) -> int:
    cutoff = (now or datetime.now(timezone.utc)) - max_age
    # a recording that is being worked on right now is picked up by a later run
    busy = {r["recording_id"] for r in db.all(
        f"SELECT recording_id FROM jobs WHERE status IN ({','.join('?' * len(ACTIVE))})", *ACTIVE)}
    removed = 0
    for rec in db.all("SELECT id, path, created_at FROM recordings"):
        path = storage.path(rec["path"])
        if rec["id"] not in busy and datetime.fromisoformat(rec["created_at"]) <= cutoff and path.exists():
            path.unlink()
            removed += 1
    return removed


async def run(db, storage, max_age: timedelta):
    while True:
        try:
            if removed := purge(db, storage, max_age):
                log.warning("retention: removed %d voice recording(s)", removed)
        except Exception:
            log.exception("retention")
        await asyncio.sleep(EVERY)
