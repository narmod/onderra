"""Radio numérique DAB+ reçue par une clé RTL-SDR, via welle-cli en mode serveur web.

Le récepteur (conteneur « onderra-dab ») écoute un seul bouquet (canal) à la fois ; toutes les radios de ce
bouquet sont disponibles en même temps. Une radio DAB+ est enregistrée dans Onderra avec l'adresse
« dab://<canal>/<identifiant> » (ex. dab://6A/0xf201) ; au moment de la recevoir, Onderra règle le canal
du récepteur puis lit son flux /mp3/<identifiant>.
"""
from __future__ import annotations

import re
import threading
import time

import httpx

# bande III (canaux utilisés en France : 5A à 13F)
CHANNELS = [f"{n}{l}" for n in range(5, 13) for l in "ABCD"] + [f"13{l}" for l in "ABCDEF"]
URL_RE = re.compile(r"^dab://([0-9]{1,2}[A-F])/(0x[0-9a-fA-F]+)$")
_lock = threading.Lock()
_current: dict[str, str] = {}   # récepteur → canal réglé par Onderra
scan_state: dict = {"running": False, "done": 0, "total": 0, "found": [], "error": "", "channel": ""}


def parse(url: str) -> tuple[str, str] | None:
    m = URL_RE.match(url or "")
    return (m.group(1).upper(), m.group(2).lower()) if m else None


def is_dab(url: str) -> bool:
    return (url or "").startswith("dab://")


def _client(timeout: float = 10) -> httpx.Client:
    return httpx.Client(timeout=timeout)


def mux(base: str) -> dict:
    with _client() as c:
        r = c.get(base.rstrip("/") + "/mux.json")
        r.raise_for_status()
        return r.json()


def set_channel(base: str, channel: str) -> None:
    with _client() as c:
        r = c.post(base.rstrip("/") + "/channel", content=channel.encode())
        r.raise_for_status()
    _current[base] = channel
    from . import sdr
    if base == sdr.ENGINE.base:
        sdr.ENGINE.welle_channel = channel


def current_channel(base: str) -> str | None:
    if base in _current:
        return _current[base]
    try:
        ch = (mux(base).get("ensemble") or {}).get("channel") or (mux(base).get("receiver") or {}).get("channel")
    except Exception:
        return None
    return ch


def resolve(url: str, base: str) -> str:
    """dab://6A/0xf201 → http://onderra-dab:7979/mp3/0xf201, après avoir réglé le canal si besoin."""
    p = parse(url)
    if not p:
        raise ValueError(f"adresse DAB+ invalide : {url}")
    channel, sid = p
    from . import sdr
    if base == sdr.ENGINE.base:  # récepteur intégré : Onderra lance welle-cli lui-même
        sdr.ENGINE.ensure_dab(channel)
        return f"{base}/mp3/{sid}"
    with _lock:
        if _current.get(base) != channel:
            set_channel(base, channel)
            time.sleep(4)  # synchronisation sur le nouveau bouquet
    return f"{base.rstrip('/')}/mp3/{sid}"


def _label(o) -> str:
    if isinstance(o, dict):
        return (o.get("label") or o.get("shortlabel") or "").strip()
    return str(o or "").strip()


def services(data: dict, channel: str) -> list[dict]:
    out = []
    ens = _label((data.get("ensemble") or {}).get("label"))
    for s in data.get("services") or []:
        sid = str(s.get("sid") or "").lower()
        name = _label(s.get("label"))
        if not sid or not name:
            continue
        audio = any((c.get("transportmode") or "").lower() == "audio" or c.get("ascty") for c in s.get("components") or []) \
            if s.get("components") else True
        if not audio:
            continue
        out.append({"channel": channel, "sid": sid, "name": name, "ensemble": ens,
                    "url": f"dab://{channel}/{sid}", "dls": _label(s.get("dls"))})
    return out


def scan(base: str, channels: list[str] | None = None, wait: float = 7.0) -> list[dict]:
    """Passe sur chaque canal et relève les radios trouvées (≈ 5 min pour toute la bande III)."""
    channels = channels or CHANNELS
    scan_state.update(running=True, done=0, total=len(channels), found=[], error="", channel="", cancel=False)
    found: list[dict] = []
    from . import sdr
    builtin = base == sdr.ENGINE.base
    try:
        if builtin:
            sdr.ENGINE.scanning = True   # les radios de la clé s'arrêtent pendant la recherche
            time.sleep(2.5)
            try:
                sdr.ENGINE.ensure_dab(channels[0])
            except Exception as e:
                scan_state["error"] = str(e)
                return []
        with _lock:
            for ch in channels:
                if scan_state.get("cancel"):
                    break
                scan_state["channel"] = ch
                try:
                    set_channel(base, ch)
                    time.sleep(wait)
                    got = services(mux(base), ch)
                    if not got:  # un bouquet lent à se décrire : un deuxième essai
                        time.sleep(wait / 2)
                        got = services(mux(base), ch)
                    found += got
                    scan_state["found"] = list(found)
                except httpx.HTTPError as e:
                    scan_state["error"] = f"récepteur injoignable ({e.__class__.__name__})"
                    break
                finally:
                    scan_state["done"] += 1
    finally:
        scan_state["running"] = False
        _current.pop(base, None)
        if builtin:
            sdr.ENGINE.welle_channel = None
            sdr.ENGINE.scanning = False
    return found
