"""Sources extérieures : annuaire radio-browser, podcasts, grilles, titre en cours."""
from __future__ import annotations

import calendar
import datetime as dt
import logging
import re
import time
import xml.etree.ElementTree as ET

import feedparser
import httpx

from .db import DB
from .tuner import USER_AGENT

log = logging.getLogger("onderra.sources")
HEADERS = {"User-Agent": USER_AGENT}
RB_HOSTS = ["https://all.api.radio-browser.info", "https://de1.api.radio-browser.info",
            "https://fi1.api.radio-browser.info", "https://de2.api.radio-browser.info"]


def client(timeout: float = 15) -> httpx.Client:
    return httpx.Client(headers=HEADERS, timeout=timeout, follow_redirects=True)


# ---------------------------------------------------------------- annuaire
def rb_get(path: str, params: dict | None = None) -> list | dict:
    last: Exception | None = None
    with client() as c:
        for host in RB_HOSTS:
            try:
                r = c.get(host + path, params=params)
                r.raise_for_status()
                return r.json()
            except Exception as e:  # essayer le miroir suivant
                last = e
    raise RuntimeError(f"annuaire radio-browser injoignable : {last}")


def station_from_rb(s: dict) -> dict:
    return {
        "id": s.get("stationuuid"),
        "name": (s.get("name") or "").strip(),
        "url": s.get("url_resolved") or s.get("url"),
        "homepage": s.get("homepage") or "",
        "favicon": s.get("favicon") or "",
        "country": s.get("countrycode") or "",
        "tags": s.get("tags") or "",
        "codec": s.get("codec") or "",
        "bitrate": s.get("bitrate") or 0,
        "votes": s.get("votes") or 0,
        "clicks": s.get("clickcount") or 0,
    }


def directory_search(q: str = "", country: str = "", tag: str = "", limit: int = 60) -> list[dict]:
    params = {"limit": limit, "hidebroken": "true", "order": "clickcount", "reverse": "true"}
    if q:
        params["name"] = q
    if country:
        params["countrycode"] = country
    if tag:
        params["tag"] = tag
    rows = rb_get("/json/stations/search", params)
    seen, out = set(), []
    for s in rows:
        st = station_from_rb(s)
        key = (st["name"].lower(), st["url"])
        if st["url"] and key not in seen:
            seen.add(key)
            out.append(st)
    return out


def directory_click(uuid: str) -> None:
    """Signale l'écoute à radio-browser (aide au classement communautaire)."""
    try:
        rb_get(f"/json/url/{uuid}")
    except Exception:
        pass


# ---------------------------------------------------------------- podcasts
def podcast_search(q: str) -> list[dict]:
    with client() as c:
        r = c.get("https://itunes.apple.com/search",
                  params={"media": "podcast", "term": q, "limit": 30, "country": "FR"})
        r.raise_for_status()
        return [{"title": x.get("collectionName"), "author": x.get("artistName"),
                 "image": x.get("artworkUrl600") or x.get("artworkUrl100"),
                 "feed_url": x.get("feedUrl")} for x in r.json().get("results", []) if x.get("feedUrl")]


def _ts(entry, *keys) -> float | None:
    for k in keys:
        v = entry.get(k)
        if v:
            return float(calendar.timegm(v))
    return None


def _duration(v) -> float | None:
    if not v:
        return None
    try:
        parts = [float(p) for p in str(v).split(":")]
    except ValueError:
        return None
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return sec


def refresh_podcast(db: DB, pid: int) -> int:
    p = db.one("SELECT * FROM podcasts WHERE id=?", (pid,))
    if not p:
        return 0
    try:
        with client(25) as c:
            r = c.get(p["feed_url"])
            r.raise_for_status()
        f = feedparser.parse(r.content)
    except Exception as e:
        db.x("UPDATE podcasts SET error=?, updated=? WHERE id=?", (str(e)[:200], time.time(), pid))
        return 0
    feed = f.feed
    img = (feed.get("image") or {}).get("href") or (feed.get("itunes_image") or {}).get("href")
    db.x("UPDATE podcasts SET title=?, author=?, image=?, description=?, updated=?, error=NULL WHERE id=?",
         (feed.get("title") or p["feed_url"], feed.get("author") or feed.get("itunes_author"),
          img, strip_html(feed.get("summary") or "")[:600], time.time(), pid))
    rows = []
    for e in f.entries[:300]:
        audio = next((l.get("href") for l in e.get("links", [])
                      if l.get("rel") == "enclosure" and (l.get("type", "").startswith("audio")
                                                          or l.get("href", "").split("?")[0].endswith((".mp3", ".m4a", ".aac", ".ogg", ".opus")))), None)
        if not audio:
            continue
        guid = e.get("id") or audio
        eimg = (e.get("image") or {}).get("href") if isinstance(e.get("image"), dict) else None
        rows.append((pid, guid, e.get("title"), _ts(e, "published_parsed", "updated_parsed"), audio,
                     _duration(e.get("itunes_duration")), strip_html(e.get("summary") or "")[:1500], eimg))
    db.many("INSERT OR REPLACE INTO episodes(podcast_id,guid,title,published,audio_url,duration,description,image) "
            "VALUES(?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def strip_html(s: str) -> str:
    s = re.sub(r"<br\s*/?>|</p>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


# ---------------------------------------------------------------- grilles
RF_STATIONS = {
    "FRANCEINTER": ["france inter"],
    "FRANCEINFO": ["franceinfo", "france info"],
    "FRANCECULTURE": ["france culture"],
    "FRANCEMUSIQUE": ["france musique"],
    "FIP": ["fip"],
    "MOUV": ["mouv"],
}


def guess_radiofrance(name: str) -> str | None:
    n = re.sub(r"\(.*?\)", "", name.lower()).replace("-", " ")
    n = re.sub(r"\s+", " ", n).strip()
    for code, keys in RF_STATIONS.items():
        if n in keys:
            return code
    return None


RF_QUERY = """query Grid($start: Int!, $end: Int!, $station: StationsEnum!) {
  grid(start: $start, end: $end, station: $station, includeTracks: false) {
    ... on DiffusionStep { start end diffusion { title standFirst url show { title } } }
    ... on BlankStep { start end title }
  }
}"""


def fetch_radiofrance(token: str, code: str, start: float, end: float) -> list[dict]:
    with client(20) as c:
        r = c.post("https://openapi.radiofrance.fr/v1/graphql", params={"x-token": token},
                   json={"query": RF_QUERY, "variables": {"start": int(start), "end": int(end), "station": code}})
        r.raise_for_status()
        data = r.json()
    if data.get("errors"):
        raise RuntimeError(data["errors"][0].get("message", "erreur API Radio France"))
    out = []
    for step in (data.get("data") or {}).get("grid") or []:
        d = step.get("diffusion") or {}
        show = (d.get("show") or {}).get("title")
        title = show or d.get("title") or step.get("title")
        if not title or not step.get("start"):
            continue
        sub = d.get("title") if show and d.get("title") != show else d.get("standFirst")
        out.append({"start": float(step["start"]), "end": float(step["end"]), "title": title,
                    "subtitle": (sub or "")[:300], "url": d.get("url")})
    return out


ISO_DUR = re.compile(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?")


def parse_iso_duration(s: str) -> float:
    m = ISO_DUR.fullmatch(s.strip())
    if not m:
        return 0.0
    d, h, mi, se = (float(x) if x else 0.0 for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se


def parse_spi(xml: bytes) -> list[dict]:
    """Programme Information RadioDNS (ETSI TS 102 818), quelle que soit la version."""
    root = ET.fromstring(xml)
    out = []
    for prog in root.iter():
        if not prog.tag.endswith("programme"):
            continue
        names = {}
        t_el = None
        for ch in prog.iter():
            tag = ch.tag.rsplit("}", 1)[-1]
            if tag in ("longName", "mediumName", "shortName") and ch.text and tag not in names:
                names[tag] = ch.text.strip()
            if tag == "time" and t_el is None and ch.get("time"):
                t_el = ch
        title = names.get("longName") or names.get("mediumName") or names.get("shortName")
        if not title or t_el is None:
            continue
        try:
            start = dt.datetime.fromisoformat(t_el.get("time").replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        dur = parse_iso_duration(t_el.get("duration") or "PT0M") or 1800
        out.append({"start": start, "end": start + dur, "title": title, "subtitle": "", "url": None})
    return out


LOG_MAX = 300


def guide_log(db: DB, station: dict, provider: str | None, count: int, error: str | None = None, step: str | None = None) -> None:
    """Journal des lectures de grille (Admin › Journal des grilles), pour savoir ce qui manque et pourquoi."""
    log = db.get("guide_log", [])
    log.append({"at": time.time(), "sid": station["id"], "name": station.get("name"), "provider": provider or "auto",
                "count": count, "error": error, "step": step})
    db.set("guide_log", log[-LOG_MAX:])


def refresh_guide_status(db: DB, station: dict, settings: dict) -> int | str:
    """Rafraîchit la grille d'une radio, essaie une autre source si rien n'est trouvé, et note tout."""
    prov = station.get("guide_provider")
    try:
        n = refresh_guide(db, station, settings)
        err = None
    except Exception as e:
        n, err = 0, str(e) or e.__class__.__name__
    guide_log(db, station, prov or "tunein", n, err, "lecture")
    if not n and prov in (None, "tunein"):
        # rien via TuneIn : chercher la radio sur myTuner (grille de la semaine), puis garder cette source
        from . import mytuner
        notes = []
        try:
            url = mytuner.discover(station["name"], log=notes.append)
        except Exception as e:
            url, notes = None, notes + [str(e)]
        if url:
            db.x("UPDATE stations SET guide_provider='mytuner', guide_ref=? WHERE id=?", (url, station["id"]))
            st2 = {**station, "guide_provider": "mytuner", "guide_ref": url}
            try:
                n, err = refresh_guide(db, st2, settings), None
            except Exception as e:
                n, err = 0, str(e) or e.__class__.__name__
            guide_log(db, station, "mytuner", n, err, f"source trouvée automatiquement : {url}")
        else:
            guide_log(db, station, "mytuner", 0, "radio introuvable sur myTuner" + (" (" + "; ".join(notes[:3]) + ")" if notes else ""),
                      "recherche d'une autre source")
    st_now = db.one("SELECT guide_provider, guide_ref, logo, favicon FROM stations WHERE id=?", (station["id"],)) or {}
    if n and st_now.get("guide_provider") == "mytuner" and not (st_now.get("logo") or st_now.get("favicon")):
        from . import mytuner
        lg = mytuner.logo(st_now.get("guide_ref") or "")
        if lg:  # pas de logo trouvé ailleurs : celui de la page myTuner
            db.x("UPDATE stations SET favicon=? WHERE id=?", (lg, station["id"]))
    if err and not n:
        db.set(f"guide_status:{station['id']}", {"at": time.time(), "count": 0, "error": err})
        return f"erreur : {err}"
    db.set(f"guide_status:{station['id']}", {"at": time.time(), "count": n,
                                              **({} if n else {"error": "aucune émission trouvée : nouvel essai dans 30 min"})})
    return n


def refresh_guide(db: DB, station: dict, settings: dict, days: int = 2) -> int:
    prov, ref = station.get("guide_provider"), station.get("guide_ref")
    now = time.time()
    start = now - 6 * 3600
    end = now + days * 86400
    if prov == "radiofrance" and settings.get("radiofrance_token") and ref:
        items = fetch_radiofrance(settings["radiofrance_token"], ref, start, end)
    elif prov == "radiofrance" and ref:
        # sans clé : la page « grille des programmes » du site radiofrance.fr
        from zoneinfo import ZoneInfo
        from . import webgrids
        items = webgrids.fetch_radiofrance_site(ref, ZoneInfo(settings.get("timezone") or "Europe/Paris"))
        prov = "rfsite"
        if items:
            start = min(start, items[0]["start"])
            end = max(end, items[-1]["end"])
    elif prov in ("tunein", None):
        # sans clé Radio France, ou pour toute autre radio : grille TuneIn
        from zoneinfo import ZoneInfo
        from . import tunein
        gid = db.get(f"tunein:{station['id']}")
        if not gid:
            gid = tunein.search(station["name"])
            if not gid:
                return 0
            db.set(f"tunein:{station['id']}", gid)
        items = tunein.fetch(gid, ZoneInfo(settings.get("timezone") or "Europe/Paris"))
        prov = "tunein"
        if items:
            start = min(start, items[0]["start"])
            end = max(end, items[-1]["end"])
    elif prov == "web" and ref:
        from zoneinfo import ZoneInfo
        from . import webgrids
        items = webgrids.fetch(ref, ZoneInfo(settings.get("timezone") or "Europe/Paris"))
        if items:
            start = min(start, min(i["start"] for i in items))
            end = max(end, max(i["end"] for i in items))
    elif prov == "mytuner" and ref:
        from zoneinfo import ZoneInfo
        from . import mytuner
        items = mytuner.fetch(ref, ZoneInfo(settings.get("timezone") or "Europe/Paris"))
        if items:
            start = min(start, items[0]["start"])
            end = max(end, items[-1]["end"])
    elif prov == "scraper":
        from zoneinfo import ZoneInfo
        from . import scraper
        cfg = db.get(f"scraper:{station['id']}")
        if not cfg:
            return 0
        items = scraper.fetch(cfg, ZoneInfo(settings.get("timezone") or "Europe/Paris"))
        if items:
            start = min(start, items[0]["start"])
            end = max(end, max(i["end"] for i in items))
    elif prov == "spi" and ref:
        items = []
        for day in range(-1, days):
            url = ref.replace("{date}", time.strftime("%Y%m%d", time.localtime(now + day * 86400)))
            with client(20) as c:
                r = c.get(url)
                if r.status_code == 200:
                    items += parse_spi(r.content)
            if "{date}" not in ref:
                break
    else:
        return 0
    db.x("DELETE FROM guide WHERE station_id=? AND start>=? AND start<?", (station["id"], start, end))
    if not items:
        return 0
    db.many("INSERT OR REPLACE INTO guide(station_id,start,end,title,subtitle,url,image,description,hosts,source) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            [(station["id"], i["start"], i["end"], i["title"], i.get("subtitle"), i.get("url"), i.get("image"),
              i.get("description"), i.get("hosts"), prov) for i in items])
    return len(items)


# ---------------------------------------------------------------- titre en cours (ICY)
def icy_title(url: str, timeout: float = 8.0) -> str | None:
    """Lit un seul bloc de métadonnées ICY (StreamTitle) sans garder la connexion."""
    try:
        with httpx.Client(headers={**HEADERS, "Icy-MetaData": "1"}, timeout=timeout,
                          follow_redirects=True) as c, c.stream("GET", url) as r:
            metaint = int(r.headers.get("icy-metaint", "0"))
            if not metaint:
                return None
            buf = b""
            for chunk in r.iter_bytes():
                buf += chunk
                if len(buf) > metaint:
                    ln = buf[metaint] * 16
                    if ln == 0:
                        return None
                    if len(buf) >= metaint + 1 + ln:
                        meta = buf[metaint + 1: metaint + 1 + ln].rstrip(b"\0").decode("utf-8", "replace")
                        m = re.search(r"StreamTitle='(.*?)';", meta)
                        return m.group(1).strip() if m and m.group(1).strip() else None
                if len(buf) > metaint + 4096 + 64 * 1024:
                    return None
    except Exception:
        return None
    return None
