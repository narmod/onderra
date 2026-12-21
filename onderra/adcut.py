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
