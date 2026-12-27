"""Sources extérieures : annuaire radio-browser, podcasts, grilles, titre en cours."""
from __future__ import annotations

import calendar
import datetime as dt
import logging
import re
import threading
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


def directory_search(q: str = "", country: str = "", tag: str = "", limit: int = 150) -> list[dict]:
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


def probe(url: str, timeout: float = 8) -> str | None:
    """None si le flux envoie du son, sinon la raison (adresse bloquée par le DNS, refus, erreur HTTP…)."""
    from .tuner import explain_error
    try:
        with httpx.stream("GET", url, headers={"User-Agent": "Onderra", "Icy-MetaData": "0"}, timeout=timeout,
                          follow_redirects=True) as r:
            if r.status_code >= 400:
                return f"le flux répond {r.status_code}"
            got = 0
            for chunk in r.iter_bytes():
                got += len(chunk)
                if got > 4000:
                    return None
            return "le flux ne renvoie rien"
    except httpx.ConnectError as e:
        return explain_error(url, f"connexion impossible : Connection refused ({e})")
    except httpx.TimeoutException:
        return "le flux ne répond pas (délai dépassé)"
    except Exception as e:
        return str(e)[:150] or e.__class__.__name__


def directory_click(uuid: str) -> None:
    """Signale l'écoute à radio-browser (aide au classement communautaire)."""
    try:
        rb_get(f"/json/url/{uuid}")
    except Exception:
        pass


# ---------------------------------------------------------------- podcasts
def _norm_title(t: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "", t)


def _podcastindex_headers(settings: dict) -> dict | None:
    key, secret = settings.get("podcastindex_key"), settings.get("podcastindex_secret")
    if not key or not secret:
        return None
    import hashlib
    now = str(int(time.time()))
    return {"X-Auth-Key": key, "X-Auth-Date": now, "User-Agent": "Onderra/1.0",
            "Authorization": hashlib.sha1((key + secret + now).encode()).hexdigest()}


def podcastindex_search(q: str, settings: dict) -> list[dict]:
    h = _podcastindex_headers(settings)
    if not h:
        return []
    with client() as c:
        r = c.get("https://api.podcastindex.org/api/1.0/search/byterm", params={"q": q, "max": 60}, headers=h)
        r.raise_for_status()
    return [{"title": x.get("title"), "author": x.get("author"), "image": x.get("artwork") or x.get("image"),
             "feed_url": x.get("url"), "itunes_id": str(x.get("itunesId") or ""), "source": "Podcast Index"}
            for x in r.json().get("feeds", []) if x.get("url")]


def podcastindex_by_itunes(itunes_id: str, settings: dict) -> str | None:
    h = _podcastindex_headers(settings)
    if not h:
        return None
    with client() as c:
        r = c.get("https://api.podcastindex.org/api/1.0/podcasts/byitunesid", params={"id": itunes_id}, headers=h)
    if r.status_code != 200:
        return None
    return ((r.json() or {}).get("feed") or {}).get("url") or None


def fyyd_search(q: str) -> list[dict]:
    """Annuaire libre fyyd (sans clé) : retrouve beaucoup de flux absents d'Apple, dont Radio France."""
    with client() as c:
        r = c.get("https://api.fyyd.de/0.2/search/podcast", params={"title": q, "count": 50})
        r.raise_for_status()
    return [{"title": x.get("title"), "author": x.get("author"), "image": x.get("imgURL") or x.get("layoutImageURL"),
             "feed_url": x.get("xmlURL"), "source": "fyyd"} for x in (r.json().get("data") or []) if x.get("xmlURL")]


def find_feed(title: str, itunes_id: str | None, settings: dict) -> str | None:
    """Flux RSS d'un podcast qu'Apple liste sans adresse de flux (cas de Radio France)."""
    if itunes_id:
        try:
            u = podcastindex_by_itunes(itunes_id, settings)
            if u:
                return u
        except Exception:
            pass
    try:
        want = _norm_title(title)
        for x in fyyd_search(title):
            if _norm_title(x["title"]) == want:
                return x["feed_url"]
    except Exception:
        pass
    return None


def podcast_search(q: str, settings: dict | None = None) -> list[dict]:
    """Recherche fusionnée : Apple Podcasts, fyyd, Podcast Index (si clé) ; sans doublon, flux retrouvé si Apple n'en donne pas."""
    settings = settings or {}
    out: list[dict] = []
    errors = []
    try:
        with client() as c:
            r = c.get("https://itunes.apple.com/search", params={"media": "podcast", "term": q, "limit": 200, "country": "FR"})
            r.raise_for_status()
        apple = r.json().get("results", [])
    except Exception as e:
        apple, errors = [], [f"Apple : {e}"]
    others: list[dict] = []
    for fn in (lambda: fyyd_search(q), lambda: podcastindex_search(q, settings)):
        try:
            others += fn()
        except Exception as e:
            errors.append(str(e)[:80])
    by_title = {}
    for x in others:
        by_title.setdefault(_norm_title(x["title"]), x)
    seen = set()
    for x in apple:
        title = x.get("collectionName") or ""
        feed = x.get("feedUrl") or (by_title.get(_norm_title(title)) or {}).get("feed_url")
        item = {"title": title, "author": x.get("artistName"), "image": x.get("artworkUrl600") or x.get("artworkUrl100"),
                "feed_url": feed, "itunes_id": str(x.get("collectionId") or ""), "source": "Apple"}
        out.append(item)
        seen.add(_norm_title(title))
    for x in others:
        k = _norm_title(x["title"])
        if k not in seen:
            seen.add(k)
            out.append(x)
    if not out and errors:
        raise RuntimeError("; ".join(errors))
    return out


# grandes catégories d'Apple Podcasts (classements France)
PODCAST_GENRES = [("", "Tout"), ("1489", "Actualités"), ("1324", "Société"), ("1303", "Humour"), ("1487", "Histoire"),
                  ("1533", "Sciences"), ("1301", "Arts & culture"), ("1488", "Faits divers"), ("1545", "Sport"),
                  ("1310", "Musique"), ("1483", "Fiction"), ("1304", "Éducation"), ("1321", "Économie"),
                  ("1512", "Santé"), ("1318", "Technologie"), ("1305", "Enfants")]
_TOP_CACHE: dict[str, tuple[float, list]] = {}


def podcast_top(genre: str = "", limit: int = 50) -> list[dict]:
    """Classement des podcasts les plus écoutés en France (Apple Podcasts), avec leur flux RSS."""
    genre = genre if genre.isdigit() else ""
    hit = _TOP_CACHE.get(genre)
    if hit and time.time() - hit[0] < 6 * 3600:
        return hit[1]
    url = f"https://itunes.apple.com/fr/rss/toppodcasts/limit={limit}" + (f"/genre={genre}" if genre else "") + "/json"
    with client() as c:
        r = c.get(url)
        r.raise_for_status()
        entries = (r.json().get("feed") or {}).get("entry") or []
        if isinstance(entries, dict):
            entries = [entries]
        ids = [((e.get("id") or {}).get("attributes") or {}).get("im:id") for e in entries]
        ids = [i for i in ids if i]
        feeds = {}
        for k in range(0, len(ids), 50):
            lr = c.get("https://itunes.apple.com/lookup", params={"id": ",".join(ids[k:k + 50]), "entity": "podcast", "country": "FR"})
            if lr.status_code == 200:
                for x in lr.json().get("results", []):
                    feeds[str(x.get("collectionId"))] = x
    out = []
    for rank, i in enumerate(ids, 1):
        x = feeds.get(i)
        e = next((e for e in entries if ((e.get("id") or {}).get("attributes") or {}).get("im:id") == i), {})
        title = (x or {}).get("collectionName") or (e.get("im:name") or {}).get("label")
        imgs = e.get("im:image") or []
        out.append({"rank": rank, "title": title, "author": (x or {}).get("artistName") or (e.get("im:artist") or {}).get("label"),
                    "image": (x or {}).get("artworkUrl600") or (imgs[-1].get("label") if imgs else None),
                    "feed_url": (x or {}).get("feedUrl"), "itunes_id": i, "genre": (x or {}).get("primaryGenreName")})
    _TOP_CACHE[genre] = (time.time(), out)
    return out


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
    # mise à jour sans perdre les épisodes téléchargés (local_file, dl)
    db.many("INSERT INTO episodes(podcast_id,guid,title,published,audio_url,duration,description,image) "
            "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(podcast_id,guid) DO UPDATE SET title=excluded.title, "
            "published=excluded.published, audio_url=excluded.audio_url, duration=excluded.duration, "
            "description=excluded.description, image=excluded.image", rows)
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


_guide_locks: dict[str, threading.Lock] = {}
_guide_locks_guard = threading.Lock()


def refresh_guide_status(db: DB, station: dict, settings: dict) -> int | str:
    """Une seule recherche à la fois par radio : deux recherches mêlées écrasaient un bon résultat par un échec."""
    with _guide_locks_guard:
        lock = _guide_locks.setdefault(station["id"], threading.Lock())
    if not lock.acquire(blocking=False):
        return "déjà en cours"
    try:
        fresh = db.one("SELECT * FROM stations WHERE id=?", (station["id"],))
        return _refresh_guide_status(db, dict(fresh) if fresh else station, settings)
    finally:
        lock.release()


def _refresh_guide_status(db: DB, station: dict, settings: dict) -> int | str:
    """Rafraîchit la grille d'une radio, essaie une autre source si rien n'est trouvé, et note tout."""
    prov = station.get("guide_provider")
    from . import sdr
    if sdr.unnamed(station.get("name")) and not prov:
        # « FM 97.3 » : pas encore de nom RDS, inutile de chercher une grille
        db.set(f"guide_status:{station['id']}", {"at": time.time(), "count": 0, "error": "nom provisoire (en attente du nom RDS)"})
        return 0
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
            url = mytuner.discover(station["name"], log=notes.append, db=db)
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
    if not n:
        # la grille déjà en base compte : on n'affiche pas « rien trouvé » s'il reste des émissions à venir
        up = db.one("SELECT COUNT(*) AS c FROM guide WHERE station_id=? AND end>?", (station["id"], time.time()))
        if up and up["c"]:
            n = up["c"]
    db.set(f"guide_status:{station['id']}", {"at": time.time(), "count": n,
                                              **({} if n else {"error": "aucune émission trouvée : nouvel essai dans 30 min"})})
    return n


SITE_FIRST_SKIP = ("radiofrance", "scraper", "spi")


def site_grid(db: DB, station: dict, settings: dict) -> list[dict]:
    """Grille lue sur le site de la radio (module autogrid), si la radio a un site et que c'est activé."""
    if station.get("guide_provider") in SITE_FIRST_SKIP:
        return []
    if settings.get("site_grids") is False:
        return []
    from zoneinfo import ZoneInfo
    from . import autogrid
    notes: list[str] = []
    try:
        items = autogrid.fetch(db, station, ZoneInfo(settings.get("timezone") or "Europe/Paris"), log=notes.append)
    except Exception as e:
        items, notes = [], notes + [f"{e.__class__.__name__}: {e}"]
    cfg = db.get(f"autogrid:{station['id']}") or {}
    now = time.time()
    if items and not any(i["start"] <= now < i["end"] for i in items):
        # la page du site ne couvre pas ce moment (onglet du jour absent…) : on garde l'autre source
        notes.append("la grille du site ne couvre pas l'heure actuelle")
        items = []
    if items:
        guide_log(db, station, "site", len(items), None, f"site de la radio : {cfg.get('url')}")
    elif notes:
        guide_log(db, station, "site", 0, notes[-1][:200], "recherche sur le site de la radio")
    return items


def refresh_guide(db: DB, station: dict, settings: dict, days: int = 2) -> int:
    prov, ref = station.get("guide_provider"), station.get("guide_ref")
    now = time.time()
    start = now - 6 * 3600
    end = now + days * 86400
    site = site_grid(db, station, settings)
    if site:
        # le site de la radio d'abord : grille la plus juste, résumés et animateurs
        items, prov = site, "site"
        start = min(start, site[0]["start"])
        end = max(end, max(i["end"] for i in site))
    elif prov == "radiofrance" and settings.get("radiofrance_token") and ref:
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
        tz = ZoneInfo(settings.get("timezone") or "Europe/Paris")
        gid = db.get(f"tunein:{station['id']}")
        items = tunein.fetch(gid, tz) if gid else []
        tried = db.get(f"tunein_alt:{station['id']}") or 0
        if not items and time.time() - tried > 12 * 3600:
            # pas de grille sur la station retenue : essayer les autres stations TuneIn du même nom
            # (une webradio dérivée « … SKETCHES » n'a pas de grille, la station mère oui) ; au plus 2 fois par jour
            db.set(f"tunein_alt:{station['id']}", time.time())
            for alt in tunein.ranked(station["name"])[:6]:
                if alt == gid:
                    continue
                got = tunein.fetch(alt, tz, days=1)
                if got:
                    gid = alt
                    db.set(f"tunein:{station['id']}", gid)
                    items = tunein.fetch(gid, tz)
                    break
        if not items and not gid:
            return 0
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
