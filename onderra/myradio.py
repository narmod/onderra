"""« Ma radio » : des radios à vous qui enchaînent émissions enregistrées, épisodes de podcast et directs.

Une radio = une liste d'éléments, dans l'ordre choisi (l'heure de diffusion d'origine ne compte pas) :
  {"type": "rec", "id": 12}                          un enregistrement précis
  {"type": "show", "show_id": 3}                     le dernier enregistrement (non écouté) d'une émission préférée
  {"type": "podcast", "podcast_id": 4}               le dernier épisode (non écouté) d'un podcast
  {"type": "episode", "podcast_id": 4, "guid": "…"}  un épisode précis
  {"type": "live", "station_id": "…", "minutes": 30} le direct d'une radio pendant N minutes
"""
from __future__ import annotations

import subprocess
import time
import uuid

KEY = "myradios"


def load(db) -> list[dict]:
    return db.get(KEY, [])


def save(db, radios: list[dict]) -> list[dict]:
    clean = []
    for r in radios:
        items = []
        for it in r.get("items") or []:
            t = it.get("type")
            if t == "rec" and it.get("id"):
                items.append({"type": t, "id": int(it["id"])})
            elif t == "show" and it.get("show_id"):
                items.append({"type": t, "show_id": int(it["show_id"])})
            elif t == "podcast" and it.get("podcast_id"):
                items.append({"type": t, "podcast_id": int(it["podcast_id"])})
            elif t == "episode" and it.get("podcast_id") and it.get("guid"):
                items.append({"type": t, "podcast_id": int(it["podcast_id"]), "guid": str(it["guid"])})
            elif t == "live" and it.get("station_id"):
                items.append({"type": t, "station_id": str(it["station_id"]), "minutes": max(1, min(600, int(it.get("minutes") or 30)))})
        clean.append({"id": r.get("id") or uuid.uuid4().hex[:8], "name": (r.get("name") or "Ma radio").strip()[:60],
                      "skip_heard": bool(r.get("skip_heard", True)), "items": items})
    db.set(KEY, clean)
    return clean


def get(db, rid: str) -> dict | None:
    return next((r for r in load(db) if r["id"] == rid), None)


def _progress(db, key: str) -> dict | None:
    return db.one("SELECT position, duration, done FROM progress WHERE item=?", (key,))


def _rec_entry(db, r: dict) -> dict:
    p = _progress(db, f"rec:{r['id']}")
    art = db.one("SELECT name, logo, favicon FROM stations WHERE id=?", (r["station_id"],)) or {}
    return {"kind": "rec", "url": f"api/recordings/{r['id']}/audio", "file": r["file"], "title": r["title"],
            "sub": f"{art.get('name') or ''} · {time.strftime('%d/%m %H:%M', time.localtime(r['start']))}",
            "art": art.get("logo") or art.get("favicon"), "key": f"rec:{r['id']}", "duration": r["end"] - r["start"],
            "position": p["position"] if p and not p["done"] else 0, "heard": bool(p and p["done"])}


def _ep_entry(db, e: dict) -> dict:
    p = _progress(db, f"ep:{e['podcast_id']}:{e['guid']}")
    pod = db.one("SELECT title, image FROM podcasts WHERE id=?", (e["podcast_id"],)) or {}
    from urllib.parse import quote
    local = e.get("dl") == "done" and e.get("local_file")
    return {"kind": "episode", "file_pod": e["local_file"] if local else None,
            "url": f"api/podcasts/{e['podcast_id']}/audio?guid={quote(e['guid'], safe='')}" if local else e["audio_url"], "title": e["title"], "sub": pod.get("title") or "",
            "art": e.get("image") or pod.get("image"), "key": f"ep:{e['podcast_id']}:{e['guid']}",
            "duration": e.get("duration"), "position": p["position"] if p and not p["done"] else 0,
            "heard": bool(p and p["done"])}


def resolve(db, radio: dict) -> list[dict]:
    """Liste jouable : chaque règle remplacée par l'élément concret du moment."""
    out = []
    for it in radio["items"]:
        e = None
        t = it["type"]
        if t == "rec":
            r = db.one("SELECT * FROM recordings WHERE id=? AND status='done'", (it["id"],))
            e = _rec_entry(db, r) if r else None
        elif t == "show":
            rows = db.q("SELECT * FROM recordings WHERE show_id=? AND status='done' ORDER BY start DESC LIMIT 10", (it["show_id"],))
            ents = [_rec_entry(db, r) for r in rows]
            e = next((x for x in ents if not x["heard"]), None) or (None if radio["skip_heard"] else (ents[0] if ents else None))
        elif t == "podcast":
            rows = db.q("SELECT * FROM episodes WHERE podcast_id=? ORDER BY published DESC LIMIT 10", (it["podcast_id"],))
            ents = [_ep_entry(db, r) for r in rows if r.get("audio_url")]
            e = next((x for x in ents if not x["heard"]), None) or (None if radio["skip_heard"] else (ents[0] if ents else None))
        elif t == "episode":
            r = db.one("SELECT * FROM episodes WHERE podcast_id=? AND guid=?", (it["podcast_id"], it["guid"]))
            e = _ep_entry(db, r) if r else None
        elif t == "live":
            st = db.one("SELECT * FROM stations WHERE id=?", (it["station_id"],))
            if st:
                e = {"kind": "live", "station_id": st["id"], "title": f"{st['name']} en direct", "sub": f"{it['minutes']} min",
                     "art": st.get("logo") or st.get("favicon"), "minutes": it["minutes"], "duration": it["minutes"] * 60,
                     "key": None, "heard": False}
        if e is None or (radio["skip_heard"] and e.get("heard") and t in ("rec", "episode")):
            continue
        out.append(e)
    return out


CODECS = {"mp3": ["-c:a", "libmp3lame", "-b:a", "128k", "-ar", "44100", "-ac", "2", "-f", "mp3"],
          "adts": ["-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-f", "adts"]}


def stream(core, radio: dict, codec: str = "mp3", on_item=None, stop=None):
    """Flux continu de toute la radio (MP3 pour Music Assistant, VLC, enceintes ; AAC pour Plex) : un ffmpeg par élément."""
    for e in resolve(core.db, radio):
        if stop is not None and stop.is_set():
            return
        if on_item:
            on_item(e)
        if e["kind"] == "live":
            src = ["-i", f"http://127.0.0.1:{core.port}/api/stations/{e['station_id']}/stream.ts", "-t", str(e["minutes"] * 60)]
        elif e["kind"] == "rec":
            src = ["-i", str(core.data / "recordings" / e["file"])]
        elif e.get("file_pod"):
            src = ["-i", str(core.poddl.root / e["file_pod"])]
        else:
            src = ["-i", e["url"]]
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-re", *src, "-vn", "-af", "afade=t=in:d=1.5",
               *CODECS[codec], "-"]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        try:
            while True:
                chunk = proc.stdout.read(16384 if codec == "mp3" else 4096)
                if not chunk:
                    break
                yield chunk
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
