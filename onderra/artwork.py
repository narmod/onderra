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
    db.x("UPDATE stations SET logo=?, logo_checked=? WHERE id=?", (logo, time.time(), station["id"]))
    return logo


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


def fill_guide_images(db: DB, max_items: int = 30) -> int:
    """Visuel de chaque émission (og:image de sa page), pour les émissions des prochaines 24 h."""
    now = time.time()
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


TRACK = re.compile(r"^\s*(?P<artist>.+?)\s+[-–]\s+(?P<title>.+?)\s*$")


def track_art(title: str, client: httpx.Client | None = None) -> tuple[str | None, str | None]:
    """Pochette d'album et photo d'artiste pour « Artiste - Titre » (API publique Deezer)."""
    m = TRACK.match(title or "")
    if not m:
        return None, None
    artist, song = m.group("artist"), re.sub(r"\(.*?\)", "", m.group("title")).strip()
    q = f'artist:"{artist}" track:"{song}"'
    own = client is None
    client = client or httpx.Client(headers=HEADERS, follow_redirects=True)
    try:
        r = client.get("https://api.deezer.com/search", params={"q": q, "limit": 1}, timeout=10)
        data = (r.json() or {}).get("data") or []
        if not data:
            r = client.get("https://api.deezer.com/search", params={"q": f"{artist} {song}", "limit": 1}, timeout=10)
            data = (r.json() or {}).get("data") or []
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
