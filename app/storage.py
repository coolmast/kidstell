"""Files below DATA_DIR. Writes are atomic and never overwrite."""
import os
import tempfile
from pathlib import Path


class Storage:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def write_new(self, rel: str, data: bytes) -> str:
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.link(tmp, target)  # fails if the target already exists
        finally:
            os.unlink(tmp)
        return rel

    def path(self, rel: str) -> Path:
        return self.root / rel
