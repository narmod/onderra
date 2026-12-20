"""Lecteur de grille « sur mesure », réglé dans la page Admin.

Une radio sans grille automatique peut recevoir un lecteur décrit par quelques réglages :

    url    adresse de la page de grille ; {date:%d-%m-%Y} est remplacé par chaque jour lu,
           {week} par 0, 1… (semaine courante, suivante), {ts} par le début du jour (secondes)
    days   nombre de jours lus quand l'adresse contient {date} (7 par défaut), à partir d'hier
    mode   auto    : données structurées de la page (JSON-LD), sinon lecture du texte
           texte   : repère les heures (« 06h00 », « 6:00 - 9:00 ») et prend la ligne suivante comme titre
           css     : sélecteurs CSS (bloc, heure de début, heure de fin, titre, sous-titre, animateurs…)
           json    : réponse JSON (chemin de la liste, puis nom des champs)
    skip   expression régulière des lignes à ignorer (mode texte)

Le lecteur ne renvoie que des créneaux (début, fin, titre…), jamais la page elle-même.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from zoneinfo import ZoneInfo

import httpx

from . import webgrids

MODES = ("auto", "texte", "css", "json")
FIELDS = ("start", "end", "title", "subtitle", "hosts", "description", "image", "url")
DEFAULT_SKIP = r"(?i)^(écouter|réécouter|voir plus|voir tout|podcast|en direct|direct|replay|s'abonner|partager|lire la suite|à suivre)$"
TIME_ANY = re.compile(r"(\d{1,2})\s*[hH:.]\s*(\d{2})?")
RANGE_RE = re.compile(r"^(\d{1,2})\s*[hH:]\s*(\d{2})?\s*(?:[-–—à/]|jusqu'à)\s*(\d{1,2})\s*[hH:]\s*(\d{2})?\b[\s:–-]*(.*)$")
START_RE = re.compile(r"^(?:de\s+)?(\d{1,2})\s*[hH:]\s*(\d{2})?\b[\s:–-]*(.*)$")


class ScraperError(Exception):
    pass


def clean(cfg: dict | None) -> dict:
    """Valide et normalise une configuration envoyée par la page Admin."""
    cfg = dict(cfg or {})
    url = (cfg.get("url") or "").strip()
    if not re.match(r"^https?://", url):
        raise ScraperError("l'adresse doit commencer par http:// ou https://")
    mode = cfg.get("mode") or "auto"
    if mode not in MODES:
        raise ScraperError(f"mode inconnu : {mode}")
    out = {"url": url, "mode": mode, "days": max(1, min(14, int(cfg.get("days") or 7)))}
    if cfg.get("skip"):
        try:
            re.compile(cfg["skip"])
        except re.error as e:
            raise ScraperError(f"lignes à ignorer : expression invalide ({e})")
        out["skip"] = cfg["skip"]
    for group in ("css", "json"):
        g = {k: str(v).strip() for k, v in (cfg.get(group) or {}).items() if v and str(v).strip()}
        if g:
            out[group] = g
    if mode == "css" and not (out.get("css") or {}).get("item"):
        raise ScraperError("mode CSS : indique au moins le sélecteur d'un bloc d'émission")
    if mode == "json" and not (out.get("json") or {}).get("title"):
        raise ScraperError("mode JSON : indique au moins le champ du titre")
    return out


# ---------------------------------------------------------------- adresses
def urls(cfg: dict, tz: ZoneInfo, today: dt.date | None = None) -> list[tuple[str, dt.date]]:
    today = today or dt.datetime.now(tz).date()
    tpl = cfg["url"]
    if "{date" in tpl or "{ts}" in tpl:
        out = []
        for i in range(-1, cfg.get("days", 7) - 1):
            d = today + dt.timedelta(days=i)
            ts = int(dt.datetime.combine(d, dt.time(), tz).timestamp())
            u = re.sub(r"\{date(?::([^}]*))?\}", lambda m: d.strftime(m.group(1) or "%Y-%m-%d"), tpl)
            out.append((u.replace("{ts}", str(ts)), d))
        return out
    if "{week}" in tpl:
        return [(tpl.replace("{week}", str(w)), today + dt.timedelta(days=7 * w)) for w in (0, 1)]
    return [(tpl, today)]


def get(url: str) -> httpx.Response:
    with httpx.Client(timeout=20, follow_redirects=True,
                      headers={"User-Agent": webgrids.UA, "Accept-Language": "fr-FR,fr;q=0.9"}) as c:
        r = c.get(url)
    if r.status_code >= 400:
        raise ScraperError(f"{url} a répondu {r.status_code}")
    return r


# ---------------------------------------------------------------- heures
def _hm(h: str, m: str | None) -> dt.time | None:
    h, m = int(h), int(m or 0)
    if h == 24:
        h = 0
    if 0 <= h < 24 and 0 <= m < 60:
        return dt.time(h, m)
    return None


def to_ts(value, day: dt.date, tz: ZoneInfo) -> float | None:
    """Heure ou date en secondes : 1734600000, 1734600000000, ISO 8601, « 06h30 », « 6:30 »."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) or re.fullmatch(r"\d{9,13}", str(value).strip()):
        v = float(value)
        return v / 1000 if v > 1e11 else v
    s = str(value).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d", s):
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
            return (d if d.tzinfo else d.replace(tzinfo=tz)).timestamp()
        except ValueError:
            pass
    m = TIME_ANY.search(s)
    if m:
        t = _hm(m.group(1), m.group(2))
        if t:
            return dt.datetime.combine(day, t, tz).timestamp()
    return None


def finish(items: list[dict]) -> list[dict]:
    """Trie, enlève les doublons, complète les fins manquantes (début du suivant) et passe minuit."""
    items = [i for i in items if i.get("start") and i.get("title")]
    items.sort(key=lambda i: i["start"])
    out: list[dict] = []
    for i in items:
        if out and abs(out[-1]["start"] - i["start"]) < 60:
            continue
        out.append(i)
    for n, i in enumerate(out):
        nxt = out[n + 1]["start"] if n + 1 < len(out) else None
        if not i.get("end"):
            i["end"] = nxt if nxt and nxt - i["start"] <= 6 * 3600 else i["start"] + 3600
        while i["end"] <= i["start"]:
            i["end"] += 86400
        i["title"] = re.sub(r"\s+", " ", i["title"]).strip()[:200]
    return out


def _roll(items: list[dict]) -> list[dict]:
    """Dans une page d'un jour, une heure qui recule (23h → 0h30) appartient au lendemain."""
    last = None
    shift = 0
    for i in items:
        if last is not None and i["start"] + shift < last - 3 * 3600:
            shift += 86400
        i["start"] += shift
        if i.get("end"):
            i["end"] += shift
        last = i["start"]
    return items


# ---------------------------------------------------------------- mode texte
def parse_text(page: str, tz: ZoneInfo, day: dt.date, skip: str | None = None) -> list[dict]:
    lines = webgrids.text_lines(page)
    skip_re = re.compile(skip or DEFAULT_SKIP)
    items: list[dict] = []
    cur_day = day
    cur: dict | None = None
    for ln in lines:
        dm = webgrids.DAY_RE.match(ln)
        if dm and len(ln) < 40:
            try:
                year = int(dm.group(4)) if dm.group(4) else day.year
                cur_day = dt.date(year, webgrids.MONTHS.index(dm.group(3).lower()) + 1, int(dm.group(2)))
            except ValueError:
                pass
            cur = None
            continue
        rm = RANGE_RE.match(ln)
        sm = None if rm else START_RE.match(ln)
        if rm or (sm and len(ln) <= 60):
            a = _hm(*(rm.group(1, 2) if rm else sm.group(1, 2)))
            if a and (rm or sm.group(2) or re.search(r"[hH]", ln[:4])):
                b = _hm(*rm.group(3, 4)) if rm else None
                rest = (rm.group(5) if rm else sm.group(3)).strip()
                cur = {"start": dt.datetime.combine(cur_day, a, tz).timestamp(),
                       "end": dt.datetime.combine(cur_day, b, tz).timestamp() if b else None,
                       "title": rest if rest and not skip_re.match(rest) else ""}
                items.append(cur)
                continue
        if not cur or skip_re.match(ln) or len(ln) > 300:
            continue
        if not cur["title"]:
            cur["title"] = ln
        elif not cur.get("subtitle") and len(ln) < 160:
            cur["subtitle"] = ln
        elif not cur.get("description") and len(ln) >= 60:
            cur["description"] = ln
    if not any(webgrids.DAY_RE.match(ln) for ln in lines[:5]):
        items = _roll(items)
    return items


# ---------------------------------------------------------------- JSON-LD
def parse_jsonld(page: str, tz: ZoneInfo) -> list[dict]:
    items = []
    for block in re.findall(r'(?is)<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        stack = [data]
        while stack:
            o = stack.pop()
            if isinstance(o, list):
                stack.extend(o)
                continue
            if not isinstance(o, dict):
                continue
            for v in o.values():
                if isinstance(v, (list, dict)):
                    stack.append(v)
            start = o.get("startDate") or o.get("startTime")
            pub = o.get("publication")
            if not start and isinstance(pub, dict):
                start = pub.get("startDate")
                o = {**o, "endDate": o.get("endDate") or pub.get("endDate")}
            if not start or not (o.get("name") or o.get("headline")):
                continue
            a = to_ts(start, dt.date.today(), tz)
            if not a:
                continue
            img = o.get("image")
            if isinstance(img, dict):
                img = img.get("url")
            elif isinstance(img, list):
                img = img[0] if img and isinstance(img[0], str) else None
            people = o.get("actor") or o.get("performer") or o.get("author")
            if isinstance(people, dict):
                people = [people]
            hosts = ", ".join(p.get("name") for p in people if isinstance(p, dict) and p.get("name")) if isinstance(people, list) else None
            items.append({"start": a, "end": to_ts(o.get("endDate") or o.get("endTime"), dt.date.today(), tz),
                          "title": o.get("name") or o.get("headline"), "description": o.get("description"),
                          "image": img if isinstance(img, str) else None, "hosts": hosts or None,
                          "url": o.get("url") if isinstance(o.get("url"), str) else None})
    return items


# ---------------------------------------------------------------- mode CSS
def parse_css(page: str, tz: ZoneInfo, day: dt.date, sel: dict, base: str = "") -> list[dict]:
    from urllib.parse import urljoin

    from bs4 import BeautifulSoup

    soup = BeautifulSoup(page, "html.parser")
    items = []
    iso = False

    def pick(node, css: str | None, attr_default: str | None = None):
        if not css:
            return None
        css, _, attr = css.partition("@")
        el = node.select_one(css) if css.strip() else node
        if el is None:
            return None
        attr = attr or attr_default
        if attr:
            v = el.get(attr)
            return " ".join(v) if isinstance(v, list) else v
        if el.name == "time" and el.get("datetime"):
            return el.get("datetime")
        return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip() or None

    try:
        blocks = soup.select(sel["item"])
    except Exception as e:
        raise ScraperError(f"sélecteur de bloc invalide : {e}")
    for b in blocks:
        try:
            start_txt = pick(b, sel.get("start"))
            end_txt = pick(b, sel.get("end"))
            title = pick(b, sel.get("title"))
        except Exception as e:
            raise ScraperError(f"sélecteur invalide : {e}")
        if not title:
            continue
        rm = RANGE_RE.match(start_txt or "") if start_txt and not end_txt else None
        a = to_ts(start_txt, day, tz)
        z = to_ts(end_txt, day, tz) if end_txt else (
            dt.datetime.combine(day, _hm(*rm.group(3, 4)), tz).timestamp() if rm and _hm(*rm.group(3, 4)) else None)
        if not a:
            continue
        iso = iso or bool(re.match(r"^\d{4}-|^\d{9,}", str(start_txt)))
        img = pick(b, sel.get("image"), "src")
        link = pick(b, sel.get("url"), "href")
        items.append({"start": a, "end": z, "title": title, "subtitle": pick(b, sel.get("subtitle")),
                      "hosts": pick(b, sel.get("hosts")), "description": pick(b, sel.get("description")),
                      "image": urljoin(base, img) if img else None, "url": urljoin(base, link) if link else None})
    return items if iso else _roll(items)


# ---------------------------------------------------------------- mode JSON
def _path(o, path: str):
    for part in [p for p in re.split(r"\.|\[(\d+)\]", path or "") if p]:
        if isinstance(o, list) and part.isdigit():
            o = o[int(part)] if int(part) < len(o) else None
        elif isinstance(o, dict):
            o = o.get(part)
        else:
            return None
    return o


def parse_json(data, tz: ZoneInfo, day: dt.date, f: dict) -> list[dict]:
    rows = _path(data, f.get("items", "")) if f.get("items") else data
    if isinstance(rows, dict):
        rows = list(rows.values())
    if not isinstance(rows, list):
        raise ScraperError("mode JSON : la liste des émissions est introuvable (champ « liste »)")
    items = []
    for r in rows:
        title = _path(r, f.get("title", "title"))
        a = to_ts(_path(r, f.get("start", "start")), day, tz)
        if not title or not a:
            continue
        it = {"start": a, "end": to_ts(_path(r, f["end"]), day, tz) if f.get("end") else None, "title": str(title)}
        for k in ("subtitle", "hosts", "description", "image", "url"):
            if f.get(k):
                v = _path(r, f[k])
                if isinstance(v, list):
                    v = ", ".join(str(x.get("name", x)) if isinstance(x, dict) else str(x) for x in v)
                it[k] = str(v) if v not in (None, "") else None
        items.append(it)
    return items


# ---------------------------------------------------------------- lecture
def run(cfg: dict, tz: ZoneInfo, today: dt.date | None = None) -> dict:
    """Lit toutes les pages et renvoie {"items": [...], "pages": [{url, count, error}]}."""
    cfg = clean(cfg)
    items: list[dict] = []
    pages = []
    for url, day in urls(cfg, tz, today):
        try:
            r = get(url)
            mode = cfg["mode"]
            if mode == "json":
                try:
                    got = parse_json(r.json(), tz, day, cfg.get("json") or {})
                except ValueError:
                    raise ScraperError("la réponse n'est pas du JSON")
            elif mode == "css":
                got = parse_css(r.text, tz, day, cfg["css"], str(r.url))
            elif mode == "texte":
                got = parse_text(r.text, tz, day, cfg.get("skip"))
            else:
                got = parse_jsonld(r.text, tz) or parse_text(r.text, tz, day, cfg.get("skip"))
            items += got
            pages.append({"url": url, "count": len(got)})
        except (ScraperError, httpx.HTTPError) as e:
            pages.append({"url": url, "count": 0, "error": str(e) or e.__class__.__name__})
    return {"items": finish(items), "pages": pages}


def fetch(cfg: dict, tz: ZoneInfo) -> list[dict]:
    res = run(cfg, tz)
    if not res["items"]:
        errs = [p["error"] for p in res["pages"] if p.get("error")]
        if errs:
            raise ScraperError(errs[0])
    return res["items"]
