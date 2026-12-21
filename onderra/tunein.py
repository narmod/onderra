"""Grilles TuneIn (annuaire RadioTime, OPML/JSON public) : couvre la plupart des radios françaises.

Format non documenté officiellement : lecture tolérante, réponse brute visible via
/api/stations/<id>/tunein-raw pour vérifier.
"""
from __future__ import annotations

import datetime as dt
import re
import unicodedata
from zoneinfo import ZoneInfo

import httpx

BASE = "https://opml.radiotime.com"
UA = "Mozilla/5.0 (compatible; Onderra/0.5; +https://github.com/narmod/onderra)"


def _client() -> httpx.Client:
    return httpx.Client(timeout=15, follow_redirects=True, headers={"User-Agent": UA})


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c)).replace("&", " et ")
    return re.sub(r"[^a-z0-9]", "", s)


def candidates(query: str, client: httpx.Client, types: bool = True) -> list[dict]:
    params = {"query": query, "render": "json"}
    if types:
        params["types"] = "station"
    r = client.get(f"{BASE}/Search.ashx", params=params)
    r.raise_for_status()
    out = []
    for it in _walk(r.json().get("body", [])):
        gid = str(it.get("guide_id") or "")
        if gid.startswith("s") and it.get("text"):
            out.append({"id": gid, "text": it["text"], "subtext": it.get("subtext"),
                        "reliability": it.get("reliability")})
    return out


def ranked(name: str, client: httpx.Client | None = None) -> list[str]:
    """Identifiants TuneIn (sNNNN) qui correspondent au nom, du plus probable au moins probable.
    « RIRE & CHANSONS » passe avant « RIRE ET CHANSONS SKETCHES » (webradio dérivée, sans grille)."""
    own = client is None
    c = client or _client()
    clean = re.sub(r"\(.*?\)", "", name).strip()
    short = " ".join(clean.split()[:2])
    bare = re.sub(r"(?i)^radio\s+", "", clean)
    seen, cands = set(), []
    try:
        for q, types in ((clean, True), (clean, False), (bare, True), (short, False)):
            if not q:
                continue
            try:
                got = candidates(q, c, types)
            except (httpx.HTTPError, ValueError):
                got = []
            for it in got:
                if it["id"] not in seen:
                    seen.add(it["id"])
                    cands.append(it)
            if len(cands) >= 8:
                break
    finally:
        if own:
            c.close()
    want = {_norm(clean), _norm(bare), "radio" + _norm(bare)}
    want_short = _norm(short)
    scored = []
    for i, it in enumerate(cands):
        t = re.sub(r"\b\d{2,3}([.,]\d)?\b", "", it["text"])  # « RTL 104.3 » → « RTL »
        nt = _norm(t)
        if not nt:
            continue
        score = 4 if nt in want else 3 if nt == want_short else 2 if any(w and (w in nt or nt in w) for w in want) else 0
        if score:
            scored.append((-score, len(nt), i, it["id"]))  # à score égal : le nom le plus court (la station mère)
    return [x[3] for x in sorted(scored)]


def search(name: str, client: httpx.Client | None = None) -> str | None:
    """Identifiant TuneIn (sNNNN) de la radio dont le nom correspond le mieux."""
    r = ranked(name, client)
    return r[0] if r else None


def _time(v, tz: ZoneInfo) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    if not isinstance(v, str) or not v:
        return None
    try:
        t = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.timestamp()


def schedule_raw(gid: str, day: dt.date | None = None) -> dict:
    params = {"c": "schedule", "id": gid, "render": "json"}
    if day:
        params["start"] = day.strftime("%Y%m%d")
    with _client() as c:
        r = c.get(f"{BASE}/Browse.ashx", params=params)
        r.raise_for_status()
        return r.json()


def parse_schedule(data: dict, tz: ZoneInfo) -> list[dict]:
    out = []
    for it in _walk(data.get("body", [])):
        start = _time(it.get("start_utc") or it.get("start") or it.get("start_time") or it.get("startTime"), tz)
        dur = it.get("duration") or it.get("length")
        try:
            dur = float(dur)
        except (TypeError, ValueError):
            dur = None
        end = _time(it.get("end") or it.get("end_time"), tz) or (start + dur if start and dur else None)
        title = (it.get("text") or it.get("title") or "").strip()
        if not start or not end or end <= start or not title:
            continue
        sub = (it.get("subtext") or it.get("description") or "").strip() or None
        out.append({"start": start, "end": end, "title": title, "subtitle": sub if sub != title else None,
                    "image": it.get("image") or None, "hosts": None, "url": None})
    out.sort(key=lambda x: x["start"])
    return out


def fetch(gid: str, tz: ZoneInfo, days: int = 7) -> list[dict]:
    today = dt.datetime.now(tz).date()
    items: list[dict] = []
    seen = set()
    for off in range(-1, days):
        try:
            got = parse_schedule(schedule_raw(gid, today + dt.timedelta(days=off)), tz)
        except httpx.HTTPError:
            continue
        for x in got:
            if x["start"] not in seen:
                seen.add(x["start"])
                items.append(x)
        if off == -1 and not got:
            # le paramètre de date n'est peut-être pas pris en compte : une seule lecture suffit
            items += [x for x in parse_schedule(schedule_raw(gid), tz) if x["start"] not in seen]
            break
    return sorted(items, key=lambda x: x["start"])
