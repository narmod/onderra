"""Grilles hebdomadaires publiées par myTuner Radio (mytuner-radio.com).

Chaque page de radio contient sept tableaux (#radio-programming-monday … sunday), une ligne par émission :
« 07:00 - 09:00 » puis « RTL Matin - Yves Calvi ». La semaine type est recopiée sur les jours lus.
"""
from __future__ import annotations

import datetime as dt
import html as _html
import re
from zoneinfo import ZoneInfo

import httpx

from . import webgrids

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
# nom de radio (minuscules) → page myTuner
KNOWN = {"rtl": "https://mytuner-radio.com/fr/radio/radio-rtl-direct-408797/",
         "rtl2": "https://mytuner-radio.com/fr/radio/radio-rtl-2-direct-407798/",
         "rtl 2": "https://mytuner-radio.com/fr/radio/radio-rtl-2-direct-407798/",
         "nostalgie": "https://mytuner-radio.com/fr/radio/radio-nostalgie-410610/"}
BASE = "https://mytuner-radio.com"
LAST_PAGE: dict[str, str] = {}   # dernière page lue (pour le logo de la radio)


def logo(url: str) -> str | None:
    """Logo de la radio sur sa page myTuner (og:image)."""
    page = LAST_PAGE.get(url) or ""
    m = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', page) or \
        re.search(r'<meta[^>]+content="([^"]+)"[^>]+property="og:image"', page)
    return _html.unescape(m.group(1)) if m and m.group(1).startswith("https://") else None
LINK = re.compile(r'href="(?:https://mytuner-radio\.com)?(/fr/radio/([a-z0-9-]+?)-(\d+)/)"')
ROW = re.compile(r"(?is)<tr[^>]*>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>")
SLOT = re.compile(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})")


def guess(name: str) -> str | None:
    n = re.sub(r"\s+", " ", re.sub(r"\(.*?\)", "", (name or "").lower())).strip()
    return KNOWN.get(n)


def _text(s: str) -> str:
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def parse_week(page: str) -> dict[int, list[tuple[int, int, str, str | None]]]:
    """{jour 0-6: [(début min, fin min, titre, animateurs)]}"""
    week: dict[int, list] = {}
    for wd, name in enumerate(WEEKDAYS):
        m = re.search(rf'(?is)id="radio-programming-{name}"[^>]*>(.*?)</table>', page)
        if not m:
            continue
        rows = []
        for when, what in ROW.findall(m.group(1)):
            s = SLOT.search(_text(when))
            title = _text(what)
            if not s or not title:
                continue
            a = int(s.group(1)) * 60 + int(s.group(2))
            b = int(s.group(3)) * 60 + int(s.group(4))
            if b <= a:
                b += 24 * 60
            hosts = None
            if " - " in title:
                t, h = title.rsplit(" - ", 1)
                if t.strip() and h.strip() and len(h) < 120:
                    title, hosts = t.strip(), h.strip()
            rows.append((a, b, title, hosts))
        if rows:
            week[wd] = rows
    return week


def expand(week: dict, tz: ZoneInfo, today: dt.date | None = None, days: int = 7) -> list[dict]:
    today = today or dt.datetime.now(tz).date()
    items = []
    for i in range(-1, days):
        d = today + dt.timedelta(days=i)
        base = dt.datetime.combine(d, dt.time(), tz)
        for a, b, title, hosts in week.get(d.weekday(), []):
            start = base + dt.timedelta(minutes=a)
            end = base + dt.timedelta(minutes=b)
            items.append({"start": start.timestamp(), "end": end.timestamp(), "title": title, "hosts": hosts})
    items.sort(key=lambda x: x["start"])
    return items


def fetch(url: str, tz: ZoneInfo) -> list[dict]:
    if not re.match(r"^https://([a-z]+\.)?mytuner-radio\.com/", url or ""):
        raise ValueError("adresse myTuner attendue (https://mytuner-radio.com/…)")
    with httpx.Client(timeout=20, follow_redirects=True,
                      headers={"User-Agent": webgrids.UA, "Accept-Language": "fr-FR,fr;q=0.9"}) as c:
        r = c.get(url)
    if r.status_code >= 400:
        raise ValueError(f"myTuner a répondu {r.status_code}")
    LAST_PAGE[url] = r.text[:400000]
    week = parse_week(r.text)
    if not week:
        raise ValueError("pas de grille sur cette page myTuner")
    return expand(week, tz)


def slug_name(slug: str) -> str:
    """« radio-rtl-2-direct » → « rtl 2 »."""
    s = re.sub(r"^radio-", "", slug)
    s = re.sub(r"-(direct|en-direct|live|ecouter|fm)$", "", s)
    return s.replace("-", " ")


def discover(name: str, log=None, db=None) -> str | None:
    """Cherche la page myTuner d'une radio. Le site n'a plus de page de recherche (404) : on suit les
    « stations connexes » des pages françaises déjà connues, de proche en proche, et on garde l'index
    (nom → page) en mémoire d'une fois sur l'autre (kv mytuner_index), 40 pages lues au plus par appel."""
    from .multisource import same_radio
    known = guess(name)
    if known:
        return known
    idx = (db.get("mytuner_index") if db else None) or {"pages": {}, "todo": sorted(set(KNOWN.values())), "done": []}

    def lookup():
        for nm, url in idx["pages"].items():
            if same_radio(nm, name):
                return url
        return None

    hit = lookup()
    if hit:
        return hit
    done = set(idx["done"])
    budget = 40
    with httpx.Client(timeout=15, follow_redirects=True,
                      headers={"User-Agent": webgrids.UA, "Accept-Language": "fr-FR,fr;q=0.9"}) as c:
        while idx["todo"] and budget > 0:
            page = idx["todo"].pop(0)
            if page in done:
                continue
            done.add(page)
            budget -= 1
            try:
                r = c.get(page)
            except httpx.HTTPError as e:
                if log:
                    log(f"myTuner {page} : {e.__class__.__name__}")
                continue
            if r.status_code >= 400:
                continue
            for path, slug, _id in LINK.findall(r.text):
                url = BASE + path
                idx["pages"].setdefault(slug_name(slug), url)
                if url not in done and url not in idx["todo"]:
                    idx["todo"].append(url)
            hit = lookup()
            if hit:
                break
    idx["done"] = sorted(done)[-3000:]
    idx["todo"] = idx["todo"][:3000]
    if db:
        db.set("mytuner_index", idx)
    if not hit and log:
        log(f"pas trouvée parmi {len(idx['pages'])} radios myTuner connues")
    return hit
