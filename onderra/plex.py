"""Onderra dans Plex.

Plex n'accepte pas les extensions et sa « TV en direct » ne lit pas les chaînes sans image. Onderra fournit donc :
  - /plex/playlist.m3u : chaque radio favorite (et chaque « Ma radio ») devient une chaîne numérotée à partir de 201 ;
  - /plex/live/<id>.ts : le son du tampon, avec une image fabriquée ici (logo, émission, animateurs, titre) ;
  - /plex/guide.xml : les grilles au format XMLTV ;
  - data/plex : enregistrements et épisodes téléchargés, rangés et étiquetés pour une bibliothèque Musique de Plex.
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

import httpx

from . import myradio

log = logging.getLogger("onderra.plex")

FIRST_NUMBER = 201
W, H, FPS = 1280, 720, 25
MAX_STREAMS = 6
RATE = 48000
FRAME = 1024 / RATE            # durée d'une trame AAC
SILENCE_SECONDS = 1.0
MAX_IMAGE = 8 * 1024 * 1024
NUMBERS = "plex_numbers"
MANIFEST = "plex_library"


# ---------------------------------------------------------------- chaînes
def logos(st: dict) -> list[str]:
    """Logos connus de la radio, du préféré au secours (une adresse peut avoir disparu)."""
    return list(dict.fromkeys(a for a in (st.get("logo_custom"), st.get("logo_file"), st.get("logo"), st.get("favicon")) if a))


def channels(db) -> list[dict]:
    """Radios favorites visibles puis « Ma radio », avec un numéro qui ne change plus une fois donné."""
    out = [{"id": st["id"], "name": st["name"], "group": "Radios", "station": st,
            "arts": logos(st)}
           for st in db.q("SELECT * FROM stations WHERE favorite=1 AND COALESCE(hidden,0)=0 ORDER BY position, name COLLATE NOCASE")]
    out += [{"id": "my-" + r["id"], "name": r["name"], "group": "Mes radios", "radio": r, "arts": []} for r in myradio.load(db)]
    known = db.get(NUMBERS, {}) or {}
    numbers = dict(known)
    used = set(numbers.values())
    n = FIRST_NUMBER
    for c in out:
        if c["id"] not in numbers:
            while n in used:
                n += 1
            numbers[c["id"]] = n
            used.add(n)
        c["number"] = numbers[c["id"]]
    if numbers != known:
        db.set(NUMBERS, numbers)
    return out


def tvg_id(cid: str) -> str:
    return "onderra." + re.sub(r"[^A-Za-z0-9-]", "-", cid)


def absolute(base: str, art: str | None) -> str:
    return f"{base}/{art}" if art and art.startswith("api/") else (art or f"{base}/icons/icon-512.png")


def logo_url(base: str, cid: str) -> str:
    """Logo carré en PNG fait par Onderra : Plex ne lit pas le SVG et l'adresse d'origine peut disparaître."""
    from urllib.parse import quote
    return f"{base}/plex/logo/{quote(cid, safe='')}.png"


def playlist(db, base: str) -> str:
    from urllib.parse import quote
    lines = [f'#EXTM3U url-tvg="{base}/plex/guide.xml"']
    for c in channels(db):
        name = re.sub(r'[\r\n",]+', " ", c["name"]).strip()
        lines.append(f'#EXTINF:-1 tvg-id="{tvg_id(c["id"])}" tvg-chno="{c["number"]}" tvg-name="{name}" '
                     f'tvg-logo="{logo_url(base, c["id"])}" group-title="{c["group"]}",{name}')
        lines.append(f"{base}/plex/live/{quote(c['id'], safe='')}.ts")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- programme (XMLTV)
def _slots(rows: list[dict], start: float, end: float, filler: str) -> list[dict]:
    """Émissions sans chevauchement ; les trous sont remplis par tranches de 2 h au plus, calées sur les heures paires."""
    out: list[dict] = []

    def fill(a: float, b: float):
        while b - a >= 60:
            e = min(b, (a // 7200 + 1) * 7200)
            out.append({"start": a, "end": e, "title": filler})
            a = e

    at = start
    for r in rows:
        a, b = max(r["start"], at), min(r["end"], end)
        if b - a < 60:
            continue
        fill(at, a)
        out.append({**r, "start": a, "end": b})
        at = b
    fill(at, end)
    return out


def guide(db, base: str, now: float | None = None, days: int = 8) -> str:
    now = now or time.time()
    start, end = (now // 3600 - 6) * 3600, (now // 3600 + 24 * days) * 3600

    def when(t: float) -> str:
        return time.strftime("%Y%m%d%H%M%S +0000", time.gmtime(t))

    head, body = [], []
    for c in channels(db):
        cid = quoteattr(tvg_id(c["id"]))
        logo = logo_url(base, c["id"])
        head.append(f'<channel id={cid}><display-name>{escape(c["name"])}</display-name>'
                    f'<display-name>{c["number"]}</display-name><icon src={quoteattr(logo)}/></channel>')
        rows = db.q("SELECT start,end,title,subtitle,description,hosts,image FROM guide WHERE station_id=? AND end>? AND start<? "
                    "ORDER BY start", (c["id"], start, end)) if "station" in c else []
        for p in _slots(rows, start, end, c["name"] + (" en direct" if "station" in c else "")):
            x = [f'<programme start="{when(p["start"])}" stop="{when(p["end"])}" channel={cid}>'
                 f'<title lang="fr">{escape(p["title"])}</title>']
            if p.get("subtitle"):
                x.append(f'<sub-title lang="fr">{escape(p["subtitle"])}</sub-title>')
            text = " – ".join(t for t in (p.get("hosts") and f"Avec {p['hosts']}", p.get("description")) if t)
            if text:
                x.append(f'<desc lang="fr">{escape(text)}</desc>')
            x.append('<category lang="fr">Radio</category>')
            x.append(f'<icon src={quoteattr(absolute(base, p["image"]) if p.get("image") else logo)}/></programme>')
            body.append("".join(x))
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<tv generator-info-name="Onderra">\n' + "\n".join(head + body) + "\n</tv>\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", xml)   # interdits en XML


# ---------------------------------------------------------------- image de la chaîne
FONT_DIRS = ("/usr/share/fonts/opentype/inter", "/usr/share/fonts/truetype/inter", "/usr/share/fonts/truetype/dejavu")
FONT_FILES = {"bold": ("Inter-Bold.otf", "Inter-Bold.ttf", "DejaVuSans-Bold.ttf"),
              "regular": ("Inter-Regular.otf", "Inter-Regular.ttf", "DejaVuSans.ttf")}
_fonts: dict = {}
_pictures: dict[str, tuple[float, object]] = {}


def font(kind: str, size: int):
    from PIL import ImageFont
    if (kind, size) not in _fonts:
        path = next((f"{d}/{n}" for n in FONT_FILES[kind] for d in FONT_DIRS if os.path.exists(f"{d}/{n}")), None)
        _fonts[kind, size] = ImageFont.truetype(path, size) if path else ImageFont.load_default(size)
    return _fonts[kind, size]


def svg_png(raw: bytes) -> bytes:
    """SVG → PNG par ffmpeg (librsvg), qui a besoin d'un vrai fichier."""
    with tempfile.TemporaryDirectory(prefix="onderra-svg-") as d:
        src = Path(d) / "a.svg"
        src.write_bytes(raw)
        return subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "svg_pipe", "-c:v", "librsvg", "-width", "800", "-height", "800",
                               "-i", str(src), "-frames:v", "1", "-c:v", "png", "-f", "image2pipe", "-"],
                              capture_output=True, check=True, timeout=15).stdout


def first_picture(data_dir: Path, arts: list[str]):
    return next((p for p in (picture(data_dir, a) for a in arts) if p is not None), None)


def logo_tile(name: str, logo, size: int):
    """Vignette carrée : logo sur fond blanc, sinon initiales."""
    from PIL import Image, ImageDraw
    if logo is None:
        tile = Image.new("RGB", (size, size), (196, 72, 48))
        letters = "".join(w[0] for w in re.findall(r"\w+", name)[:2]).upper() or "O"
        ImageDraw.Draw(tile).text((size / 2, size / 2), letters, font=font("bold", round(size * 0.4)), fill="white", anchor="mm")
        return tile
    tile = Image.new("RGB", (size, size), (255, 255, 255))
    room = size * 0.84
    k = min(room / logo.width, room / logo.height)
    m = logo.resize((max(1, round(logo.width * k)), max(1, round(logo.height * k))))
    tile.paste(m, ((size - m.width) // 2, (size - m.height) // 2), m)
    return tile


def logo_png(channel: dict, data_dir: Path) -> bytes:
    buf = io.BytesIO()
    logo_tile(channel["name"], first_picture(data_dir, channel["arts"]), 512).save(buf, "PNG")
    return buf.getvalue()


def picture(data_dir: Path, art: str | None):
    """Image d'une radio ou d'une émission (fichier local ou adresse), gardée en mémoire ; None si illisible."""
    from PIL import Image
    if not art:
        return None
    hit = _pictures.get(art)
    if hit and (hit[1] is not None or time.time() - hit[0] < 600):
        return hit[1]
    img = None
    try:
        if art.startswith("api/images/"):
            raw = (data_dir / "images" / Path(art).name).read_bytes()
        elif art.startswith(("http://", "https://")):
            raw = b""
            with httpx.stream("GET", art, timeout=8, follow_redirects=True, headers={"User-Agent": "Onderra/1.0"}) as r:
                r.raise_for_status()
                for chunk in r.iter_bytes(65536):
                    raw += chunk
                    if len(raw) > MAX_IMAGE:
                        raise ValueError("image trop lourde")
        else:
            raise ValueError("adresse d'image non prise en charge")
        if b"<svg" in raw[:4096].lower():
            raw = svg_png(raw)
        img = Image.open(io.BytesIO(raw))
        if img.width * img.height > 40_000_000:
            raise ValueError("image trop grande")
        img = img.convert("RGBA")
        img.thumbnail((900, 900))
    except Exception as e:
        log.info("image %s illisible : %s", art[:120], e)
        img = None
    while len(_pictures) >= 40:
        _pictures.pop(next(iter(_pictures)), None)
    _pictures[art] = (time.time(), img)
    return img


def _wrap(draw, text: str, fnt, width: int, lines: int) -> list[str]:
    out: list[str] = []
    line = ""
    for word in (text or "").split():
        test = f"{line} {word}".strip()
        if not line or draw.textlength(test, font=fnt) <= width:
            line = test
        else:
            out.append(line)
            line = word
    if line:
        out.append(line)
    cut = len(out) > lines
    out = out[:lines]
    for i, ln in enumerate(out):
        short = cut and i == lines - 1
        while ln and draw.textlength(ln + ("…" if short else ""), font=fnt) > width:
            ln, short = ln[:-1], True
        out[i] = ln.rstrip() + "…" if short else ln
    return out


def render(info: dict, data_dir: Path) -> bytes:
    """Image 1280 × 720 : logo de la radio, émission, animateurs, avancement, titre diffusé, suite."""
    from PIL import Image, ImageDraw, ImageFilter
    logo = first_picture(data_dir, info.get("arts") or [])
    cover = picture(data_dir, info.get("image"))
    img = Image.new("RGB", (W, H), (18, 20, 28))
    back = cover or logo
    if back is not None:
        small = Image.new("RGB", (160, 90), (18, 20, 28))
        k = max(160 / back.width, 90 / back.height)
        b = back.resize((max(1, round(back.width * k)), max(1, round(back.height * k))))
        small.paste(b, ((160 - b.width) // 2, (90 - b.height) // 2), b)
        small = small.filter(ImageFilter.GaussianBlur(9))
        img = Image.blend(small.resize((W, H), Image.BICUBIC), Image.new("RGB", (W, H), (12, 14, 20)), 0.74)
    d = ImageDraw.Draw(img)

    # vignette : visuel de l'émission, sinon logo sur fond blanc
    x0, y0, size = 80, 150, 380
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), 28, fill=255)
    if cover is None:
        tile = logo_tile(info["name"], logo, size)
    else:
        tile = Image.new("RGB", (size, size), (255, 255, 255))
        k = max(size / cover.width, size / cover.height)
        m = cover.resize((max(1, round(cover.width * k)), max(1, round(cover.height * k))))
        tile.paste(m, ((size - m.width) // 2, (size - m.height) // 2), m)
    img.paste(tile, (x0, y0), mask)

    x, w, y = 520, W - 520 - 80, 150
    if cover is not None and logo is not None:       # petit logo à côté du nom
        m = logo.copy()
        m.thumbnail((52, 52))
        d.rounded_rectangle((x, y, x + 63, y + 63), 12, fill="white")
        img.paste(m, (x + (64 - m.width) // 2, y + (64 - m.height) // 2), m)
        d.text((x + 82, y + 32), _wrap(d, info["name"], font("bold", 34), w - 82, 1)[0], font=font("bold", 34), fill=(235, 238, 245), anchor="lm")
    else:
        d.text((x, y + 32), _wrap(d, info["name"], font("bold", 34), w, 1)[0], font=font("bold", 34), fill=(235, 238, 245), anchor="lm")
    y += 92
    for ln in _wrap(d, info.get("title") or "En direct", font("bold", 54), w, 2):
        d.text((x, y), ln, font=font("bold", 54), fill="white")
        y += 66
    for ln in _wrap(d, info.get("hosts") or info.get("subtitle") or "", font("regular", 30), w, 2):
        d.text((x, y + 8), ln, font=font("regular", 30), fill=(200, 206, 220))
        y += 40
    if info.get("progress") is not None:
        y = max(y + 34, 430)
        d.rounded_rectangle((x, y, x + w, y + 8), 4, fill=(74, 80, 96))
        d.rounded_rectangle((x, y, x + max(8, round(w * info["progress"])), y + 8), 4, fill=(255, 138, 76))
        d.text((x, y + 22), info["from"], font=font("regular", 24), fill=(180, 187, 204))
        d.text((x + w, y + 22), info["to"], font=font("regular", 24), fill=(180, 187, 204), anchor="ra")
    if info.get("track"):
        d.text((x, 512), _wrap(d, info["track"], font("regular", 28), w, 1)[0], font=font("regular", 28), fill=(255, 196, 160))
    if info.get("next"):
        d.text((80, 634), _wrap(d, "Ensuite : " + info["next"], font("regular", 26), W - 340, 1)[0], font=font("regular", 26), fill=(180, 187, 204))
    d.text((W - 80, 634), "Onderra", font=font("bold", 26), fill=(150, 158, 178), anchor="ra")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def station_info(st: dict, now: float, tz, waiting: str = "") -> dict:
    """Textes de l'image, depuis la fiche enrichie de la radio (celle de l'accueil)."""
    def hm(t):
        return dt.datetime.fromtimestamp(t, tz).strftime("%H:%M")
    on, nxt, np = st.get("on_air") or {}, st.get("next_show") or {}, st.get("now_playing") or {}
    info = {"name": st["name"], "arts": logos(st), "title": on.get("title"), "hosts": on.get("hosts"),
            "subtitle": on.get("subtitle"), "image": np.get("image") or on.get("image"), "track": np.get("title"),
            "next": f"{hm(nxt['start'])}  {nxt['title']}" if nxt else None}
    if on and on["end"] > on["start"]:
        # par pas de 1 % : l'image n'est refaite que si elle change
        info.update(progress=round(min(1.0, max(0.0, (now - on["start"]) / (on["end"] - on["start"]))), 2),
                    **{"from": hm(on["start"]), "to": hm(on["end"])})
    if waiting:
        info["track"] = waiting
    return info


# ---------------------------------------------------------------- son : segments MPEG-TS → trames AAC (ADTS)
def ts_audio(data: bytes) -> bytes:
    """Trames AAC d'un segment du tampon, sans les horodatages : le raccord entre segments est alors sans saut,
    même après un redémarrage du récepteur."""
    pid = None
    out = bytearray()
    for i in range(0, len(data) - 187, 188):
        p = data[i:i + 188]
        if p[0] != 0x47:
            continue
        this = (p[1] & 0x1F) << 8 | p[2]
        control = p[3] >> 4 & 3
        if not control & 1 or (pid is not None and this != pid):
            continue
        body = p[4 + (p[4] + 1 if control & 2 else 0):]
        if p[1] & 0x40 and body[:3] == b"\0\0\1" and 0xC0 <= body[3] <= 0xDF:
            pid = this
            body = body[9 + body[8]:]
        elif pid is None:
            continue
        out += body
    return bytes(out)


def adts_seconds(data: bytes) -> float:
    n = i = 0
    while i + 7 <= len(data) and data[i] == 0xFF and data[i + 1] & 0xF0 == 0xF0:
        size = (data[i + 3] & 3) << 11 | data[i + 4] << 3 | data[i + 5] >> 5
        if size < 7:
            break
        n += 1
        i += size
    return n * FRAME


_silence = b""


def silence() -> bytes:
    global _silence
    if not _silence:
        _silence = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=stereo",
                                   "-t", str(SILENCE_SECONDS), "-c:a", "aac", "-b:a", "96k", "-f", "adts", "-"],
                                  capture_output=True, check=True).stdout
    return _silence


def mux_command(image: Path) -> list[str]:
    return ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
            # l'image est relue chaque seconde : elle change dès que le fichier est remplacé
            "-f", "image2", "-loop", "1", "-framerate", "1", "-i", str(image),
            "-probesize", "4096", "-f", "aac", "-i", "pipe:0",
            "-map", "0:v", "-map", "1:a", "-vf", f"fps={FPS},format=yuv420p",
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "stillimage", "-profile:v", "main", "-crf", "24",
            "-maxrate", "2500k", "-bufsize", "2500k", "-g", str(FPS * 2), "-keyint_min", str(FPS * 2), "-sc_threshold", "0", "-threads", "2",
            "-c:a", "copy", "-shortest", "-max_interleave_delta", "0",
            "-metadata", "service_provider=Onderra", "-flush_packets", "1", "-muxdelay", "0", "-f", "mpegts", "-"]


class Channel:
    """Une chaîne en cours de lecture : un ffmpeg (image + son), un fil pour le son, un fil pour l'image."""
    START_SEGMENTS = 2     # d'avance avant de lancer une radio qui n'était pas encore reçue
    LEAD = 14.0            # secondes de son envoyées d'avance au plus
    LATE = 1.5             # en dessous : silence, pour que Plex ne coupe pas la chaîne

    def __init__(self, core, info, station_id: str | None = None, radio: dict | None = None):
        self.core, self.info, self.sid, self.radio = core, info, station_id, radio
        self.stop = threading.Event()
        self.waiting = "Connexion à la radio…"
        self.dir = Path(tempfile.mkdtemp(prefix="onderra-plex-"))
        self.image = self.dir / "image.jpg"
        self.shown = None
        self.proc = None
        try:
            self.draw()
            self.proc = subprocess.Popen(mux_command(self.image), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except BaseException:
            shutil.rmtree(self.dir, ignore_errors=True)
            raise
        for fn in (self._audio_station if station_id else self._audio_radio, self._images):
            threading.Thread(target=self._guard, args=(fn,), name="plex", daemon=True).start()

    def _guard(self, fn) -> None:
        try:
            fn()
        except (BrokenPipeError, ValueError, OSError):
            pass            # lecture arrêtée
        except Exception:   # pragma: no cover
            log.exception("chaîne Plex")
        finally:
            if fn != self._images:
                try:
                    self.proc.stdin.close()
                except OSError:
                    pass

    # --- image
    def draw(self) -> None:
        info = self.info(self.waiting)
        if info == self.shown:
            return
        tmp = self.dir / "image.tmp"
        tmp.write_bytes(render(info, self.core.data))
        os.replace(tmp, self.image)
        self.shown = info

    def _images(self) -> None:
        while not self.stop.wait(3):
            try:
                self.draw()
            except Exception:   # l'ancienne image reste affichée
                log.exception("image de la chaîne Plex")

    # --- son d'une radio : segments du tampon, silence quand il en manque
    def _audio_station(self) -> None:
        tuners, db = self.core.tuners, self.core.db
        last = None
        playing = False
        began, sent, touched = time.monotonic(), 0.0, 0.0
        while not self.stop.is_set():
            if time.monotonic() - touched > 5:
                tuners.touch(self.sid)
                touched = time.monotonic()
            ahead = sent - (time.monotonic() - began)
            if ahead > self.LEAD:
                self.stop.wait(0.5)
                continue
            segs = (tuners.segments(self.sid, start=time.time() - 20) if last is None else
                    db.q("SELECT seq,file FROM segments WHERE station_id=? AND seq>? ORDER BY seq", (self.sid, last)))
            if len(segs) > 5:           # trop de retard après une coupure : on revient près du direct
                segs = segs[-3:]
            if segs and (playing or len(segs) >= self.START_SEGMENTS):
                playing, self.waiting = True, ""
                last = segs[0]["seq"]
                try:
                    chunk = ts_audio((tuners.root / segs[0]["file"]).read_bytes())
                except FileNotFoundError:
                    continue
                if chunk:
                    self._send(chunk)
                    sent += adts_seconds(chunk)
            elif ahead < self.LATE:
                if playing and ahead < -5:
                    playing = False     # radio perdue : on attend de nouveau un peu d'avance
                if not playing:
                    error = tuners.status(self.sid)["error"]
                    self.waiting = error[:1].upper() + error[1:120] if error else "Connexion à la radio…"
                self._send(silence())
                sent += SILENCE_SECONDS
            else:
                self.stop.wait(0.25)

    # --- « Ma radio » : la liste en boucle
    def _audio_radio(self) -> None:
        def item(e):
            self.waiting = e["title"]
        while not self.stop.is_set():
            got = False
            for chunk in myradio.stream(self.core, self.radio, codec="adts", on_item=item, stop=self.stop):
                got = True
                self._send(chunk)
            if not got:
                self.waiting = "Rien à écouter pour le moment"
                self._send(silence())
                self.stop.wait(SILENCE_SECONDS)

    def _send(self, data: bytes) -> None:
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    # --- sortie
    def read(self) -> bytes:
        return self.proc.stdout.read1(65536)

    def close(self) -> None:
        self.stop.set()
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        shutil.rmtree(self.dir, ignore_errors=True)


# ---------------------------------------------------------------- bibliothèque (enregistrements et podcasts)
def _clean(name: str | None, default: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", name or "")
    return re.sub(r"\s+", " ", s).strip(" .")[:90].strip(" .") or default


def library_items(core) -> dict[str, dict]:
    """Fichiers voulus dans data/plex : chemin relatif → source et étiquettes."""
    db, out = core.db, {}
    tz = core.recorder.tz()

    def add(src: Path, artist: str, album: str, title: str, at: float, arts: list[str], key: str):
        if not src.is_file():
            return
        day = dt.datetime.fromtimestamp(at or 0, tz)
        rel = f"{_clean(artist, 'Onderra')}/{_clean(album, 'Émissions')}/{day:%Y-%m-%d %Hh%M} - {_clean(title, 'Sans titre')}"
        if rel + src.suffix in out:
            rel += f" ({key})"
        stat = src.stat()
        out[rel + src.suffix] = {"src": str(src), "sig": [stat.st_size, int(stat.st_mtime), artist, album, title], "arts": arts,
                                 "tags": {"title": f"{day:%d/%m/%Y} – {title}", "artist": artist, "album_artist": artist, "album": album,
                                          "date": f"{day:%Y-%m-%d}", "genre": "Radio", "disc": str(day.year), "track": str(day.timetuple().tm_yday)}}

    for r in db.q("SELECT r.*, s.name station_name, s.logo_custom, s.logo_file, s.logo, s.favicon, sh.title show_title FROM recordings r "
                  "LEFT JOIN stations s ON s.id=r.station_id LEFT JOIN shows sh ON sh.id=r.show_id "
                  "WHERE r.status='done' AND r.file IS NOT NULL ORDER BY r.start"):
        add(core.data / "recordings" / r["file"], r["station_name"] or "Onderra", r["show_title"] or r["title"], r["title"], r["start"],
            logos(r), f"rec{r['id']}")
    for e in db.q("SELECT e.*, p.title podcast, p.image podcast_image FROM episodes e JOIN podcasts p ON p.id=e.podcast_id "
                  "WHERE e.dl='done' AND e.local_file IS NOT NULL ORDER BY e.published"):
        name = e["podcast"] or "Podcast"
        add(core.poddl.root / e["local_file"], name, name, e["title"] or "Épisode", e["published"], [e["podcast_image"]] if e["podcast_image"] else [], e["guid"][-8:])
    return out


def sync_library(core) -> dict:
    """Met data/plex à jour : ajoute, remplace (coupe-pub refaite) et retire. Ne touche qu'aux fichiers qu'Onderra y a mis."""
    root = core.data / "plex"
    wanted = library_items(core) if core.settings().get("plex_library") else {}
    have = core.db.get(MANIFEST, {}) or {}
    added = removed = 0
    for rel in [r for r in have if r not in wanted]:
        (root / rel).unlink(missing_ok=True)
        have.pop(rel)
        removed += 1
        album = (root / rel).parent
        if album.is_dir() and {f.name for f in album.iterdir()} <= {"cover.jpg"}:
            shutil.rmtree(album, ignore_errors=True)
            if album.parent != root and not any(album.parent.iterdir()):
                album.parent.rmdir()
    for rel, it in wanted.items():
        dest = root / rel
        if have.get(rel) == it["sig"] and dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(".tmp-" + str(abs(hash(rel))) + dest.suffix)
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", it["src"], "-map", "0:a:0", "-c", "copy", "-map_metadata", "-1"]
        for k, v in it["tags"].items():
            cmd += ["-metadata", f"{k}={v}"]
        cmd += (["-movflags", "+faststart"] if dest.suffix == ".m4a" else ["-id3v2_version", "3"] if dest.suffix == ".mp3" else []) + [str(tmp)]
        if subprocess.run(cmd, capture_output=True).returncode != 0:
            tmp.unlink(missing_ok=True)
            log.warning("bibliothèque Plex : « %s » non copié", rel)
            continue
        os.replace(tmp, dest)
        have[rel] = it["sig"]
        added += 1
        cover = dest.parent / "cover.jpg"
        if not cover.exists() and (img := first_picture(core.data, it["arts"])) is not None:
            logo_tile("", img, 800).save(cover, "JPEG", quality=90)
    core.db.set(MANIFEST, have)
    return {"files": len(have), "added": added, "removed": removed}
