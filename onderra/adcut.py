"""Coupe-pub : repère les pages de pub d'un enregistrement et les retire, sans rien perdre.

Deux indices, combinés :
  1. les marqueurs des régies publicitaires glissés dans les métadonnées ICY des flux internet
     (AdsWizz : adw_ad / durationMilliseconds ; titres « Publicité », « Pub »…) ;
  2. l'empreinte sonore des jingles qui ouvrent et ferment les pages de pub, apprise une fois
     sur une page de pub que l'on marque à la main, puis retrouvée dans les enregistrements suivants.

L'original est gardé quelques jours ; chaque coupure peut être remise.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("onderra.adcut")

SR = 8000            # le jingle se reconnaît très bien en 8 kHz mono
HOP = 800            # une trame = 0,1 s
WIN = 1024
BANDS = 32
FPS = SR / HOP
TEMPLATE_S = 6.0     # durée d'une empreinte
THRESHOLD = 0.62     # ressemblance minimale (corrélation normalisée) pour reconnaître un jingle
MAX_BREAK_S = 8 * 60  # une page de pub dépasse rarement 8 min
MIN_BREAK_S = 15

AD_TITLE_RE = re.compile(r"\b(pub|pubs|publicit[ée]s?|advert\w*|ad ?break|spot (?:pub|radio)|commercial)\b", re.I)


# ---------------------------------------------------------------- audio → empreinte
def decode(path: Path, start: float | None = None, dur: float | None = None) -> np.ndarray:
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"]
    if start is not None:
        cmd += ["-ss", f"{max(0.0, start):.2f}"]
    cmd += ["-i", str(path)]
    if dur is not None:
        cmd += ["-t", f"{dur:.2f}"]
    cmd += ["-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"]
    p = subprocess.run(cmd, capture_output=True)
    return np.frombuffer(p.stdout, dtype=np.int16).astype(np.float32) / 32768.0


_EDGES = None


def _edges() -> np.ndarray:
    global _EDGES
    if _EDGES is None:
        hz = np.geomspace(150, 3800, BANDS + 1)
        _EDGES = np.clip(np.round(hz / (SR / WIN)).astype(int), 1, WIN // 2)
    return _EDGES


def features(x: np.ndarray) -> np.ndarray:
    """Spectre en 32 bandes, en log, toutes les 0,1 s ; indépendant du volume."""
    if len(x) < WIN:
        return np.zeros((0, BANDS), np.float32)
    n = 1 + (len(x) - WIN) // HOP
    idx = np.arange(WIN)[None, :] + HOP * np.arange(n)[:, None]
    out = np.empty((n, BANDS), np.float32)
    win = np.hanning(WIN).astype(np.float32)
    e = _edges()
    for a in range(0, n, 4096):  # par paquets : mémoire maîtrisée sur les longs enregistrements
        fr = x[idx[a:a + 4096]] * win
        spec = np.abs(np.fft.rfft(fr, axis=1)) ** 2
        cs = np.cumsum(spec, axis=1)
        band = cs[:, e[1:]] - cs[:, e[:-1]]
        out[a:a + 4096] = np.log10(band + 1e-7)
    out -= out.mean(axis=1, keepdims=True)
    return out


def match(F: np.ndarray, T: np.ndarray) -> np.ndarray:
    """Corrélation normalisée de l'empreinte T à chaque position de F (valeurs de -1 à 1)."""
    L = len(T)
    N = len(F)
    if N < L or L == 0:
        return np.zeros(0, np.float32)
    Tz = T - T.mean()
    tn = float(np.sqrt((Tz ** 2).sum()))
    if tn < 1e-6:
        return np.zeros(N - L + 1, np.float32)
    n = 1 << int(np.ceil(np.log2(N + L)))
    num = np.fft.irfft((np.fft.rfft(F, n, axis=0) * np.conj(np.fft.rfft(Tz, n, axis=0))).sum(axis=1), n)[:N - L + 1]
    s1 = np.concatenate([[0], np.cumsum(F.sum(axis=1, dtype=np.float64))])
    s2 = np.concatenate([[0], np.cumsum((F.astype(np.float64) ** 2).sum(axis=1))])
    k = L * F.shape[1]
    w1 = s1[L:] - s1[:-L]
    w2 = s2[L:] - s2[:-L]
    den = np.sqrt(np.maximum(w2 - w1 * w1 / k, 1e-9)) * tn
    return (num / den).astype(np.float32)


def peaks(c: np.ndarray, thr: float = THRESHOLD, gap_s: float = 15.0) -> list[tuple[float, float]]:
    """Positions (s) et scores des ressemblances au-dessus du seuil, une par fenêtre de 15 s."""
    out: list[tuple[float, float]] = []
    gap = int(gap_s * FPS)
    for i in np.argsort(-c):
        v = float(c[i])
        if v < thr:
            break
        if all(abs(i - j * FPS) > gap for j, _ in out):
            out.append((i / FPS, v))
    return sorted(out)


# ---------------------------------------------------------------- apprentissage
def learn(path: Path, start: float, end: float, folder: Path, station_id: str) -> list[dict]:
    """Deux empreintes : le jingle qui ouvre la page de pub (autour de start) et celui qui la ferme."""
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for kind, a, off in (("start", start - 4.0, 4.0), ("end", end - 2.0, 2.0)):
        a = max(0.0, a)
        x = decode(path, a, TEMPLATE_S)
        F = features(x)
        if len(F) < 0.8 * TEMPLATE_S * FPS or float(np.abs(x).mean()) < 0.003:
            continue  # trop court ou silence : rien de reconnaissable
        name = f"jingle-{re.sub(r'[^A-Za-z0-9_-]', '_', station_id)[:40]}-{kind}-{int(time.time() * 1000)}.npy"
        np.save(folder / name, F)
        out.append({"kind": kind, "file": name, "offset": off if a > 0 else (start if kind == "start" else end) - a})
    return out


# ---------------------------------------------------------------- détection
def jingle_breaks(path: Path, templates: list[dict], folder: Path) -> list[dict]:
    if not templates:
        return []
    F = features(decode(path))
    hits: dict[str, list[tuple[float, float]]] = {"start": [], "end": []}
    for t in templates:
        try:
            T = np.load(folder / t["file"])
        except OSError:
            continue
        for pos, score in peaks(match(F, T)):
            hits[t["kind"]].append((pos + t["offset"], score))
    starts = sorted(hits["start"])
    ends = sorted(hits["end"])
    out, used_until = [], -1.0
    for s, sc in starts:
        if s <= used_until:
            continue
        e = next(((e, ec) for e, ec in ends if s + MIN_BREAK_S <= e <= s + MAX_BREAK_S), None)
        if e:
            out.append({"start": round(s, 1), "end": round(e[0], 1), "source": "jingle", "score": round(min(sc, e[1]), 2), "on": True})
            used_until = e[0] + 5
    return out


def icy_breaks(events: list[dict], rec_start: float, rec_end: float) -> list[dict]:
    """Pages de pub d'après les marqueurs des régies (positions en secondes depuis le début de l'enregistrement)."""
    blocks: list[dict] = []
    for ev in sorted(events, key=lambda e: e["at"]):
        if blocks and ev["at"] - blocks[-1]["at"] < 1.5:
            blocks[-1]["kv"][ev["k"]] = ev["v"]
        else:
            blocks.append({"at": ev["at"], "kv": {ev["k"]: ev["v"]}})
    spans: list[list[float]] = []
    for i, b in enumerate(blocks):
        kv = b["kv"]
        is_ad = (kv.get("adw_ad", "").lower() == "true" or "durationMilliseconds" in kv
                 or bool(AD_TITLE_RE.search(kv.get("StreamTitle", ""))))
        if not is_ad:
            continue
        try:
            d = float(kv.get("durationMilliseconds", "0")) / 1000
        except ValueError:
            d = 0
        nxt = blocks[i + 1]["at"] if i + 1 < len(blocks) else b["at"] + 60
        end = b["at"] + d if 3 <= d <= 180 else min(nxt, b["at"] + 90)
        if spans and b["at"] - spans[-1][1] < 4:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([b["at"], end])
    out = []
    for a, e in spans:
        a, e = max(a, rec_start), min(e, rec_end)
        if e - a >= 5:
            out.append({"start": round(a - rec_start, 1), "end": round(e - rec_start, 1), "source": "régie", "on": True})
    return out


def merge(cuts: list[dict]) -> list[dict]:
    """Fusionne les coupures qui se touchent (une page de pub vue par deux indices)."""
    out: list[dict] = []
    for c in sorted(cuts, key=lambda c: c["start"]):
        if out and c["start"] <= out[-1]["end"] + 3:
            p = out[-1]
            p["end"] = max(p["end"], c["end"])
            if c["source"] not in p["source"]:
                p["source"] += " + " + c["source"]
            p["on"] = p["on"] or c["on"]
        else:
            out.append(dict(c))
    return out


# ---------------------------------------------------------------- coupe
def cut(src: Path, dst: Path, cuts: list[dict], kbps: int, title: str) -> bool:
    on = [c for c in cuts if c.get("on")]
    if not on:
        return False
    expr = "+".join(f"between(t,{c['start']:.2f},{c['end']:.2f})" for c in on)
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
           "-vn", "-af", f"aselect='not({expr})',asetpts=N/SR/TB", "-c:a", "aac", "-b:a", f"{kbps}k",
           "-metadata", f"title={title}", "-movflags", "+faststart", str(dst)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        log.warning("coupe-pub : %s", p.stderr[-300:])
    return p.returncode == 0 and dst.exists() and dst.stat().st_size > 0


def to_original(pos: float, cuts: list[dict]) -> float:
    """Position dans la version coupée → position dans l'original."""
    for c in sorted((c for c in cuts if c.get("on")), key=lambda c: c["start"]):
        if pos >= c["start"]:
            pos += c["end"] - c["start"]
        else:
            break
    return pos


def summary(cuts: list[dict]) -> dict:
    on = [c for c in cuts or [] if c.get("on")]
    return {"count": len(on), "seconds": round(sum(c["end"] - c["start"] for c in on))}


def dumps(cuts: list[dict]) -> str:
    return json.dumps(cuts, ensure_ascii=False)


# ---------------------------------------------------------------- comparaison avec le podcast
# Le podcast d'une émission, c'est l'émission sans les pubs ni les flashs. En suivant le podcast
# morceau par morceau dans l'enregistrement, tout ce que l'enregistrement a en plus est à couper.
# Ce que le podcast a en plus (ses propres pubs, son générique) est simplement ignoré.
CHUNK_S = 10.0       # un morceau du podcast cherché dans l'enregistrement
STEP_S = 5.0
CHUNK_THR = 0.55     # ressemblance minimale d'un morceau
EDGE_S = 2.0         # fenêtre courte pour trouver la limite exacte d'une coupure
EDGE_THR = 0.45
MAX_PODGAP_S = 12 * 60  # au-delà, ce n'est plus une page de pub (podcast découpé, heure manquante)


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    if len(a) != len(b) or not len(a):
        return -1.0
    a = a - a.mean()
    b = b - b.mean()
    d = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / d) if d > 1e-9 else -1.0


def align(FR: np.ndarray, FP: np.ndarray) -> list[tuple[float, float, float]]:
    """Morceaux du podcast retrouvés dans l'enregistrement : (position podcast, position enregistrement, score), en secondes."""
    L, step = int(CHUNK_S * FPS), int(STEP_S * FPS)
    out: list[tuple[float, float, float]] = []
    off = None  # décalage enregistrement - podcast, en trames
    lost = 0
    for p in range(0, len(FP) - L + 1, step):
        T = FP[p:p + L]
        if float(T.std()) < 0.05:
            continue  # silence : rien à reconnaître
        if off is None:
            a, b = 0, len(FR)
        else:  # on cherche un peu avant (petit écart) et loin après (une page de pub, voire plusieurs)
            a = max(0, p + off - int(30 * FPS))
            b = min(len(FR), p + off + L + int((MAX_BREAK_S * (1 + min(lost, 3))) * FPS))
        c = match(FR[a:b], T)
        if not len(c):
            lost += 1
            continue
        i = int(np.argmax(c))
        if c[i] >= CHUNK_THR:
            r = a + i
            if off is None or r - p >= off - int(30 * FPS):
                off = r - p
                out.append((p / FPS, r / FPS, round(float(c[i]), 3)))
                lost = 0
                continue
        lost += 1
    return out


def _edge(FR: np.ndarray, FP: np.ndarray, r: int, off: int, direction: int, limit: int) -> int:
    """Depuis la trame r de l'enregistrement (qui suit le podcast avec ce décalage), avance tant que ça ressemble encore."""
    w = int(EDGE_S * FPS)
    s = int(0.5 * FPS)
    best = r
    t = r
    while abs(t - r) <= limit:
        a = t if direction > 0 else t - w
        pa = a - off
        if a < 0 or a + w > len(FR) or pa < 0 or pa + w > len(FP):
            break
        if _corr(FR[a:a + w], FP[pa:pa + w]) < EDGE_THR:
            break
        best = t
        t += direction * s
    if best == r:
        return r
    return best + direction * (w - s)  # la dernière fenêtre ressemblante va jusqu'à best ± w


def podcast_breaks(FR: np.ndarray, FPs: list[np.ndarray], min_cover: float = 0.5) -> tuple[list[dict], dict]:
    """Coupures = passages de l'enregistrement absents de tous les podcasts du jour (un ou plusieurs épisodes)."""
    L = int(CHUNK_S * FPS)
    spans: list[tuple[int, int, int, int]] = []  # (début, fin) dans l'enregistrement, décalage, n° du podcast
    pod_len = 0.0
    matched = 0.0
    for k, FP in enumerate(FPs):
        pod_len += len(FP) / FPS
        anchors = align(FR, FP)
        matched += len(anchors) * STEP_S
        for pp, rr, _ in anchors:
            r = int(rr * FPS)
            spans.append((r, r + L, r - int(pp * FPS), k))
    info = {"podcast_s": round(pod_len), "matched_s": round(matched), "cover": round(matched / pod_len, 2) if pod_len else 0}
    if not spans or matched < min_cover * min(pod_len, len(FR) / FPS):
        info["why"] = "podcast trop différent de l'enregistrement"
        return [], info
    spans.sort()
    cov: list[list[int]] = []
    for a, b, off, k in spans:
        if cov and a <= cov[-1][1]:
            if b > cov[-1][1]:
                cov[-1][1], cov[-1][2], cov[-1][3] = b, off, k
        else:
            cov.append([a, b, off, k, off, k])  # début, fin, décalage à la fin, podcast à la fin, décalage au début, podcast au début
    cuts = []
    min_gap = int(MIN_BREAK_S * FPS)
    for left, right in zip(cov, cov[1:]):
        if right[0] - left[1] < min_gap - L:  # un seul morceau raté : bruit, pas une pub
            continue
        s = _edge(FR, FPs[left[3]], left[1] - L, left[2], +1, 2 * L)
        e = _edge(FR, FPs[right[5]], right[0] + L, right[4], -1, 2 * L)
        if min_gap <= e - s <= MAX_PODGAP_S * FPS:  # plus long : une partie de l'émission absente du podcast, pas une pub
            cuts.append({"start": round(s / FPS, 1), "end": round(e / FPS, 1), "source": "podcast", "on": True})
    # avant le début et après la fin de l'émission (marges de l'enregistrement : fin de l'émission d'avant, flash…)
    head = _edge(FR, FPs[cov[0][5]], cov[0][0] + L, cov[0][4], -1, 2 * L)
    tail = _edge(FR, FPs[cov[-1][3]], cov[-1][1] - L, cov[-1][2], +1, 2 * L)
    if min_gap <= head <= MAX_PODGAP_S * FPS:
        cuts.insert(0, {"start": 0.0, "end": round(head / FPS, 1), "source": "podcast (avant l'émission)", "on": True})
    if min_gap <= len(FR) - tail <= MAX_PODGAP_S * FPS:
        cuts.append({"start": round(tail / FPS, 1), "end": round(len(FR) / FPS, 1), "source": "podcast (après l'émission)", "on": True})
    info["cuts"] = len(cuts)
    return cuts, info


def learn_from(path: Path, cuts: list[dict], folder: Path, station_id: str, limit: int = 2) -> list[dict]:
    """Les coupures trouvées grâce au podcast apprennent les jingles de la radio (pour les émissions sans podcast)."""
    out = []
    for c in [c for c in cuts if c.get("source") == "podcast" and 20 <= c["end"] - c["start"] <= MAX_BREAK_S][:limit]:
        out += learn(path, c["start"], c["end"], folder, station_id)
    return out
