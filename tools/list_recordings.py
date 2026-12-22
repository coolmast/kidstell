"""Lists recordings with their transcript (TSV), a starting point for comparing speech-to-text engines.
Usage: python tools/list_recordings.py <DATA_DIR>"""
import sqlite3
import sys
from pathlib import Path

con = sqlite3.connect(f"file:{Path(sys.argv[1]) / 'kidstell.db'}?mode=ro", uri=True)
print("file\tprovider\tmodel\ttranscript")
for row in con.execute("SELECT r.path, t.provider, t.model, t.text FROM recordings r "
                       "LEFT JOIN transcripts t ON t.recording_id = r.id ORDER BY r.created_at"):
    print("\t".join(" ".join(str(v or "").split()) for v in row))
