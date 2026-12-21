"""« En ce moment » des radios de Radio France, sans clé, depuis les données du site radiofrance.fr.

Le format n'est pas documenté : la lecture est volontairement tolérante (plusieurs noms de champs
possibles). La réponse brute reste consultable via /api/stations/<id>/live-raw pour ajuster.
"""
from __future__ import annotations

import logging
import time

import httpx

log = logging.getLogger("onderra.rflive")

SLUGS = {"FRANCEINTER": "franceinter", "FRANCEINFO": "franceinfo", "FRANCECULTURE": "franceculture",
         "FRANCEMUSIQUE": "francemusique", "FIP": "fip", "MOUV": "mouv"}
UA = "Mozilla/5.0 (compatible; Onderra/0.4; +https://github.com/narmod/onderra)"


# identifiants de l'ancien service public « livemeta » (sans clé) : essayé en dernier
LIVEMETA = {"franceinter": 1, "franceinfo": 2, "francemusique": 4, "franceculture": 5, "mouv": 6, "fip": 7}


WORKING: dict[str, str] = {}


def urls(code: str) -> list[str]:
    slug = SLUGS.get(code, code.lower())
    lm = LIVEMETA.get(slug)
    return [f"https://www.radiofrance.fr/{slug}/api/live?",
            f"https://www.radiofrance.fr/api/live-v2/webradios/{slug}",
            f"https://www.radiofrance.fr/{slug}/api/live/webradios/{slug}",
            f"https://www.radiofrance.fr/{slug}/api/live",
            f"https://www.radiofrance.fr/api/live/{slug}",
            f"https://www.radiofrance.fr/{slug}/api/live?webradio={slug}",
            f"https://www.radiofrance.fr/api/v2.1/stations/{slug}/live"] + \
        ([f"https://api.radiofrance.fr/livemeta/pull/{lm}"] if lm else [])


def _client() -> httpx.Client:
    return httpx.Client(timeout=12, follow_redirects=True,
                        headers={"User-Agent": UA, "Accept": "application/json, text/plain, */*"})


def fetch_raw(code: str, client: httpx.Client | None = None) -> dict | None:
    own = client is None
    c = client or _client()
    try:
        cand = urls(code)
        if WORKING.get(code) in cand:  # l'adresse qui a marché la dernière fois d'abord
            cand.insert(0, cand.pop(cand.index(WORKING[code])))
        for u in cand:
            try:
                r = c.get(u)
                if r.status_code == 200:
                    data = r.json()
                    if isinstance(data, dict) and "steps" in data and "levels" in data:
                        data = from_livemeta(data)
                    if isinstance(data, dict) and ("now" in data or "next" in data):
                        WORKING[code] = u
                        return data
            except (httpx.HTTPError, ValueError):
                continue
        return None
    finally:
        if own:
            c.close()


def probe(code: str) -> list[dict]:
    """Diagnostic : ce que répond chaque adresse candidate."""
    out = []
    with _client() as c:
        for u in urls(code):
            try:
                r = c.get(u)
                out.append({"url": u, "status": r.status_code, "type": r.headers.get("content-type"),
                            "final": str(r.url), "head": r.text[:400]})
            except httpx.HTTPError as e:
                out.append({"url": u, "error": str(e)})
    return out


def _text(v) -> str | None:
    if isinstance(v, str):
        return v.strip() or None
    if isinstance(v, dict):
        for k in ("title", "name", "text", "label"):
            if isinstance(v.get(k), str) and v[k].strip():
                return v[k].strip()
    return None


def _image(v, depth: int = 0) -> str | None:
    """Première URL d'image trouvée (visuals, visual, cover, image…)."""
    if depth > 4 or v is None:
        return None
    if isinstance(v, str):
        return v if v.startswith("http") and any(x in v for x in (".jpg", ".jpeg", ".png", ".webp", "/image", "pikapi")) else None
    if isinstance(v, list):
        for x in v:
            img = _image(x, depth + 1)
            if img:
                return img
        return None
    if isinstance(v, dict):
        for k in ("src", "url", "webpSrc", "card", "player", "square", "cover", "visual", "visuals", "image"):
            if k in v:
                img = _image(v[k], depth + 1)
                if img:
                    return img
    return None


def _num(*vals) -> float | None:
    for v in vals:
        if isinstance(v, (int, float)) and v > 1e9:
            return float(v / 1000 if v > 1e12 else v)
    return None


def _people(d: dict) -> str | None:
    for k in ("producer", "producers", "personalities", "hosts", "presenters", "animators"):
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, list):
            names = [_text(x) for x in v]
            names = [n for n in names if n]
            if names:
                return ", ".join(names)
    return None


def parse_step(d) -> dict | None:
    if isinstance(d, list):
        d = d[-1] if d else None
    if not isinstance(d, dict):
        return None
    media = d.get("media") if isinstance(d.get("media"), dict) else {}
    title = _text(d.get("firstLine")) or _text(d.get("title")) or _text(d.get("show"))
    if not title:
        return None
    sub = _text(d.get("secondLine")) or _text(d.get("subtitle"))
    desc = _text(d.get("thirdLine")) or _text(d.get("introduction")) or _text(d.get("standFirst")) or _text(d.get("description"))
    out = {
        "title": title,
        "subtitle": sub if sub != title else None,
        "description": desc if desc not in (title, sub) else None,
        "hosts": _people(d),
        "image": _image(d.get("visuals")) or _image(d.get("visual")) or _image(d.get("cover")) or _image(d.get("image")),
        "start": _num(d.get("startTime"), d.get("start"), media.get("startTime")),
        "end": _num(d.get("endTime"), d.get("end"), media.get("endTime")),
        "url": None,
    }
    for k in ("firstLine", "secondLine"):
        p = d.get(k)
        if isinstance(p, dict) and isinstance(p.get("path"), str) and p["path"]:
            out["url"] = "https://www.radiofrance.fr/" + p["path"].lstrip("/")
            break
    song = d.get("song")
    if isinstance(song, dict):
        artists = song.get("interpreters") or song.get("performers") or []
        artist = ", ".join(a if isinstance(a, str) else (_text(a) or "") for a in artists if a) or None
        out["track"] = {"title": " – ".join(x for x in (artist, _text(song) or _text(song.get("release"))) if x) or title,
                        "image": out["image"]}
    return out


def from_livemeta(raw: dict) -> dict:
    """Format « livemeta » (steps + levels) → {prev, now, next} ; le niveau le plus fin donne le morceau."""
    steps = raw.get("steps") or {}
    out: dict = {}

    def conv(st: dict) -> dict:
        concept = st.get("titleConcept") or st.get("conceptName")
        return {"title": concept or st.get("title"), "secondLine": st.get("title") if concept else None,
                "description": st.get("description") or st.get("expression"), "hosts": st.get("anime") or st.get("producer"),
                "visual": st.get("visual"), "start": st.get("start"), "end": st.get("end"),
                **({"song": {"title": st.get("title"), "interpreters": [st.get("authors") or st.get("performers")]}}
                   if (st.get("authors") or st.get("performers")) and not concept else {})}

    for lvl in raw.get("levels") or []:
        items, pos = lvl.get("items") or [], lvl.get("position")
        if not isinstance(pos, int) or not (0 <= pos < len(items)):
            continue
        for key, i in (("prev", pos - 1), ("now", pos), ("next", pos + 1)):
            if 0 <= i < len(items) and items[i] in steps and key not in out:
                out[key] = conv(steps[items[i]])
        break  # premier niveau = émissions
    return out


def parse(raw: dict) -> dict:
    out = {}
    for key, names in (("now", ("now",)), ("next", ("next",)), ("prev", ("prev", "previous", "before"))):
        for n in names:
            if n in raw:
                step = parse_step(raw[n])
                if step:
                    out[key] = step
                break
    return out


def store(db, station_id: str, live: dict) -> None:
    """Range les émissions précédente / en cours / suivante dans la grille."""
    now = time.time()
    rows = []
    for k in ("prev", "now", "next"):
        it = live.get(k)
        if not it or "track" in it:  # un morceau (FIP…) n'est pas une émission
            continue
        s, e = it.get("start"), it.get("end")
        if not s or not e or e <= s:
            continue
        rows.append((station_id, s, e, it["title"], it.get("subtitle"), it.get("url"), it.get("image"),
                     it.get("description"), it.get("hosts"), "rflive"))
    for r in rows:
        # le direct de radiofrance.fr fait foi : il remplace ce qui chevauche
        db.x("DELETE FROM guide WHERE station_id=? AND start<? AND end>?", (station_id, r[2] - 60, r[1] + 60))
    if rows:
        db.many("INSERT OR REPLACE INTO guide(station_id,start,end,title,subtitle,url,image,description,hosts,source) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
    db.set(f"rflive:{station_id}", {"at": now, **live})
