"""Grilles lues directement sur le site des radios, sans réglage, sans IA et sans service extérieur.

Le module ne connaît aucun site à l'avance. Il :
1. trouve la page « grille » à partir du site de la radio (liens « grille », « programmes »… et adresses
   habituelles) ;
2. repère dans la page les heures (balise time, attributs data-start/data-end, textes « 06h00 - 09h00 ») ;
3. cherche le bloc HTML qui se répète autour de ces heures (une carte par émission) et en tire titre,
   animateurs, résumé, image et lien, d'après le rôle des éléments (titres, classes « title », « author »…) ;
4. teste chaque découpage possible et garde celui qui donne la grille la plus plausible (journée couverte,
   durées réalistes) ;
5. complète les résumés manquants avec la description de la page de l'émission (balises meta).

Si un site change de présentation, l'analyse repart de zéro au prochain passage : rien n'est écrit en dur.
Si la grille s'effondre (vide ou bien plus courte que la fois d'avant), la page est cherchée à nouveau.
"""
from __future__ import annotations

import datetime as dt
import html as _html
import re
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")
DAYS_FR = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
DAYS_EN = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS_FR = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
             "novembre", "décembre"]
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
SKIP = {"script", "style", "noscript", "svg", "template", "iframe"}
COMMON_PATHS = ["/grille", "/grille-des-programmes", "/grille-programmes", "/grille-emissions", "/grille-radio",
                "/la-grille", "/programmes", "/programme", "/programmation", "/planning", "/emissions"]
LINK_WORDS = [(re.compile(r"grille", re.I), 5), (re.compile(r"programm", re.I), 4), (re.compile(r"planning", re.I), 3),
              (re.compile(r"[ée]missions?\b", re.I), 1), (re.compile(r"schedule", re.I), 3)]
MIN_ITEMS = 6          # en dessous, ce n'est pas une grille
MIN_SCORE = 10         # heures de journée couvertes au moins
MAX_PAGES = 14          # pages essayées au plus pendant une recherche
MAX_DETAIL_FETCH = 12   # pages d'émission lues au plus par passage (résumés)
DETAIL_TTL = 7 * 86400

# --------------------------------------------------------------------------- arbre HTML minimal


class Node:
    __slots__ = ("tag", "attrs", "kids", "parent", "idx")

    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.kids, self.parent = tag, attrs, [], parent
        self.idx = 0

    def cls(self) -> list[str]:
        return (self.attrs.get("class") or "").split()

    def text(self, skip: set | None = None) -> str:
        out = []

        def walk(n):
            for k in n.kids:
                if isinstance(k, str):
                    out.append(k)
                elif not (skip and id(k) in skip):
                    if k.tag in ("br", "p", "div", "li"):
                        out.append(" ")
                    walk(k)
        walk(self)
        return re.sub(r"\s+", " ", _html.unescape("".join(out))).strip()

    def iter(self):
        stack = [self]
        while stack:
            n = stack.pop()
            yield n
            stack.extend(k for k in reversed(n.kids) if isinstance(k, Node))

    def ancestors(self):
        n = self.parent
        while n is not None:
            yield n
            n = n.parent

    def contains(self, other) -> bool:
        return any(a is self for a in other.ancestors())


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.root = Node("#root", {}, None)
        self.cur = self.root
        self.skip = 0
        self.count = 0
        self.metas: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag in SKIP or tag == getattr(self, "_skiptag", None):
                self.skip += 1
            return
        a = {k: (v or "") for k, v in attrs}
        if tag == "button" or ("hidden" in a and re.search(r"progress|live|listen|player|badge|direct", a.get("class", ""), re.I)):
            # bouton « Écouter le direct », barre de progression cachée : rien d'utile pour la grille
            if tag not in VOID:
                self.skip = 1
                self._skiptag = tag
            return
        if tag == "meta":
            k = (a.get("property") or a.get("name") or "").lower()
            if k and a.get("content") and k not in self.metas:
                self.metas[k] = _html.unescape(a["content"])
        if tag in SKIP:
            self.skip = 1
            return
        n = Node(tag, a, self.cur)
        self.count += 1
        n.idx = self.count
        self.cur.kids.append(n)
        if tag not in VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        if tag in SKIP:
            return
        self.handle_starttag(tag, attrs)
        if tag not in VOID and not self.skip and self.cur.tag == tag:
            self.cur = self.cur.parent

    def handle_endtag(self, tag):
        if self.skip:
            if tag in SKIP or tag == getattr(self, "_skiptag", None):
                self.skip -= 1
                if not self.skip:
                    self._skiptag = None
            return
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self.cur = n.parent

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.cur.kids.append(data)

    def handle_entityref(self, name):
        self.handle_data(f"&{name};")

    def handle_charref(self, name):
        self.handle_data(f"&#{name};")


def parse_html(page: str) -> tuple[Node, dict]:
    b = _Builder()
    try:
        b.feed(page)
        b.close()
    except Exception:
        pass
    return b.root, b.metas


# --------------------------------------------------------------------------- heures

T = r"(?:[01]?\d|2[0-4])\s*(?:[hH:]\s*[0-5]\d|[hH])"
TIME_ONLY = re.compile(rf"^\s*(?:de\s+)?({T})\s*(?:(?:-|–|—|à|a|au|>|/)\s*({T}))?\s*$", re.I)
TIME_LEAD = re.compile(rf"^\s*({T})\s*(?:(?:-|–|—|à)\s*({T}))?\s*(?:[:|·•-]\s*)?(.{{2,}})$", re.I)
ISO = re.compile(r"(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d)")


def hm(s: str) -> tuple[int, int] | None:
    m = re.match(r"\s*(\d{1,2})\s*(?:[hH:]\s*(\d\d)?|[hH])?", s or "")
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if h > 24 or mi > 59:
        return None
    return (h % 24, mi) if not (h == 24 and mi == 0) else (24, 0)


class Anchor:
    """Une heure trouvée dans la page : début (et parfois fin), avec la date si la page la donne."""
    __slots__ = ("node", "start", "end", "date", "edate", "consumed")

    def __init__(self, node, start, end=None, date=None, edate=None):
        self.node, self.start, self.end, self.date, self.edate = node, start, end, date, edate
        self.consumed: set = set()


def find_anchors(root: Node) -> list[Anchor]:
    out: list[Anchor] = []
    for n in root.iter():
        if n is root:
            continue
        a = n.attrs
        if re.search(r"duration|duree|durée|length", a.get("class", "") + " " + a.get("itemprop", ""), re.I) \
                or (a.get("datetime") or "").upper().startswith("P"):
            continue
        # 0) horodatage Unix en attribut (starttimeunix="1798344180", data-timestamp…)
        ts = next((v for k, v in a.items() if re.search(r"start|time|timestamp|begin", k, re.I) and re.fullmatch(r"\d{10}(\d{3})?", v or "")), None)
        if ts:
            t = dt.datetime.fromtimestamp(int(ts[:10]), ZoneInfo("Europe/Paris"))
            out.append(Anchor(n, (t.hour, t.minute), date=t.date()))
            continue
        # 1) <time datetime="2026-12-28T06:00:00">
        if n.tag == "time" and a.get("datetime"):
            m = ISO.search(a["datetime"])
            if m:
                out.append(Anchor(n, (int(m.group(4)), int(m.group(5))), date=dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))))
                continue
            t = hm(a["datetime"])
            if t and re.fullmatch(r"\s*\d{1,2}:\d\d(:\d\d)?\s*", a["datetime"]):
                out.append(Anchor(n, t))
                continue
        # 2) data-start="06:00" data-end="09:00" (ou un horodatage)
        ds = a.get("data-start") or a.get("data-start-time") or a.get("data-begin") or a.get("data-time") or a.get("data-hour")
        if ds:
            de = a.get("data-end") or a.get("data-end-time") or a.get("data-stop")
            st = _value_time(ds)
            if st:
                en = _value_time(de) if de else None
                out.append(Anchor(n, st[0], en[0] if en else None, st[1], en[1] if en else None))
                continue
        # 3) texte court qui n'est qu'une heure ou une plage : « 06h00 - 09h00 », « 05H00 », « 0:00 »
        for k in n.kids:
            if isinstance(k, str):
                txt = _html.unescape(k).strip()
                if len(txt) > 24:
                    continue
                m = TIME_ONLY.match(txt)
                if m and re.search(r"\d\s*[hH:]", txt):
                    s, e = hm(m.group(1)), hm(m.group(2)) if m.group(2) else None
                    if s:
                        out.append(Anchor(n, s, e))
    return _merge_neighbours(out)


def _value_time(v: str):
    v = (v or "").strip()
    m = ISO.search(v)
    if m:
        return (int(m.group(4)), int(m.group(5))), dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if re.fullmatch(r"\d{10}(\d{3})?", v):
        t = dt.datetime.fromtimestamp(int(v[:10]), ZoneInfo("Europe/Paris"))
        return (t.hour, t.minute), t.date()
    t = hm(v)
    if t and re.fullmatch(rf"\s*{T}(:\d\d)?\s*", v, re.I):
        return t, None
    return None


def _merge_neighbours(anchors: list[Anchor]) -> list[Anchor]:
    """« <span>05H00</span><span>07H00</span> » : deux heures côte à côte sous le même parent = début et fin."""
    out: list[Anchor] = []
    i = 0
    while i < len(anchors):
        a = anchors[i]
        if a.end is None and i + 1 < len(anchors):
            b = anchors[i + 1]
            same = (b.node.parent is a.node.parent or b.node.parent is a.node or a.node.parent is b.node.parent
                    or (a.node.parent is not None and b.node.parent is not None and b.node.parent.parent is a.node.parent))
            if same and b.end is None and _close(a.node, b.node):
                out.append(Anchor(a.node, a.start, b.start, a.date, b.date))
                i += 2
                continue
        out.append(a)
        i += 1
    return out


def _close(a: Node, b: Node) -> bool:
    """Deux éléments d'heure proches dans la page (pas de titre entre les deux)."""
    pa = a.parent
    if pa is None:
        return False
    lca = pa
    while lca is not None and not lca.contains(b):
        lca = lca.parent
    if lca is None:
        return False
    between = [n for n in lca.iter() if a.idx < n.idx < b.idx and n.tag in ("h1", "h2", "h3", "h4", "h5", "h6", "img", "p", "a")]
    return not between and (b.idx - a.idx) < 8


# --------------------------------------------------------------------------- blocs répétés

STATEFUL = re.compile(r"^(is-|has-|js-|active|current|selected|open|show|hidden|visible|swiper|slick|on$|live|now|en-cours|past|passe|next)", re.I)


def sig(n: Node) -> tuple:
    cls = [c for c in n.cls() if not STATEFUL.match(c) and not re.search(r"\d{2,}", c) and "--" not in c]
    return (n.tag, tuple(sorted(cls)[:3]))


def _has_label(n: Node) -> bool:
    t = re.sub(rf"{T}", " ", n.text(), flags=re.I)
    alts = " ".join(x.attrs.get("alt", "") for x in n.iter() if x.tag == "img")
    return len(re.findall(r"[^\W\d_]", t + " " + alts)) >= 3


def candidates(root: Node, anchors: list[Anchor]) -> dict[tuple, list[Node]]:
    """Pour chaque forme d'élément (balise + classes) entourant des heures : la liste de ces éléments."""
    seen: dict[tuple, dict[int, Node]] = {}
    for a in anchors:
        depth = 0
        for anc in [a.node, *a.node.ancestors()]:
            if anc is root or anc.tag in ("body", "html", "main", "#root"):
                break
            depth += 1
            if depth > 9:
                break
            seen.setdefault(sig(anc), {})[id(anc)] = anc
    return {k: list(v.values()) for k, v in seen.items() if len(v) >= 3}


# --------------------------------------------------------------------------- champs d'une émission

ROLE = {
    "title": re.compile(r"title|titre|name|nom|heading|emission|program(?:me)?-?name|show", re.I),
    "hosts": re.compile(r"host|author|auteur|anim|present|speaker|chroniqueu|journalist|with|avec|people|person", re.I),
    "desc": re.compile(r"desc|resume|résumé|chapo|summary|excerpt|copy|teaser|subtitle|baseline|accroche|intro|text", re.I),
}
LIVE_WORDS = re.compile(r"^\s*(en direct|direct|live|en ce moment|à l'antenne|écouter.*)\s*$", re.I)
HOSTS_IN_TITLE = re.compile(r"\s+(?:avec|présentée? par|par)\s+(.+)$", re.I)


def _real_title(t: str) -> bool:
    t = re.sub(rf"{T}", " ", t or "", flags=re.I)
    return len(re.findall(r"[^\W\d_]", t)) >= 3


def _clean_title(t: str) -> str:
    t = re.sub(rf"^\s*{T}\s*(?:(?:-|–|—|à)\s*{T})?\s*[:|·•-]?\s*", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" -–|·•:")


def fields(block: Node, base: str, inner_blocks: list[Node]) -> dict:
    """Titre, animateurs, résumé, image et lien d'un bloc (en ignorant les sous-blocs : chroniques…)."""
    skip = {id(b) for b in inner_blocks}

    def own_nodes():
        stack = list(reversed([k for k in block.kids if isinstance(k, Node)]))
        while stack:
            n = stack.pop()
            if id(n) in skip:
                continue
            yield n
            stack.extend(k for k in reversed(n.kids) if isinstance(k, Node))

    nodes = list(own_nodes())

    def role_text(role):
        for n in nodes:
            c = " ".join(n.cls()) + " " + (n.attrs.get("itemprop") or "")
            if ROLE[role].search(c) and not (role != "title" and ROLE["title"].search(c) and not ROLE[role].search(c.replace("title", ""))):
                t = n.text(skip)
                if t and not TIME_ONLY.match(t):
                    return t
        return ""

    title, src = "", "heading"
    for n in nodes:  # vrais titres d'abord : h1-h6, role="heading"
        if n.tag in ("h1", "h2", "h3", "h4", "h5", "h6") or n.attrs.get("role") == "heading":
            t = n.text(skip)
            if _real_title(t) and not LIVE_WORDS.match(t):
                title = t
                break
    if not title:
        src = "other"
    if not title:
        title = role_text("title")
    if not title:
        for n in nodes:
            if n.tag in ("strong", "b"):
                t = n.text(skip)
                if t and not TIME_ONLY.match(t):
                    title = t
                    break
    if not title:
        for n in nodes:
            if n.tag == "a" and n.text(skip) and not TIME_ONLY.match(n.text(skip)):
                title = n.text(skip)
                break
    img = None
    for n in nodes:
        if n.tag == "img":
            alt = (n.attrs.get("alt") or "").strip()
            if not title and alt and not re.search(r"grille|banni[eè]re|visuel|logo|vignette|\b20\d\d\b", alt, re.I):
                title, src = alt, "alt"
            src = n.attrs.get("data-src") or n.attrs.get("data-lazy-src") or n.attrs.get("src") or ""
            if not src or src.startswith("data:"):
                ss = n.attrs.get("data-srcset") or n.attrs.get("srcset") or ""
                src = ss.split(",")[0].split(" ")[0] if ss else ""
            if src and not src.startswith("data:"):
                img = urljoin(base, src)
                break
        st = n.attrs.get("style") or ""
        m = re.search(r"background(?:-image)?\s*:\s*url\(['\"]?([^'\")]+)", st)
        if m:
            img = urljoin(base, m.group(1))
            break
    if not title:
        title = _clean_title(block.text(skip))[:90]
    title = _clean_title(_html.unescape(title))[:160]
    hosts = role_text("hosts")
    desc = ""
    for n in nodes:
        c = " ".join(n.cls()) + " " + (n.attrs.get("itemprop") or "")
        if ROLE["desc"].search(c) and not re.search(r"title|titre|heading", c, re.I):
            t = n.text(skip)
            if len(t) >= 15 and t != title and (not desc or len(t) < len(desc)) and not t.startswith(title):
                desc = t
    if desc == title:
        desc = ""
    if hosts == title:
        hosts = ""
    if not hosts:
        m = HOSTS_IN_TITLE.search(title)
        if m and len(m.group(1)) < 60:
            hosts = m.group(1)
            title = title[:m.start()].strip()
    hosts = re.sub(r"^(?:avec|par)\s+", "", hosts, flags=re.I)[:120]
    if hosts and title and (title.lower() in hosts.lower() or hosts.lower() in title.lower()):
        hosts = ""
    if desc and re.fullmatch(r"(?i)\s*(lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)?\s*\d{1,2}\s+\w+\s+\d{4}\s*|\s*[-–]\s*", desc):
        desc = ""
    link = None
    for n in [block, *nodes]:
        h = n.attrs.get("href") if n.tag == "a" else None
        if h and not h.startswith(("#", "javascript:", "mailto:")):
            link = urljoin(base, h)
            break
    if link is None:
        for anc in block.ancestors():
            if anc.tag == "a" and anc.attrs.get("href"):
                link = urljoin(base, anc.attrs["href"])
                break
    return {"title": title, "hosts": hosts or None, "description": desc[:600] or None, "image": img, "url": link, "tsrc": src}


# --------------------------------------------------------------------------- jours

def _day_marker(n: Node, week: list[dt.date]) -> dt.date | None:
    """Le jour d'un conteneur : id/classe/attribut « lundi », data-day="1", ou une date écrite."""
    blob = " ".join([n.attrs.get("id", ""), n.attrs.get("class", ""), n.attrs.get("aria-labelledby", ""),
                     n.attrs.get("data-day", ""), n.attrs.get("data-date", ""), n.attrs.get("aria-label", ""),
                     n.attrs.get("data-tab", ""), n.attrs.get("data-wg-day", "")]).lower()
    m = re.search(r"(\d{4})-(\d\d)-(\d\d)", blob)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    for i, d in enumerate(DAYS_FR):
        if re.search(rf"\b{d}\b|panel-{d}|-{d}\b", blob):
            return week[i]
    for i, d in enumerate(DAYS_EN):
        if re.search(rf"\b{d}\b", blob):
            return week[i]
    for k, v in n.attrs.items():
        if re.search(r"day$", k) and re.fullmatch(r"[1-7]", v or ""):
            return week[int(v) - 1]
    return None


def _heading_day(n: Node, week: list[dt.date], today: dt.date) -> dt.date | None:
    """Premier texte d'un conteneur de jour : « Lundi 29 », « 29/12 »."""
    for k in n.kids[:4]:
        t = (k if isinstance(k, str) else k.text())[:40].lower()
        m = re.search(r"\b(\d{1,2})[/.](\d{1,2})\b", t)
        if m:
            try:
                d = dt.date(today.year, int(m.group(2)), int(m.group(1)))
                if abs((d - today).days) > 200:
                    d = d.replace(year=today.year + (1 if d < today else -1))
                if abs((d - today).days) <= 14:
                    return d
            except ValueError:
                pass
        for i, d in enumerate(DAYS_FR):
            if t.startswith(d) or re.match(rf"\s*{d}\b", t):
                return week[i]
    return None


def page_date(url: str, today: dt.date) -> dt.date | None:
    m = re.search(r"(\d{2})-(\d{2})-(\d{4})", url) or re.search(r"(\d{4})-(\d{2})-(\d{2})", url)
    if not m:
        return None
    g = m.groups()
    try:
        return dt.date(int(g[2]), int(g[1]), int(g[0])) if len(g[0]) == 2 else dt.date(int(g[0]), int(g[1]), int(g[2]))
    except ValueError:
        return None


def date_template(url: str, day: dt.date) -> str | None:
    """Adresse avec la date du jour dedans (« /grille/27-12-2026 ») → modèle pour lire les jours suivants."""
    for fmt in ("%d-%m-%Y", "%Y-%m-%d", "%Y%m%d", "%d/%m/%Y"):
        s = day.strftime(fmt)
        if s in url:
            return url.replace(s, "{" + fmt + "}")
    return None


# --------------------------------------------------------------------------- découpage → grille

def build(blocks: list[Node], anchors: list[Anchor], others: list[Node], base: str, tz: ZoneInfo,
          day0: dt.date, today: dt.date) -> list[dict]:
    week = [today - dt.timedelta(days=today.weekday()) + dt.timedelta(days=i) for i in range(7)]
    by_block: list[tuple[Node, Anchor]] = []
    pos = {id(a.node): a for a in anchors}
    for b in blocks:
        first = None
        if id(b) in pos:
            first = pos[id(b)]
        else:
            inside = [x for x in others if x is not b and b.contains(x)]
            per_sig: dict[tuple, int] = {}
            for x in inside:
                per_sig[sig(x)] = per_sig.get(sig(x), 0) + 1
            inner = {id(x) for x in inside if per_sig[sig(x)] >= 2}
            mine = []
            for n in b.iter():
                if id(n) in pos:
                    # heure qui appartient à un sous-bloc répété (chronique) : pas celle de l'émission
                    if any(id(anc) in inner for anc in [n, *n.ancestors()] if anc is not b and b.contains(anc)):
                        continue
                    mine.append(pos[id(n)])
            # une heure donnée par la machine (datetime, data-start) l'emporte sur une heure écrite dans un texte
            first = next((a for a in mine if a.date), None) or (mine[0] if mine else None)
        if first:
            by_block.append((b, first))
    if len(by_block) < 3:
        return []
    raw = []
    cache_day: dict[int, dt.date | None] = {}
    for b, a in by_block:
        day = a.date
        if day is None:
            for anc in [b, *b.ancestors()]:
                k = id(anc)
                if k not in cache_day:
                    cache_day[k] = _day_marker(anc, week) or (_heading_day(anc, week, today) if anc.parent is not None and len(anc.kids) > 2 else None)
                if cache_day[k]:
                    day = cache_day[k]
                    break
        inside = [x for x in others if x is not b and b.contains(x)]
        cnt: dict[tuple, int] = {}
        for x in inside:
            cnt[sig(x)] = cnt.get(sig(x), 0) + 1
        raw.append((day, a, b, fields(b, base, [x for x in inside if cnt[sig(x)] >= 2])))
    # jour inconnu : la date de la page ; dans un même groupe de jours, on passe au lendemain quand l'heure recule
    out = []
    group, off, last_min, rolls = object(), 0, -1, 0
    for day, a, b, f in raw:
        if not _real_title(f["title"]):
            continue
        if day is not None and abs((day - today).days) > 21:
            day = None  # date invraisemblable : on se fie à l'ordre de la page
        mins = a.start[0] * 60 + a.start[1]
        key = day if day is not None else "page"
        if key != group:
            group, off, last_min = key, 0, -1
        elif last_min >= 0 and mins + 120 < last_min and not a.date:
            off += 1
            rolls += 1
        last_min = mins
        day = (day if day is not None else day0) + dt.timedelta(days=off)
        st = dt.datetime.combine(day, dt.time(0, 0), tz) + dt.timedelta(minutes=mins)
        en = None
        if a.end:
            ed = a.edate or day
            en = dt.datetime.combine(ed, dt.time(0, 0), tz) + dt.timedelta(minutes=a.end[0] * 60 + a.end[1])
            if en <= st:
                en += dt.timedelta(days=1)
        out.append({**f, "start": st.timestamp(), "end": en.timestamp() if en else None})
    res = finish(out)
    if rolls > 3 and all(d is None for d, *_ in raw):
        for it in res:
            it["suspect"] = True  # une seule page sans jours qui « fait le tour » plusieurs fois : des durées, pas des heures
    return res


def finish(items: list[dict]) -> list[dict]:
    items = sorted(items, key=lambda x: x["start"])
    res = []
    for i, it in enumerate(items):
        if res and abs(res[-1]["start"] - it["start"]) < 60:
            continue  # même créneau en double (version mobile et bureau de la page)
        nxt = next((x["start"] for x in items[i + 1:] if x["start"] - it["start"] >= 60), None)
        end = it["end"]
        if not end:
            end = nxt if nxt and nxt - it["start"] <= 8 * 3600 else it["start"] + 3600
        if nxt and end > nxt:
            end = nxt
        if end - it["start"] < 120:
            continue
        res.append({**it, "end": end})
    return res


def plausibility(items: list[dict]) -> float:
    """Heures de journée couvertes par des créneaux réalistes (5 min à 6 h)."""
    if len(items) < 3:
        return 0.0
    if any(it.get("suspect") for it in items):
        return 0.0
    score = 0.0
    titles = set()
    for it in items:
        d = it["end"] - it["start"]
        if 300 <= d <= 6 * 3600:
            score += min(d, 4 * 3600) / 3600 * (0.5 if d < 15 * 60 else 1)
        titles.add(it["title"].lower())
    if len(titles) < 2:
        return 0.0
    heading = sum(1 for it in items if it.get("tsrc") == "heading") / len(items)
    return score * min(1.0, len(titles) / 3) * (0.6 + 0.4 * heading)


def _titled(items: list[dict]) -> bool:
    return sum(1 for i in items if _real_title(i["title"])) >= len(items) * 0.8


def analyse(page: str, url: str, tz: ZoneInfo, today: dt.date | None = None) -> tuple[list[dict], dict]:
    """Toute la grille d'une page, avec le découpage retenu (pour le journal)."""
    today = today or dt.datetime.now(tz).date()
    root, metas = parse_html(page)
    anchors = find_anchors(root)
    if len(anchors) < 3:
        return [], {"anchors": len(anchors)}
    cands = candidates(root, anchors)
    # un sous-bloc (chronique…) a son propre titre ; un simple conteneur d'heures (« <header><time>… ») non
    all_blocks = [n for v in cands.values() for n in v if _has_label(n)]
    day0 = page_date(url, today) or today
    best, best_score, best_sig = [], 0.0, None
    for s, blocks in cands.items():
        others = [n for n in all_blocks if sig(n) != s]
        try:
            items = build(blocks, anchors, others, url, tz, day0, today)
        except Exception:
            continue
        sc = plausibility(items)
        if sc > best_score + 0.01 or (abs(sc - best_score) <= 0.01 and len(items) > len(best)):
            best, best_score, best_sig = items, sc, s
    # l'émission plutôt que ses chroniques : un bloc qui contient les blocs retenus et donne une grille presque
    # aussi remplie l'emporte (les chroniques remplissent la matinale, l'émission toute la journée)
    if best_sig:
        results = {}
        for s2, blocks in cands.items():
            if s2 == best_sig:
                continue
            inner = cands[best_sig]
            n_in = sum(1 for x in inner if any(b.contains(x) for b in blocks))
            if n_in < len(inner) * 0.5:
                continue
            others = [n for n in all_blocks if sig(n) != s2]
            try:
                items = build(blocks, anchors, others, url, tz, day0, today)
            except Exception:
                continue
            results[s2] = (plausibility(items), items)
        for s2, (sc, items) in sorted(results.items(), key=lambda kv: -kv[1][0]):
            if sc >= best_score * 0.5 and len(items) >= 3 and _titled(items):
                best, best_score, best_sig = items, sc, s2
                break
    info = {"anchors": len(anchors), "candidates": len(cands), "score": round(best_score, 1),
            "block": f"{best_sig[0]}.{'.'.join(best_sig[1])}" if best_sig else None}
    return best, info


# --------------------------------------------------------------------------- réseau

def _client(timeout: float = 15):
    import httpx
    return httpx.Client(headers={"User-Agent": UA, "Accept-Language": "fr-FR,fr;q=0.9"}, timeout=timeout,
                        follow_redirects=True)


def _get(c, url: str):
    r = c.get(url)
    if r.status_code != 200 or "html" not in r.headers.get("content-type", "html"):
        return None, str(r.url)
    return r.text, str(r.url)


def _site_root(station: dict) -> str | None:
    hp = (station.get("homepage") or "").strip()
    if not hp.startswith("http"):
        return None
    u = urlparse(hp)
    return f"https://{u.netloc}"


def guess_sites(name: str) -> list[str]:
    """Pas de site connu : www.<nom>.fr / .com (« RTL2 » → rtl2.fr, « Rire et Chansons » → rireetchansons.fr)."""
    import unicodedata
    n = unicodedata.normalize("NFKD", (name or "").lower()).encode("ascii", "ignore").decode()
    n = re.sub(r"\b(hq|hd|radio|fm|dab\+?|officiel|national|nationale)\b", " ", n)
    n = re.sub(r"[^a-z0-9]+", "", n.replace("&", "et"))
    if len(n) < 3:
        return []
    return [f"https://www.{n}.fr", f"https://www.{n}.com"]


def _same_site(a: str, b: str) -> bool:
    da = ".".join(urlparse(a).netloc.lower().split(".")[-2:])
    db_ = ".".join(urlparse(b).netloc.lower().split(".")[-2:])
    return da == db_


def discover(station: dict, tz: ZoneInfo, log=None) -> dict | None:
    """Cherche la page grille d'une radio à partir de son site. Retourne {url, tpl, count, score, block}."""
    roots = ([_site_root(station)] if _site_root(station) else []) + guess_sites(station.get("name"))
    if not roots:
        return None
    tried: set[str] = set()
    found = None
    with _client() as c:
        links: list[tuple[int, str]] = []
        page, final = None, roots[0]
        for home in roots:
            try:
                page, final = _get(c, home)
            except Exception as e:
                page = None
                if log:
                    log(f"{home} injoignable : {e.__class__.__name__}")
            if page:
                break
        root = final
        if page:
            rt, _ = parse_html(page)
            for n in rt.iter():
                if n.tag != "a" or not n.attrs.get("href"):
                    continue
                href = urljoin(final, n.attrs["href"])
                if not href.startswith("http") or not _same_site(href, final):
                    continue
                path = urlparse(href).path.strip("/")
                blob = path + " " + n.text()
                sc = sum(w for rx, w in LINK_WORDS if rx.search(blob))
                if sc:
                    sc += 3 if "/" not in path else 0  # « /grille » plutôt que « /programmes/une-emission »
                    links.append((sc, href.split("#")[0]))
        base = f"{urlparse(final).scheme}://{urlparse(final).netloc}" if page else root
        cands = [u for _, u in sorted(links, key=lambda x: -x[0])] + [base + p for p in COMMON_PATHS]
        for u in cands:
            if u in tried or len(tried) >= MAX_PAGES:
                continue
            tried.add(u)
            try:
                pg, fin = _get(c, u)
            except Exception:
                continue
            if not pg:
                continue
            items, info = analyse(pg, fin, tz)
            path = urlparse(fin).path.strip("/")
            # une page « grille »/« programmes » à la racine vaut plus qu'une page d'émission (/programmes/xxx)
            bonus = 2.0 if re.fullmatch(r"(la-)?grille([-_][\w-]+)?(/[\d-]+)?", path, re.I) else \
                1.3 if re.fullmatch(r"(la-)?(programmes?|programmation|planning)([-_][\w-]+)?(/[\d-]+)?", path, re.I) else 1.0
            info["score"] = round(info.get("score", 0) * bonus, 1)
            if log:
                log(f"{fin} : {len(items)} créneaux (score {info.get('score', 0)})")
            is_grid = bonus >= 2.0
            better = not found or (is_grid, info["score"]) > (found.get("grid", False), found["score"])
            if len(items) >= MIN_ITEMS and plausibility(items) >= MIN_SCORE and better:
                today = dt.datetime.now(tz).date()
                found = {"url": fin, "tpl": date_template(fin, page_date(fin, today) or today) if page_date(fin, today) else None,
                         "count": len(items), "score": info["score"], "block": info.get("block"), "grid": is_grid}
                if is_grid or info["score"] >= 60:
                    break  # la page grille du site, ou une semaine bien remplie : inutile de chercher plus loin
    return found


def fetch_days(cfg: dict, tz: ZoneInfo, days: int = 3) -> tuple[list[dict], dict]:
    today = dt.datetime.now(tz).date()
    items, info = [], {}
    with _client() as c:
        urls = [cfg["url"]]
        if cfg.get("tpl"):
            urls = []
            for i in range(-1, days):
                d = today + dt.timedelta(days=i)
                u = cfg["tpl"]
                for fmt in ("%d-%m-%Y", "%Y-%m-%d", "%Y%m%d", "%d/%m/%Y"):
                    u = u.replace("{" + fmt + "}", d.strftime(fmt))
                urls.append(u)
        for u in urls:
            try:
                pg, fin = _get(c, u)
            except Exception:
                continue
            if pg:
                got, info = analyse(pg, fin, tz, today)
                items += got
    return finish(items), info


def drop_generic(items: list[dict]) -> None:
    """Un « résumé » identique pour plusieurs émissions différentes est le texte de la page, pas un résumé."""
    seen: dict[str, set] = {}
    for it in items:
        if it.get("description"):
            seen.setdefault(it["description"], set()).add(it["title"].lower())
    for it in items:
        if it.get("description") and len(seen.get(it["description"], ())) >= 3:
            it["description"] = None


def enrich(db, items: list[dict], budget: int = MAX_DETAIL_FETCH) -> None:
    """Résumé et animateurs manquants : balises meta de la page de l'émission (gardées 7 jours)."""
    need = {}
    for it in items:
        if it.get("url") and (not it.get("description") or not it.get("hosts")):
            need.setdefault(it["url"], []).append(it)
    if not need:
        return
    c = None
    try:
        for url, its in need.items():
            key = "showpage:" + url
            got = db.get(key) if db else None
            if not got or time.time() - got.get("at", 0) > DETAIL_TTL:
                if budget <= 0:
                    continue
                budget -= 1
                if c is None:
                    c = _client(10)
                try:
                    pg, _ = _get(c, url)
                except Exception:
                    pg = None
                got = {"at": time.time(), **(show_page(pg) if pg else {})}
                if db:
                    db.set(key, got)
            for it in its:
                if got.get("description") and not it.get("description") and not GENERIC_DESC.match(got["description"]):
                    it["description"] = got["description"]
                if got.get("hosts") and not it.get("hosts"):
                    it["hosts"] = got["hosts"]
                if got.get("image") and not it.get("image"):
                    it["image"] = got["image"]
    finally:
        if c is not None:
            c.close()


GENERIC_DESC = re.compile(r"^\s*(retrouvez|écoutez|ecoutez|replay|podcast|toutes les émissions|site officiel|découvrez)", re.I)


def show_page(page: str) -> dict:
    _, metas = parse_html(page)
    desc = (metas.get("og:description") or metas.get("description") or metas.get("twitter:description") or "").strip()
    title = (metas.get("og:title") or "").strip()
    out = {}
    if desc and len(desc) > 30 and not GENERIC_DESC.match(desc):
        out["description"] = desc[:600]
    m = HOSTS_IN_TITLE.search(title)
    if m and len(m.group(1)) < 60:
        out["hosts"] = m.group(1).split("|")[0].split(" - ")[0].strip()
    img = metas.get("og:image")
    if img and img.startswith("http"):
        out["image"] = img
    return out


def fetch(db, station: dict, tz: ZoneInfo, log=None) -> list[dict]:
    """Grille du site de la radio. Retrouve la page toute seule si besoin, et note ce qui a marché."""
    key = f"autogrid:{station['id']}"
    cfg = db.get(key) or {}
    notes = []
    lg = log or notes.append
    items: list[dict] = []
    if cfg.get("url") and not cfg.get("grid") and time.time() - (cfg.get("found_at") or 0) > 86400:
        # page retenue qui n'est pas une « grille » : on regarde une fois par jour si le site en a une
        found = discover(station, tz, log=lg)
        if found and found.get("grid"):
            cfg = {**found, "at": time.time(), "found_at": time.time(), "fails": 0}
        else:
            cfg = {**cfg, "found_at": time.time()}
    if cfg.get("url"):
        try:
            items, info = fetch_days(cfg, tz)
        except Exception as e:
            items, info = [], {"error": str(e)}
        prev = cfg.get("count") or 0
        if items and len(items) >= max(MIN_ITEMS, prev * 0.4) and plausibility(items) >= MIN_SCORE:
            enrich(db, items)
            drop_generic(items)
            db.set(key, {**cfg, "count": len(items), "ok_at": time.time(), "at": time.time(), "fails": 0,
                         "block": info.get("block") or cfg.get("block")})
            return items
        lg(f"grille du site en baisse ({len(items)} au lieu de {prev}) : nouvelle recherche")
    if cfg.get("none_at") and time.time() - cfg["none_at"] < 3 * 86400 and not cfg.get("url"):
        return []  # rien trouvé il y a peu : on ne refait pas toute la recherche à chaque passage
    found = discover(station, tz, log=lg)
    if not found:
        db.set(key, {**{k: v for k, v in cfg.items() if k not in ("url", "tpl")}, "none_at": time.time(),
                     "at": time.time(), "fails": (cfg.get("fails") or 0) + 1, "last_good": cfg.get("url") or cfg.get("last_good"),
                     "notes": notes[-6:]})
        return []
    cfg = {**found, "at": time.time(), "found_at": time.time(), "fails": 0, "notes": notes[-6:]}
    try:
        items, info = fetch_days(cfg, tz)
    except Exception:
        items = []
    if items and len(items) >= MIN_ITEMS and plausibility(items) >= MIN_SCORE:
        enrich(db, items)
        drop_generic(items)
        cfg.update(count=len(items), ok_at=time.time())
    else:
        items = []
    db.set(key, cfg)
    return items


def forget(db, station_id: str) -> None:
    db.set(f"autogrid:{station_id}", {})


# --------------------------------------------------------------------------- essai en ligne de commande

if __name__ == "__main__":  # python -m onderra.autogrid FICHIER.html URL
    import sys
    tz = ZoneInfo("Europe/Paris")
    path, url = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "https://example.org/grille"
    page = open(path, encoding="utf-8", errors="replace").read()
    if "--debug" in sys.argv:
        root, _ = parse_html(page)
        anchors = find_anchors(root)
        cands = candidates(root, anchors)
        allb = [n for v in cands.values() for n in v if _has_label(n)]
        today = dt.datetime.now(tz).date()
        for sg, bl in sorted(cands.items(), key=lambda kv: -len(kv[1])):
            its = build(bl, anchors, [n for n in allb if sig(n) != sg], url, tz, page_date(url, today) or today, today)
            print(f"{plausibility(its):6.1f} {len(bl):4d} blocs {len(its):4d} créneaux  {sg[0]}.{'.'.join(sg[1])}  {[i['title'][:25] for i in its[:3]]}")
    items, info = analyse(page, url, tz)
    print(info)
    for it in items[:400]:
        s = dt.datetime.fromtimestamp(it["start"], tz).strftime("%a %d %H:%M")
        e = dt.datetime.fromtimestamp(it["end"], tz).strftime("%H:%M")
        print(f"{s}-{e}  {it['title'][:50]!s:50}  | {(it.get('hosts') or '')[:30]:30} | {(it.get('description') or '')[:40]}")
