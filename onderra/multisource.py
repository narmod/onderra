"""Une fiche par radio, plusieurs sources : flux internet, DAB+ ou FM de la clé.

La colonne stations.url reste la source en service (lue par les récepteurs) ;
stations.sources garde la liste complète en JSON.
"""
from __future__ import annotations

import json
import re
import unicodedata

# mots qui ne distinguent pas une radio d'une autre (ville du multiplex, qualité du flux…)
STOP = {"radio", "fm", "dab", "dab+", "la", "le", "les", "l", "hd", "hq", "direct", "live", "officiel", "officielle",
        "mp3", "aac", "aac+", "hls", "stream", "webradio", "lyon", "isere", "grenoble", "vienne", "rhone", "alpes",
        "128", "192", "256", "320", "64", "96", "48", "kbps", "k", "low", "high"}


def norm_tokens(name: str) -> frozenset[str]:
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    s = s.replace("&", " ")
    toks = [t for t in re.split(r"[^a-z0-9+]+", s) if t]
    keep = [t for t in toks if t not in STOP]
    return frozenset(keep or toks)


def compact(name: str) -> str:
    """« RTL 2 », « RTL2 », « Radio RTL 2 » → « rtl2 » (ordre gardé, mots neutres retirés)."""
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower().replace("&", " ")
    toks = [t for t in re.split(r"[^a-z0-9+]+", s) if t]
    keep = [t for t in toks if t not in STOP] or toks
    return "".join(keep)


def same_radio(a: str, b: str) -> bool:
    ta, tb = norm_tokens(a), norm_tokens(b)
    return bool(ta) and (ta == tb or compact(a) == compact(b))


def kind_of(url: str) -> str:
    u = (url or "").lower()
    return "dab" if u.startswith("dab://") else "fm" if u.startswith("fm://") else "web"


def label_of(src: dict) -> str:
    url = src.get("url", "")
    k = kind_of(url)
    if k == "dab":
        return "DAB+ canal " + url[6:].split("/")[0]
    if k == "fm":
        return "FM " + url[5:] + " MHz"
    bits = [b for b in (src.get("codec") or "", f"{src['bitrate']} k" if src.get("bitrate") else "") if b]
    host = re.sub(r"^https?://", "", url).split("/")[0]
    return "Internet · " + (" ".join(bits) + " · " if bits else "") + host


def sources_of(st: dict) -> list[dict]:
    try:
        lst = json.loads(st.get("sources") or "[]")
    except ValueError:
        lst = []
    lst = [s for s in lst if isinstance(s, dict) and s.get("url")]
    if st.get("url") and not any(s["url"] == st["url"] for s in lst):
        lst.insert(0, {"url": st["url"], "codec": st.get("codec"), "bitrate": st.get("bitrate")})
    out = []
    for s in lst:
        s = {k: v for k, v in s.items() if k in ("url", "codec", "bitrate", "label", "origin")}
        s["kind"] = kind_of(s["url"])
        s["label"] = s.get("label") or label_of(s)
        s["active"] = s["url"] == st.get("url")
        out.append(s)
    return out


def dump(lst: list[dict]) -> str:
    keep = [{k: v for k, v in s.items() if k in ("url", "codec", "bitrate", "label", "origin") and v} for s in lst]
    return json.dumps(keep, ensure_ascii=False)


def add_source(db, sid: str, src: dict) -> bool:
    """Ajoute une source à une fiche ; False si elle y était déjà."""
    st = db.one("SELECT * FROM stations WHERE id=?", (sid,))
    lst = sources_of(st)
    if any(s["url"] == src["url"] for s in lst):
        return False
    lst.append(src)
    db.x("UPDATE stations SET sources=? WHERE id=?", (dump(lst), sid))
    return True


def all_urls(db) -> dict[str, str]:
    """Adresse de flux → id de la fiche qui la porte."""
    out = {}
    for st in db.q("SELECT id, url, sources, codec, bitrate FROM stations"):
        for s in sources_of(st):
            out.setdefault(s["url"], st["id"])
    return out


def find_twin(db, name: str, exclude: str | None = None, favorites_only: bool = False) -> dict | None:
    """Fiche existante de la même radio (même nom une fois retirés ville, « radio », qualité…)."""
    sql = "SELECT * FROM stations" + (" WHERE favorite=1" if favorites_only else "") + " ORDER BY favorite DESC, position"
    for st in db.q(sql):
        if st["id"] != exclude and same_radio(st["name"], name):
            return st
    return None


def duplicates(db) -> list[list[dict]]:
    """Fiches de la même radio (au moins une favorite ; la favorite d'abord)."""
    groups: dict[str, list[dict]] = {}
    for st in db.q("SELECT id, name, url, favorite FROM stations ORDER BY favorite DESC, position"):
        groups.setdefault(compact(st["name"]), []).append(st)
    return [g for k, g in groups.items() if k and len(g) > 1 and g[0]["favorite"]]


def merge(db, keep: str, other: str) -> None:
    """Rassemble la fiche « other » dans « keep » : sources, émissions, enregistrements, grille."""
    a = db.one("SELECT * FROM stations WHERE id=?", (keep,))
    b = db.one("SELECT * FROM stations WHERE id=?", (other,))
    lst = sources_of(a)
    for s in sources_of(b):
        if not any(x["url"] == s["url"] for x in lst):
            lst.append(s)
    db.x("UPDATE stations SET sources=?, always_buffer=MAX(always_buffer, ?), favorite=1 WHERE id=?",
         (dump(lst), b.get("always_buffer") or 0, keep))
    if not a.get("guide_provider") and b.get("guide_provider"):
        db.x("UPDATE stations SET guide_provider=?, guide_ref=? WHERE id=?", (b["guide_provider"], b["guide_ref"], keep))
    if not (a.get("logo") or a.get("favicon")) and (b.get("logo") or b.get("favicon")):
        db.x("UPDATE stations SET logo=?, favicon=? WHERE id=?", (b.get("logo"), b.get("favicon"), keep))
    db.x("UPDATE shows SET station_id=? WHERE station_id=?", (keep, other))
    db.x("UPDATE recordings SET station_id=? WHERE station_id=?", (keep, other))
    if not db.one("SELECT 1 FROM guide WHERE station_id=? LIMIT 1", (keep,)):
        db.x("UPDATE guide SET station_id=? WHERE station_id=?", (keep, other))
    db.x("DELETE FROM guide WHERE station_id=?", (other,))
    db.x("UPDATE OR IGNORE nowplaying SET station_id=? WHERE station_id=?", (keep, other))
    db.x("DELETE FROM nowplaying WHERE station_id=?", (other,))
    db.x("DELETE FROM kv WHERE k IN (?, ?)", (f"guide_status:{other}", f"scraper:{other}"))
    db.x("DELETE FROM segments WHERE station_id=?", (other,))
    db.x("DELETE FROM stations WHERE id=?", (other,))
