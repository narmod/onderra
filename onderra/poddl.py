"""Téléchargement des épisodes de podcast (écoute sans internet, « Ma radio », Music Assistant)."""
from __future__ import annotations

import hashlib
import logging
import queue
import threading
import time
from pathlib import Path

import httpx

log = logging.getLogger("onderra.poddl")
EXTS = (".mp3", ".m4a", ".aac", ".ogg", ".opus")


class Downloader:
    def __init__(self, db, root: Path):
        self.db = db
        self.root = root
        self.q: queue.Queue = queue.Queue()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self._loop, name="podcast-dl", daemon=True)
        self.thread.start()

    def enqueue(self, pid: int, guid: str) -> None:
        e = self.db.one("SELECT dl FROM episodes WHERE podcast_id=? AND guid=?", (pid, guid))
        if not e or e["dl"] in ("queued", "downloading", "done"):
            return
        self.db.x("UPDATE episodes SET dl='queued' WHERE podcast_id=? AND guid=?", (pid, guid))
        self.q.put((pid, guid))

    def _loop(self) -> None:
        while True:
            pid, guid = self.q.get()
            try:
                self.download(pid, guid)
            except Exception as ex:  # pragma: no cover
                log.exception("téléchargement %s", guid)
                self.db.x("UPDATE episodes SET dl=? WHERE podcast_id=? AND guid=?", (f"error: {ex}"[:200], pid, guid))

    def path_for(self, pid: int, guid: str, url: str) -> Path:
        ext = next((x for x in EXTS if url.split("?")[0].lower().endswith(x)), ".mp3")
        return self.root / str(pid) / (hashlib.sha1(guid.encode()).hexdigest()[:16] + ext)

    def download(self, pid: int, guid: str) -> None:
        e = self.db.one("SELECT * FROM episodes WHERE podcast_id=? AND guid=?", (pid, guid))
        if not e:
            return
        dest = self.path_for(pid, guid, e["audio_url"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        self.db.x("UPDATE episodes SET dl='downloading' WHERE podcast_id=? AND guid=?", (pid, guid))
        try:
            with httpx.stream("GET", e["audio_url"], timeout=60, follow_redirects=True,
                              headers={"User-Agent": "Onderra/1.0 (podcast)"}) as r:
                r.raise_for_status()
                with open(tmp, "wb") as fh:
                    for chunk in r.iter_bytes(65536):
                        fh.write(chunk)
            tmp.replace(dest)
        except Exception as ex:
            tmp.unlink(missing_ok=True)
            self.db.x("UPDATE episodes SET dl=? WHERE podcast_id=? AND guid=?", (f"error: {ex}"[:200], pid, guid))
            return
        self.db.x("UPDATE episodes SET dl='done', local_file=? WHERE podcast_id=? AND guid=?",
                  (str(dest.relative_to(self.root)), pid, guid))

    def remove(self, pid: int, guid: str) -> None:
        e = self.db.one("SELECT local_file FROM episodes WHERE podcast_id=? AND guid=?", (pid, guid))
        if e and e["local_file"]:
            (self.root / e["local_file"]).unlink(missing_ok=True)
        self.db.x("UPDATE episodes SET dl=NULL, local_file=NULL WHERE podcast_id=? AND guid=?", (pid, guid))

    def auto(self) -> None:
        """Garde les N derniers épisodes de chaque podcast réglé en téléchargement automatique."""
        for p in self.db.q("SELECT id, auto_dl FROM podcasts WHERE auto_dl > 0"):
            eps = self.db.q("SELECT guid, dl FROM episodes WHERE podcast_id=? ORDER BY published DESC", (p["id"],))
            for e in eps[:p["auto_dl"]]:
                if e["dl"] not in ("queued", "downloading", "done"):
                    self.enqueue(p["id"], e["guid"])
            for e in eps[p["auto_dl"]:]:
                if e["dl"] == "done":
                    self.remove(p["id"], e["guid"])

    def size(self) -> int:
        return sum(f.stat().st_size for f in self.root.rglob("*") if f.is_file()) if self.root.exists() else 0
