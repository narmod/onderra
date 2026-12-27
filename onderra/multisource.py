"""Une fiche par radio, plusieurs sources : flux internet, DAB+ ou FM de la clé.

La colonne stations.url reste la source en service (lue par les récepteurs) ;
stations.sources garde la liste complète en JSON.
"""
from __future__ import annotations

import json
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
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


# flux internet qui ajoutent leur propre publicité (régie AdsWizz/Triton, agrégateurs TuneIn/myTuner)
AD_PARAMS = re.compile(r"^(aw_0_|aggregator$|origine$|origin$|playerid$|listenerid$|amsparams$|dist$|source$|ttag$|partnertok$|"
                       r"awparams$|us_privacy$|gdpr|lsid$|cb$|tunein|mytuner)", re.I)
AD_HOSTS = re.compile(r"adswizz|deliveryengine|tritondigital|spotxchange|radiotime\.com|tunein\.com|mytuner", re.I)
AD_HINTS = re.compile(r"aw_0_|aggregator=|origine=tunein|origine=mytuner|origin=tunein|tuneinradio|radiotime", re.I)


def ad_score(url: str, origin: str | None = None) -> int:
    """0 : flux du diffuseur sans marque de pub ajoutée ; 2 : régie de pub ou agrégateur (pubs en plus)."""
    if not url or kind_of(url) != "web":
        return 0
    host = urlparse(url).netloc
    if AD_HOSTS.search(host) or AD_HINTS.search(url):
        return 2
    if origin and re.search(r"tunein|mytuner", origin, re.I):
        return 1
    return 0


def clean_url(url: str) -> str:
    """La même adresse sans les paramètres de régie (aw_0_…, origine=tunein, aggregator…)."""
    if not url or "?" not in url or kind_of(url) != "web":
        return url
    u = urlparse(url)
    q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not AD_PARAMS.match(k)]
    return urlunparse(u._replace(query=urlencode(q)))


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
        s["ads"] = ad_score(s["url"], s.get("origin")) >= 2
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
    src = {**src, "url": clean_url(src["url"])} if src.get("clean", True) else src
    src.pop("clean", None)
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


def _weight(db, st: dict) -> tuple:
    has_web = any(x["kind"] == "web" for x in sources_of(st))
    rec = bool(db.one("SELECT 1 FROM recordings WHERE station_id=?", (st["id"],)))
    shows = bool(db.one("SELECT 1 FROM shows WHERE station_id=?", (st["id"],)))
    return (st.get("favorite") or 0, has_web, rec, shows, -(st.get("created") or 0))


def key_only(st: dict) -> bool:
    """Fiche créée depuis la clé (FM/DAB+) qui n'a que des sources antenne."""
    return st["id"].startswith(("fm-", "dab-")) and all(x["kind"] != "web" for x in sources_of(st))


def sync(db, found: list[dict], scanned: set[str]) -> dict:
    """Garde les flux de chaque radio à jour, automatiquement :

    1. une fiche de la clé (FM/DAB+) qui porte le même nom qu'une autre radio y est rattachée (une fiche par radio) ;
    2. une radio trouvée par la dernière recherche reçoit sa source DAB+/FM si une fiche du même nom existe ;
    3. une source DAB+/FM venue de la clé qui n'est plus captée (absente de la dernière recherche de cette bande)
       est retirée ; les sources ajoutées à la main restent.
    « found » = résultats des recherches (url, name, kind) ; « scanned » = bandes qui ont des résultats.
    """
    rep = {"merged": [], "added": [], "removed": []}
    # 1) rassembler les fiches de la clé dans la fiche du même nom
    stations = db.q("SELECT * FROM stations")
    groups: list[list[dict]] = []
    for st in stations:
        for g in groups:
            if same_radio(g[0]["name"], st["name"]):
                g.append(st)
                break
        else:
            groups.append([st])
    for g in groups:
        if len(g) < 2:
            continue
        g.sort(key=lambda x: (not key_only(x), _weight(db, x)), reverse=True)  # la fiche internet garde le nom et la grille
        keep = g[0]
        for other in g[1:]:
            if not key_only(other):
                continue  # deux fiches internet : laissé à Admin › Doublons
            fav = max(keep.get("favorite") or 0, other.get("favorite") or 0)
            merge(db, keep["id"], other["id"])
            db.x("UPDATE stations SET favorite=? WHERE id=?", (fav, keep["id"]))
            rep["merged"].append(f"{other['name']} → {keep['name']}")
    # 1 bis) même flux internet en http et en https (ou avec « / » final) : une seule fiche
    seen: dict[str, dict] = {}
    for st in sorted(db.q("SELECT * FROM stations"), key=lambda x: _weight(db, x), reverse=True):
        for x in sources_of(st):
            if x["kind"] != "web":
                continue
            k = re.sub(r"^https?://", "", x["url"]).rstrip("/").lower()
            other = seen.get(k)
            if other and other["id"] != st["id"] and db.one("SELECT 1 FROM stations WHERE id=?", (other["id"],)):
                fav = max(other.get("favorite") or 0, st.get("favorite") or 0)
                merge(db, other["id"], st["id"])
                db.x("UPDATE stations SET favorite=? WHERE id=?", (fav, other["id"]))
                rep["merged"].append(f"{st['name']} → {other['name']} (même flux http/https)")
                break
            seen.setdefault(k, st)
    # 2) ajouter les sources antenne captées aux fiches du même nom
    owned = all_urls(db)
    for f in found:
        if f["url"] in owned or not f.get("name"):
            continue
        twin = find_twin(db, f["name"])
        if twin:
            add_source(db, twin["id"], {"url": f["url"], "origin": "clé"})
            owned[f["url"]] = twin["id"]
            rep["added"].append(f"{f['name']} ({kind_of(f['url'])}) → {twin['name']}")
    # 3) retirer les sources antenne qui ne sont plus captées
    valid = {f["url"] for f in found}
    for st in db.q("SELECT * FROM stations"):
        srcs = sources_of(st)
        keep_list = [x for x in srcs if not (x["kind"] in scanned and x["url"] not in valid
                                              and (x.get("origin") or "clé") == "clé")]
        if len(keep_list) == len(srcs) or not keep_list:
            continue  # rien à retirer, ou ce serait la seule source de la fiche (radio de la clé : gardée)
        url = st["url"] if any(x["url"] == st["url"] for x in keep_list) else keep_list[0]["url"]
        db.x("UPDATE stations SET url=?, sources=? WHERE id=?", (url, dump(keep_list), st["id"]))
        for x in srcs:
            if x not in keep_list:
                rep["removed"].append(f"{st['name']} : {label_of(x)}")
    return rep
