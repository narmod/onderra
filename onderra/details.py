"""« En ce moment » : le plus d'informations possible sur ce qu'on écoute.

Ordre : ce que donnent la radio et sa grille (titre, présentateurs, résumé, page de l'émission), puis la page
de l'émission (description), puis Wikipédia en français (émission, présentateurs, invités, artiste du morceau).
Chaque fiche Wikipédia est vérifiée (métier des médias pour une personne, « émission » ou « radio » pour une
émission, musique pour un artiste) : pas d'information plutôt que celle d'un homonyme. Cache 7 jours.
"""
from __future__ import annotations

import re
import time
from html.parser import HTMLParser
from urllib.parse import quote

import httpx

from . import artwork, multisource
from .tuner import USER_AGENT

WIKI = "https://fr.wikipedia.org"
HEADERS = {"User-Agent": USER_AGENT}
CACHE_S = 7 * 86400
PERSON_OK = re.compile(r"journalist|animat|producteur|productrice|chroniqueu|humorist|présentat|écrivain|écrivaine|"
                       r"essayiste|historien|économiste|politolog|homme politique|femme politique|comédien|comédienne|"
                       r"acteur|actrice|chanteu|musicien|philosophe|sociolog|médecin|scientifique|sportif|"
                       r"footballeu|consultant|réalisat|auteur|autrice|dessinat|avocat|chef", re.I)
SHOW_OK = re.compile(r"émission|radio|podcast|chronique|magazine|programme", re.I)
MUSIC_OK = re.compile(r"chanteu|musicien|groupe|rappeu|compositeu|auteur-compositeur|DJ|disc-jockey|pianiste|"
                      r"guitariste|orchestre|interprète|rock|pop|jazz|rap|électro", re.I)
HOSTED_BY = re.compile(r"\b(?:présentée?s?|animée?s?|produite?s?|imaginée?s?)\s+(?:et\s+\w+\s+)?par\s+((?:[A-ZÉÈ][\w'’-]+\s?){2,3}(?:(?:,|\bet\b)\s*(?:[A-ZÉÈ][\w'’-]+\s?){2,3})*)")
GUESTS = re.compile(r"\binvit[ée]e?s?\s*(?:du jour|de la semaine)?\s*[:：-]\s*([^.\n]+)", re.I)
GUEST_INLINE = re.compile(r"\b(?:avec|reçoit|recevons|accueille|en compagnie de)\s+((?:[A-ZÉÈ][\w'’-]+\s){1,3}[A-ZÉÈ][\w'’-]+)")


def _cache_get(db, key):
    c = db.get("details:" + key)
    if c and time.time() - c.get("at", 0) < CACHE_S:
        return c.get("v")
    return None


def _cache_set(db, key, v):
    db.set("details:" + key, {"at": time.time(), "v": v})
    return v


def wiki_summary(title: str, client: httpx.Client) -> dict | None:
    r = client.get(f"{WIKI}/api/rest_v1/page/summary/{quote(title.replace(' ', '_'), safe='')}", timeout=10)
    if r.status_code == 429 or r.status_code >= 500:
        raise httpx.HTTPError(f"Wikipédia {r.status_code}")  # pas mis en cache : on réessaiera
    if r.status_code != 200:
        return None
    j = r.json()
    if j.get("type") == "disambiguation":
        return None
    return {"title": j.get("title"), "description": j.get("description") or "", "extract": j.get("extract") or "",
            "image": ((j.get("thumbnail") or {}).get("source")), "url": ((j.get("content_urls") or {}).get("desktop") or {}).get("page")}


def wiki_search(q: str, client: httpx.Client, limit: int = 5) -> list[str]:
    r = client.get(f"{WIKI}/w/api.php", params={"action": "query", "list": "search", "srsearch": q, "srlimit": limit,
                                               "format": "json", "utf8": 1}, timeout=10)
    if r.status_code == 429 or r.status_code >= 500:
        raise httpx.HTTPError(f"Wikipédia {r.status_code}")
    if r.status_code != 200:
        return []
    return [x["title"] for x in (r.json().get("query") or {}).get("search", [])]


def person(db, name: str, client: httpx.Client, ok=PERSON_OK) -> dict | None:
    """Fiche d'une personne (présentateur, invité, artiste) si Wikipédia la décrit bien comme telle."""
    key = f"p:{ok.pattern[:12]}:{name.lower()}"
    got = _cache_get(db, key)
    if got is not None:
        return got or None
    res = None
    try:
        for t in [name] + [x for x in wiki_search(name, client, 3) if multisource.compact(x).startswith(multisource.compact(name))]:
            s = wiki_summary(t, client)
            if s and ok.search(s["description"] + " " + s["extract"][:300]):
                res = {"name": name, **s}
                break
    except Exception:
        return None  # réseau : on réessaiera
    return _cache_set(db, key, res or {}) or None


def show(db, title: str, station: str, client: httpx.Client) -> dict | None:
    key = f"s:{multisource.compact(station)}:{title.lower()}"
    got = _cache_get(db, key)
    if got is not None:
        return got or None
    res = None
    try:
        ct = multisource.compact(title)
        for t in wiki_search(f'"{title}" {station} émission', client, 5) + wiki_search(f"{title} (émission de radio)", client, 3):
            if ct and (multisource.compact(re.sub(r"\(.*?\)", "", t)) == ct):
                s = wiki_summary(t, client)
                if s and SHOW_OK.search(s["description"] + " " + s["extract"][:400]):
                    res = s
                    break
    except Exception:
        return None
    return _cache_set(db, key, res or {}) or None


class _Meta(HTMLParser):
    def __init__(self):
        super().__init__()
        self.desc = None

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            a = dict(attrs)
            if (a.get("property") or a.get("name") or "").lower() in ("og:description", "description") and a.get("content") and not self.desc:
                self.desc = a["content"].strip()


def page_description(db, url: str, client: httpx.Client) -> str | None:
    key = "u:" + url
    got = _cache_get(db, key)
    if got is not None:
        return got or None
    try:
        r = client.get(url, timeout=10, follow_redirects=True)
        p = _Meta()
        p.feed(r.text[:400_000])
        d = p.desc
    except Exception:
        return None
    return _cache_set(db, key, d or "") or None


def guests_of(text: str, hosts: list[str]) -> list[str]:
    out = []
    for m in GUESTS.finditer(text or ""):
        out += [g.strip(" ,;") for g in re.split(r",|\bet\b|;", m.group(1)) if g.strip()]
    for m in GUEST_INLINE.finditer(text or ""):
        out.append(m.group(1).strip())
    hl = {h.lower() for h in hosts}
    seen, res = set(), []
    for g in out:
        g = re.sub(r"\s*\(.*?\)", "", g).strip()
        if 2 <= len(g.split()) <= 4 and g.lower() not in hl and g.lower() not in seen:
            seen.add(g.lower())
            res.append(g)
    return res[:6]


def collect(db, station: dict, entry: dict | None, track: dict | None, shared_url: bool = False, avoid=()) -> dict:
    """Tout ce qu'on sait de l'émission et du morceau en cours."""
    out: dict = {"show": None, "hosts": [], "guests": [], "track": None}
    with httpx.Client(headers=HEADERS, follow_redirects=True) as c:
        if entry:
            desc = entry.get("description")
            if not desc and entry.get("url") and not shared_url:
                desc = page_description(db, entry["url"], c)
            hosts = artwork.host_names(entry.get("hosts"))
            wiki = show(db, entry["title"], station["name"], c)
            if not hosts:  # animateur absent de la grille : même émission un autre jour, sinon Wikipédia / résumé
                same = db.one("SELECT hosts FROM guide WHERE station_id=? AND title=? AND hosts IS NOT NULL AND hosts<>'' "
                              "ORDER BY start DESC LIMIT 1", (station["id"], entry["title"]))
                hosts = artwork.host_names(same["hosts"]) if same else []
            if not hosts:
                for text in ((wiki or {}).get("extract"), desc):
                    m = HOSTED_BY.search(text or "")
                    if m:
                        hosts = [h.strip() for h in re.split(r",|\bet\b", m.group(1)) if len(h.split()) >= 2][:3]
                        break
            out["show"] = {"title": entry["title"], "subtitle": entry.get("subtitle"), "description": desc,
                           "url": entry.get("url"), "wiki": wiki}
            for h in hosts[:4]:
                out["hosts"].append(person(db, h, c) or {"name": h})
            for g in guests_of(" ".join(x for x in (entry.get("subtitle"), desc) if x), hosts):
                out["guests"].append(person(db, g, c) or {"name": g})
        m = artwork.TRACK.match((track or {}).get("title") or "")
        bad = {multisource.compact(x) for x in avoid if x}
        if m and not ({multisource.compact(m.group("artist")), multisource.compact(m.group("title"))} & bad):
            artist = m.group("artist").strip()
            out["track"] = {"title": track["title"], "artist": artist, "song": m.group("title").strip(),
                            "image": track.get("image"), "wiki": person(db, artist, c, MUSIC_OK),
                            "deezer": artwork.deezer_url(track["title"])}
    return out
