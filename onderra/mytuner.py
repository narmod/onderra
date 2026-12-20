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
KNOWN = {"rtl": "https://mytuner-radio.com/fr/radio/radio-rtl-direct-408797/"}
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
    week = parse_week(r.text)
    if not week:
        raise ValueError("pas de grille sur cette page myTuner")
    return expand(week, tz)
