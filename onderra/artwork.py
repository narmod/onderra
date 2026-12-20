"""Visuels : logos officiels des radios, visuels des émissions, pochettes des morceaux.

Sources, sans clé :
  - Wikidata (logo officiel P154, fichier Wikimedia Commons) ;
  - le site de la radio (apple-touch-icon / icônes déclarées) ;
  - la page de l'émission (og:image) pour les grilles Radio France ;
  - Deezer (pochette de l'album et photo de l'artiste) pour le titre en cours.
"""
from __future__ import annotations

import logging
import re
import time
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlparse

import httpx

from .db import DB
from .tuner import USER_AGENT

log = logging.getLogger("onderra.artwork")
HEADERS = {"User-Agent": USER_AGENT}
WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
NOISE = re.compile(r"\b(radio france|hd|hq|aac\+?|mp3|\d{2,3}\s?k(bps)?|live|webradio|officiel|official|stream)\b", re.I)


def name_variants(name: str) -> list[str]:
    n = re.sub(r"\(.*?\)|\[.*?\]", " ", name)
    out = {name.strip(), n.strip()}
    for sep in (" - ", " – ", " | ", " : "):
        if sep in n:
            out.add(n.split(sep)[0].strip())
    clean = re.sub(r"\s+", " ", NOISE.sub(" ", n)).strip(" -–|")
    out.add(clean)
    return [v for v in out if 1 < len(v) < 60]


def domain(url: str | None) -> str:
    if not url:
        return ""
    host = urlparse(url if "//" in url else "//" + url).hostname or ""
    return host.removeprefix("www.").lower()


def commons_png(file_url: str, width: int = 256) -> str:
    """URL Special:FilePath de Commons → image PNG redimensionnée (aussi pour les SVG)."""
    name = file_url.rsplit("/", 1)[-1]
    return f"https://commons.wikimedia.org/wiki/Special:FilePath/{name}?width={width}"


def _sparql_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def wikidata_logo(name: str, homepage: str | None, client: httpx.Client) -> str | None:
    labels = " ".join(f"{_sparql_str(v)}@fr {_sparql_str(v)}@en" for v in name_variants(name))
    dom = domain(homepage)
    by_site = ""
    if dom:
        by_site = f"""UNION {{ ?s wdt:P856 ?site . FILTER(CONTAINS(LCASE(STR(?site)), {_sparql_str(dom)})) }}"""
    q = f"""SELECT ?s ?logo ?site ?rank ?end WHERE {{
      {{ VALUES ?name {{ {labels} }} ?s rdfs:label ?name . }} {by_site}
      ?s p:P154 ?st . ?st ps:P154 ?logo ; wikibase:rank ?rank .
      OPTIONAL {{ ?st pq:P582 ?end }}
      OPTIONAL {{ ?s wdt:P856 ?site }}
      ?s wdt:P31/wdt:P279* ?kind .
      VALUES ?kind {{ wd:Q14350 wd:Q1616075 wd:Q15265344 wd:Q2001305 wd:Q1474493 }}
    }} LIMIT 40"""
    r = client.get(WIKIDATA_SPARQL, params={"query": q},
                   headers={**HEADERS, "Accept": "application/sparql-results+json"}, timeout=40)
    r.raise_for_status()
    rows = r.json()["results"]["bindings"]
    if not rows:
        return None

    def score(b: dict) -> tuple:
        site = b.get("site", {}).get("value", "")
        return (bool(dom) and dom in site.lower(),                 # même site que la radio
                "end" not in b,                                      # logo toujours en usage
                b["rank"]["value"].endswith("PreferredRank"),
                b["logo"]["value"].lower().endswith(".svg"))
    best = max(rows, key=score)
    return commons_png(best["logo"]["value"])


class _Icons(HTMLParser):
    def __init__(self):
        super().__init__()
        self.icons: list[tuple[int, str]] = []
        self.og: str | None = None

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "link" and "icon" in a.get("rel", "").lower() and a.get("href"):
            rel = a["rel"].lower()
            size = 0
            m = re.match(r"(\d+)x\d+", a.get("sizes", ""))
            if m:
                size = int(m.group(1))
            elif "apple-touch-icon" in rel:
                size = 180
            elif a["href"].lower().endswith(".svg"):
                size = 256
            self.icons.append((size, a["href"]))
        if tag == "meta" and a.get("property", a.get("name", "")).lower() in ("og:image", "twitter:image") and not self.og:
            self.og = a.get("content")


def page_images(url: str, client: httpx.Client) -> tuple[str | None, str | None]:
    """(meilleure icône déclarée, og:image) d'une page web."""
    r = client.get(url, timeout=15)
    r.raise_for_status()
    p = _Icons()
    p.feed(r.text[:400_000])
    base = str(r.url)
    icon = None
    if p.icons:
        size, href = max(p.icons, key=lambda x: x[0])
        if size >= 96:
            icon = urljoin(base, href)
    og = urljoin(base, p.og) if p.og else None
    return icon, og


def resolve_station_logo(db: DB, station: dict, client: httpx.Client | None = None) -> str | None:
    own = client is None
    client = client or httpx.Client(headers=HEADERS, follow_redirects=True)
    logo = None
    try:
        try:
            logo = wikidata_logo(station["name"], station.get("homepage"), client)
        except Exception as e:
            log.info("logo Wikidata %s : %s", station["name"], e)
        if not logo and station.get("homepage"):
            try:
                logo, _ = page_images(station["homepage"], client)
            except Exception as e:
                log.info("logo site %s : %s", station["name"], e)
    finally:
        if own:
            client.close()
    db.x("UPDATE stations SET logo=?, logo_checked=?, logo_file=NULL WHERE id=?", (logo, time.time(), station["id"]))
    return logo


IMG_EXT = {b"\x89PNG": "png", b"\xff\xd8\xff": "jpg", b"GIF8": "gif", b"RIFF": "webp"}
IMG_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,80}\.(png|jpg|gif|webp)$")


def image_ext(data: bytes) -> str | None:
    for magic, ext in IMG_EXT.items():
        if data.startswith(magic) and (ext != "webp" or data[8:12] == b"WEBP"):
            return ext
    return None


def safe_id(sid: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", sid.lower()).strip("-")[:40] or "x"


def save_image(folder, prefix: str, data: bytes, keep: int = 3) -> str | None:
    """Enregistre une image (PNG, JPEG, GIF, WebP) dans data/images ; renvoie son adresse dans l'app."""
    import hashlib
    ext = image_ext(data)
    if not ext or len(data) > 3 * 1024 * 1024:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{prefix}-{hashlib.sha1(data).hexdigest()[:10]}.{ext}"
    path = folder / name
    if not path.exists():
        path.write_bytes(data)
    olds = sorted(folder.glob(f"{prefix}-*.*"), key=lambda f: f.stat().st_mtime)
    for old in olds[:-keep]:
        if old.name != name:
            old.unlink(missing_ok=True)
    return f"api/images/{name}"


def cache_logos(db: DB, folder, max_items: int = 10) -> int:
    """Copie locale des logos trouvés : ils s'affichent même si le site d'origine change ou tombe."""
    n = 0
    todo = db.q("SELECT id, logo FROM stations WHERE logo IS NOT NULL AND logo<>'' AND logo_file IS NULL LIMIT ?", (max_items,))
    if not todo:
        return 0
    with httpx.Client(headers=HEADERS, follow_redirects=True) as c:
        for st in todo:
            try:
                r = c.get(st["logo"], timeout=15)
                local = save_image(folder, "logo-" + safe_id(st["id"]), r.content, keep=1) if r.status_code == 200 else None
            except Exception:
                local = None
            db.x("UPDATE stations SET logo_file=? WHERE id=?", (local or "", st["id"]))
            n += 1 if local else 0
    return n


def fill_station_logos(db: DB, max_items: int = 10) -> int:
    """Cherche les logos manquants (une fois par mois au plus par station)."""
    todo = db.q("SELECT * FROM stations WHERE logo IS NULL AND (logo_checked IS NULL OR logo_checked < ?) "
                "ORDER BY favorite DESC LIMIT ?", (time.time() - 30 * 86400, max_items))
    if not todo:
        return 0
    n = 0
    with httpx.Client(headers=HEADERS, follow_redirects=True) as c:
        for st in todo:
            if resolve_station_logo(db, st, c):
                n += 1
            time.sleep(1.0)  # politesse envers Wikidata
    return n


def clean_shared_images(db: DB) -> int:
    """Retire les images qui servent à plusieurs émissions différentes d'une même radio (image générique ou
    d'une autre émission) et marque « sans image » les émissions dont la page est commune à plusieurs émissions."""
    now = time.time()
    n = 0
    photos = {v[0] for v in (db.get("host_photos", {}) or {}).values() if v and v[0]}
    for g in db.q("SELECT station_id, image FROM guide WHERE image IS NOT NULL AND image<>'' AND end > ? "
                  "GROUP BY station_id, image HAVING COUNT(DISTINCT title) > 1", (now - 8 * 86400,)):
        if g["image"] in photos:  # photo d'un animateur : normale sur plusieurs de ses émissions
            continue
        n += db.x("UPDATE guide SET image='' WHERE station_id=? AND image=?", (g["station_id"], g["image"]))
    for g in db.q("SELECT station_id, url FROM guide WHERE url IS NOT NULL AND end > ? GROUP BY station_id, url "
                  "HAVING COUNT(DISTINCT title) > 1", (now - 6 * 3600,)):
        db.x("UPDATE guide SET image='' WHERE station_id=? AND url=? AND image IS NULL", (g["station_id"], g["url"]))
    return n


def fill_guide_images(db: DB, max_items: int = 30) -> int:
    """Visuel de chaque émission (og:image de sa page), pour les émissions des prochaines 24 h.

    Une page partagée par plusieurs émissions différentes (page de la radio, de la grille…) n'est pas
    la page d'une émission : son image n'est pas prise (pas d'image plutôt que celle d'une autre émission)."""
    now = time.time()
    clean_shared_images(db)
    rows = db.q("SELECT DISTINCT url FROM guide WHERE url IS NOT NULL AND image IS NULL AND end > ? AND start < ? "
                "LIMIT ?", (now - 6 * 3600, now + 86400, max_items))
    n = 0
    cache: dict[str, str | None] = {}
    with httpx.Client(headers=HEADERS, follow_redirects=True) as c:
        for r in rows:
            url = r["url"]
            if url not in cache:
                try:
                    _, og = page_images(url, c)
                except Exception:
                    og = None
                cache[url] = og or ""
            db.x("UPDATE guide SET image=? WHERE url=?", (cache[url], url))
            n += 1 if cache[url] else 0
    return n


HOST_SPLIT = re.compile(r"\s*(?:,|&|/|\bet\b|\bavec\b)\s*", re.I)


def host_names(hosts: str | None) -> list[str]:
    """« Yves Calvi & Amandine Bégot » → ["Yves Calvi", "Amandine Bégot"] (vrais noms seulement)."""
    out = []
    for n in HOST_SPLIT.split(hosts or ""):
        n = n.strip(" .")
        if 2 <= len(n.split()) <= 4 and not re.search(r"\d|service|rédaction|équipe|invité", n, re.I):
            out.append(n)
    return out


def wikidata_person_photos(names: list[str], client: httpx.Client) -> dict[str, str]:
    """Photos Wikimedia Commons de personnes (humains ayant une image) par nom exact, en une requête."""
    if not names:
        return {}
    labels = " ".join(f"{_sparql_str(n)}@fr" for n in names)
    q = f"""SELECT ?name ?img (COUNT(?occ) AS ?n) WHERE {{
      VALUES ?name {{ {labels} }} ?p rdfs:label ?name ; wdt:P31 wd:Q5 ; wdt:P18 ?img .
      OPTIONAL {{ ?p wdt:P106 ?occ . VALUES ?occ {{ wd:Q1930187 wd:Q2722764 wd:Q947873 wd:Q245068 wd:Q1622272 wd:Q177220 }} }}
    }} GROUP BY ?name ?img ORDER BY DESC(?n)"""
    r = client.get(WIKIDATA_SPARQL, params={"query": q},
                   headers={**HEADERS, "Accept": "application/sparql-results+json"}, timeout=40)
    r.raise_for_status()
    out: dict[str, str] = {}
    for b in r.json()["results"]["bindings"]:
        name = b["name"]["value"]
        if int((b.get("n") or {}).get("value") or 0) < 1:
            continue  # homonyme sans métier des médias : pas de photo plutôt qu'une photo d'un inconnu
        if name not in out:
            out[name] = commons_png(b["img"]["value"], 320)
    return out


def fill_host_photos(db: DB, max_names: int = 25) -> int:
    """Émissions sans visuel : photo de l'animateur (Wikidata), cherchée une fois par nom (cache 60 jours)."""
    now = time.time()
    rows = db.q("SELECT DISTINCT hosts FROM guide WHERE hosts IS NOT NULL AND (image IS NULL OR image='') "
                "AND end > ? AND start < ?", (now - 6 * 3600, now + 2 * 86400))
    cache = db.get("host_photos", {}) or {}
    todo = []
    for r in rows:
        for n in host_names(r["hosts"]):
            c = cache.get(n)
            if (c is None or now - c[1] > 60 * 86400) and n not in todo:
                todo.append(n)
    todo = todo[:max_names]
    if todo:
        try:
            with httpx.Client(headers=HEADERS) as c:
                found = wikidata_person_photos(todo, c)
        except Exception:
            return 0
        for n in todo:
            cache[n] = [found.get(n, ""), now]
        db.set("host_photos", cache)
    n = 0
    for r in rows:
        photo = next((cache[h][0] for h in host_names(r["hosts"]) if h in cache and cache[h][0]), None)
        if photo:
            db.x("UPDATE guide SET image=? WHERE hosts=? AND (image IS NULL OR image='') AND end > ?", (photo, r["hosts"], now - 6 * 3600))
            n += 1
    return n


TRACK = re.compile(r"^\s*(?P<artist>.+?)\s+[-–]\s+(?P<title>.+?)\s*$")


def _plain(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"\(.*?\)|\[.*?\]|\bfeat\.?.*$|\bft\.?.*$", " ", s)).strip()


def _same_track(d: dict, artist: str, song: str) -> bool:
    """La réponse Deezer est-elle bien ce morceau ? (sinon pas d'image plutôt qu'une image fausse)"""
    a, t = _plain(artist), _plain(song)
    da, dt = _plain((d.get("artist") or {}).get("name", "")), _plain(d.get("title", ""))
    if not a or not t or not da or not dt:
        return False
    art_ok = da == a or da in a or a in da
    title_ok = dt == t or dt.startswith(t) or t.startswith(dt)
    return art_ok and title_ok


def track_art(title: str, client: httpx.Client | None = None, avoid: tuple | list = ()) -> tuple[str | None, str | None]:
    """Pochette d'album et photo d'artiste pour « Artiste - Titre » (API publique Deezer).

    Rien quand le texte n'est pas un morceau : nom de la radio ou de l'émission (« RTL - Les Grosses Têtes »),
    ou quand Deezer répond un autre morceau que celui demandé."""
    m = TRACK.match(title or "")
    if not m:
        return None, None
    artist, song = m.group("artist"), re.sub(r"\(.*?\)", "", m.group("title")).strip()
    bad = {_plain(x) for x in avoid if x}
    if _plain(artist) in bad or _plain(song) in bad or _plain(title) in bad:
        return None, None
    q = f'artist:"{artist}" track:"{song}"'
    own = client is None
    client = client or httpx.Client(headers=HEADERS, follow_redirects=True)
    try:
        r = client.get("https://api.deezer.com/search", params={"q": q, "limit": 5}, timeout=10)
        data = [d for d in (r.json() or {}).get("data") or [] if _same_track(d, artist, song)]
        if not data:
            r = client.get("https://api.deezer.com/search", params={"q": f"{artist} {song}", "limit": 5}, timeout=10)
            data = [d for d in (r.json() or {}).get("data") or [] if _same_track(d, artist, song)]
        if not data:
            return None, None
        d = data[0]
        return (d.get("album") or {}).get("cover_xl") or (d.get("album") or {}).get("cover_big"), \
            (d.get("artist") or {}).get("picture_xl")
    except Exception:
        return None, None
    finally:
        if own:
            client.close()


def deezer_url(title: str) -> str:
    return "https://www.deezer.com/search/" + quote(title)
