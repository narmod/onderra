"""Grilles lues sur les sites des radios qui n'ont ni API ni RadioDNS.

Chaque lecteur prend la page publique de la grille et en tire les créneaux. Les sites changent :
en cas d'échec, la radio garde simplement la grille perso.
"""
from __future__ import annotations

import datetime as dt
import html as _html
import re
from zoneinfo import ZoneInfo

import httpx

UA = "Mozilla/5.0 (compatible; Onderra/0.5; +https://github.com/narmod/onderra)"
MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
          "novembre", "décembre"]
DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]

# nom de radio (minuscules) → lecteur
KNOWN = {"sud radio": "sudradio", "europe 1": "europe1", "europe1": "europe1"}


def guess(name: str) -> str | None:
    n = re.sub(r"\s+", " ", re.sub(r"\(.*?\)", "", (name or "").lower())).strip()
    return KNOWN.get(n)


def text_lines(page: str) -> list[str]:
    page = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", page)
    page = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d|a|span|time|section|article|ul)>", "\n", page)
    page = re.sub(r"<[^>]+>", " ", page)
    raw = []
    for ln in _html.unescape(page).split("\n"):
        ln = re.sub(r"\s+", " ", ln).strip()
        if ln:
            raw.append(ln)
    return merge_times(raw)


TIME_RE = re.compile(r"^\d{1,2}\s*[hH:]\s*\d{2}$")
DASH_RE = re.compile(r"^[-–—à]$")


def merge_times(lines: list[str]) -> list[str]:
    """« 07H00 » « 07H00 » « - » « 10H00 » (heures en éléments séparés) → « 07H00 - 10H00 »."""
    out: list[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if TIME_RE.match(ln):
            j = i
            while j + 1 < len(lines) and lines[j + 1] == ln:  # étiquette répétée
                j += 1
            k = j + 1
            m = re.match(r"^[-–—à]\s*(\d{1,2}\s*[hH:]\s*\d{2})$", lines[k]) if k < len(lines) else None
            if m:
                out.append(f"{ln} - {m.group(1)}")
                i = k + 1
                continue
            if k < len(lines) and DASH_RE.match(lines[k]):
                k += 1
            if k < len(lines) and TIME_RE.match(lines[k]) and lines[k] != ln:
                out.append(f"{ln} - {lines[k]}")
                i = k + 1
                continue
        out.append(ln)
        i += 1
    return out


DAY_RE = re.compile(r"^(lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)\s+(\d{1,2})(?:er)?\s+(" + "|".join(MONTHS) + r")(?:\s+(\d{4}))?\b", re.I)
SLOT_RE = re.compile(r"^(\d{1,2})\s*[hH:]\s*(\d{2})\s*[-–à]+\s*(\d{1,2})\s*[hH:]\s*(\d{2})\b\s*(.*)$")


def parse_day_slots(lines: list[str], tz: ZoneInfo, today: dt.date | None = None) -> list[dict]:
    """Lignes « lundi 21 décembre » puis « 05H00 - 07H00 », titre, animateur."""
    today = today or dt.datetime.now(tz).date()
    day = None
    items: list[dict] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        m = DAY_RE.match(ln)
        if m:
            d, mon = int(m.group(2)), MONTHS.index(m.group(3).lower()) + 1
            year = int(m.group(4)) if m.group(4) else today.year
            if not m.group(4) and mon < today.month - 6:
                year += 1
            elif not m.group(4) and mon > today.month + 6:
                year -= 1
            try:
                day = dt.date(year, mon, d)
            except ValueError:
                day = None
            i += 1
            continue
        s = SLOT_RE.match(ln)
        if s and day:
            h1, m1, h2, m2 = (int(x) for x in s.groups()[:4])
            start = dt.datetime(day.year, day.month, day.day, h1 % 24, m1, tzinfo=tz)
            end = dt.datetime(day.year, day.month, day.day, h2 % 24, m2, tzinfo=tz)
            if end <= start:
                end += dt.timedelta(days=1)
            rest = s.group(5).strip()
            following = []
            j = i + 1
            while j < len(lines) and len(following) < 4 and not SLOT_RE.match(lines[j]) and not DAY_RE.match(lines[j]):
                following.append(lines[j])
                j += 1
            title = rest or (following.pop(0) if following else "")
            rerun = any(re.search(r"rediffusion", x, re.I) for x in following + [title])
            title = re.sub(r"(?i)\s*[-–(]*\s*rediffusion\s*\)?", "", title).strip()
            desc = next((re.sub(r"(?i)^au programme( aujourd'hui)?\s*:\s*", "", x) for x in following
                         if re.match(r"(?i)au programme", x)), None)
            hosts = next((x for x in following if not re.search(r"(?i)rediffusion|écouter|replay|podcast|^au programme", x)
                          and len(x) < 80), None)
            if title:
                items.append({"start": start.timestamp(), "end": end.timestamp(), "title": title,
                              "subtitle": "Rediffusion" if rerun else None, "hosts": hosts, "description": desc, "url": None})
            i = j
            continue
        i += 1
    # les chroniques sont des créneaux inclus dans une émission : on ne garde que les émissions
    items.sort(key=lambda x: (x["start"], -(x["end"] - x["start"])))
    out: list[dict] = []
    for it in items:
        if out and it["start"] >= out[-1]["start"] and it["end"] <= out[-1]["end"] and it is not out[-1]:
            continue
        out.append(it)
    return out


def fetch(ref: str, tz: ZoneInfo) -> list[dict]:
    if ref == "sudradio":
        items: list[dict] = []
        with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as c:
            for week in (0, 1):
                r = c.get("https://www.sudradio.fr/programmes", params={"week": week})
                if r.status_code != 200:
                    raise RuntimeError(f"sudradio.fr a répondu {r.status_code}")
                items += parse_day_slots(text_lines(r.text), tz)
        seen = set()
        return [x for x in items if not (x["start"] in seen or seen.add(x["start"]))]
    if ref == "europe1":
        with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as c:
            r = c.get("https://www.europe1.fr/grille-des-programmes")
        if r.status_code != 200:
            raise RuntimeError(f"europe1.fr a répondu {r.status_code}")
        return parse_week_panels(r.text, tz)
    return []


RF_SLUGS = {"FRANCEINTER": "franceinter", "FRANCEINFO": "franceinfo", "FRANCECULTURE": "franceculture",
            "FRANCEMUSIQUE": "francemusique", "FIP": "fip", "MOUV": "mouv"}
DATE_LINE = re.compile(r"^(lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)\s+(\d{1,2})(?:er)?\s+(" + "|".join(MONTHS) + r")\s+(\d{4})$", re.I)
START_RE = re.compile(r"^(\d{1,2})\s*h\s*(\d{2})$", re.I)
SKIP = re.compile(r"(?i)^(écouter|voir plus|ajouter à une playlist|options épisode|sélectionné|en direct)$")


def parse_radiofrance_page(lines: list[str], tz: ZoneInfo, day: dt.date) -> list[dict]:
    """Page « grille-programmes » de radiofrance.fr : « 06h00 », titre, sous-titre, « Samedi 19 décembre 2026 »."""
    items: list[dict] = []
    i = 0
    while i < len(lines):
        m = START_RE.match(lines[i])
        if not m:
            i += 1
            continue
        block = []
        j = i + 1
        d = None
        while j < len(lines) and not START_RE.match(lines[j]) and len(block) < 6:
            dm = DATE_LINE.match(lines[j])
            if dm:
                d = dt.date(int(dm.group(4)), MONTHS.index(dm.group(3).lower()) + 1, int(dm.group(2)))
                j += 1
                break
            if not SKIP.match(lines[j]):
                block.append(lines[j])
            j += 1
        if block and d:
            start = dt.datetime(d.year, d.month, d.day, int(m.group(1)) % 24, int(m.group(2)), tzinfo=tz).timestamp()
            title = block[0]
            sub = next((x for x in block[1:] if x != title), None)
            items.append({"start": start, "end": None, "title": title, "subtitle": sub, "hosts": None, "url": None})
        i = j
    items.sort(key=lambda x: x["start"])
    for a, b in zip(items, items[1:]):
        a["end"] = b["start"]
    if items:
        items[-1]["end"] = items[-1]["start"] + 3600
    return [x for x in items if x["end"] > x["start"]]


def fetch_radiofrance_site(code: str, tz: ZoneInfo, days: int = 7) -> list[dict]:
    slug = RF_SLUGS.get(code, code.lower())
    today = dt.datetime.now(tz).date()
    items: list[dict] = []
    with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as c:
        for off in range(-1, days):
            d = today + dt.timedelta(days=off)
            r = c.get(f"https://www.radiofrance.fr/{slug}/grille-programmes", params={"date": d.strftime("%d-%m-%Y")})
            if r.status_code != 200:
                if off <= 0:
                    raise RuntimeError(f"radiofrance.fr a répondu {r.status_code}")
                break
            got = parse_radiofrance_page(text_lines(r.text), tz, d)
            # la dernière émission d'un jour se termine au début du jour suivant
            if items and got and items[-1]["start"] < got[0]["start"] and items[-1]["end"] > got[0]["start"]:
                items[-1]["end"] = got[0]["start"]
            items += [x for x in got if not items or x["start"] > items[-1]["start"]]
    return items


def parse_week_panels(page: str, tz: ZoneInfo, today: dt.date | None = None) -> list[dict]:
    """Grille-type en 7 onglets (lundi → dimanche), appliquée aux 7 prochains jours."""
    chunks = [c[c.find(">") + 1:] for c in re.split(r'role="tabpanel"', page)[1:]]
    if len(chunks) < 7:
        raise RuntimeError(f"grille : {len(chunks)} onglets de jour trouvés au lieu de 7")
    today = today or dt.datetime.now(tz).date()
    items: list[dict] = []
    for off in range(-1, 7):
        d = today + dt.timedelta(days=off)
        head = f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} {d.year}"
        items += parse_day_slots([head] + text_lines(chunks[d.weekday()]), tz, today)
    return items
