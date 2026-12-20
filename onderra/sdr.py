"""Clé radio (RTL-SDR) pilotée par Onderra : DAB+ (welle-cli) ou FM (rtl_fm + RDS redsea).

La clé ne fait qu'une chose à la fois : un bouquet DAB+ (toutes ses radios ensemble) OU une station FM
OU une recherche. TunerManager choisit l'usage le plus prioritaire ; ce module démarre et arrête les
programmes qui tiennent la clé.

Adresses des radios : dab://<canal>/<identifiant> (ex. dab://6A/0xf201) et fm://<MHz> (ex. fm://97.3).
"""
from __future__ import annotations

import json
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path

log = logging.getLogger("onderra.sdr")

FM_RE = re.compile(r"^fm://(\d{2,3}(?:\.\d{1,2})?)$")
WELLE_PORT = int(os.environ.get("ONDERRA_WELLE_PORT", "7979"))
RDS_DIR = Path(os.environ.get("ONDERRA_RDS_DIR", "/tmp/onderra-rds"))


def parse_fm(url: str) -> float | None:
    m = FM_RE.match(url or "")
    if not m:
        return None
    f = float(m.group(1))
    return f if 76 <= f <= 108 else None


def is_fm(url: str) -> bool:
    return (url or "").startswith("fm://")


def is_sdr(url: str) -> bool:
    return is_fm(url) or (url or "").startswith("dab://")


def resource(url: str):
    """Usage de la clé demandé par une radio : ("dab", canal) ou ("fm", fréquence)."""
    from . import dab
    p = dab.parse(url)
    if p:
        return ("dab", p[0])
    f = parse_fm(url)
    return ("fm", f) if f else None


def available() -> bool:
    return bool(shutil.which("welle-cli") or shutil.which("rtl_fm"))


class Engine:
    def __init__(self):
        self.lock = threading.RLock()
        self.welle: subprocess.Popen | None = None
        self.welle_channel: str | None = None
        self.scanning = False
        self.last_dab_use = 0.0
        self.released_at = 0.0   # dernière fois qu'un programme a lâché la clé

    SETTLE = 1.5  # secondes de repos de la clé entre deux usages (FM ↔ DAB+, changement de fréquence)

    def released(self) -> None:
        self.released_at = time.time()

    def ready(self) -> bool:
        return time.time() - self.released_at >= self.SETTLE

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{WELLE_PORT}"

    # --- DAB+ ---------------------------------------------------------
    def welle_running(self) -> bool:
        return self.welle is not None and self.welle.poll() is None

    def ensure_dab(self, channel: str) -> str:
        """Démarre welle-cli (ou change de canal) et renvoie l'adresse de son serveur."""
        from . import dab
        with self.lock:
            self.last_dab_use = time.time()
            if not self.welle_running():
                if not shutil.which("welle-cli"):
                    raise RuntimeError("welle-cli absent de cette installation")
                log.info("welle-cli démarre sur le canal %s", channel)
                self.welle = subprocess.Popen(["welle-cli", "-c", channel, "-w", str(WELLE_PORT)],
                                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                              stderr=open("/tmp/welle-cli.log", "ab"), start_new_session=True)
                self.welle_channel = channel
                dab._current[self.base] = channel
                for _ in range(40):  # le serveur web répond en quelques secondes
                    time.sleep(0.5)
                    try:
                        dab.mux(self.base)
                        break
                    except Exception:
                        if not self.welle_running():
                            raise RuntimeError("welle-cli s'est arrêté (clé absente ou occupée ?)")
                time.sleep(3)
            elif self.welle_channel != channel:
                dab.set_channel(self.base, channel)
                self.welle_channel = channel
                time.sleep(4)
            return self.base

    def stop_dab(self) -> None:
        from . import dab
        with self.lock:
            if self.welle_running():
                log.info("welle-cli s'arrête (clé libérée)")
                self.released_at = time.time()
                try:
                    os.killpg(self.welle.pid, signal.SIGTERM)
                    self.welle.wait(timeout=5)
                except Exception:
                    try:
                        os.killpg(self.welle.pid, signal.SIGKILL)
                    except Exception:
                        pass
            self.welle = None
            self.welle_channel = None
            dab._current.pop(self.base, None)
            time.sleep(0.5)

    # --- FM -------------------------------------------------------------
    def fm_input(self, station_id: str, freq: float) -> str:
        """Commande shell qui sort l'audio FM (s16le 171 kHz mono) et écrit le RDS à côté."""
        self.stop_dab()
        RDS_DIR.mkdir(parents=True, exist_ok=True)
        rds = RDS_DIR / f"{re.sub(r'[^A-Za-z0-9_-]', '_', station_id)}.jsonl"
        rtl = f"rtl_fm -f {freq:.2f}M -M fm -l 0 -A std -p 0 -s 171k -F 9 -"
        if shutil.which("redsea"):
            return f"{rtl} 2>/dev/null | tee >(redsea -r 171k > {shlex.quote(str(rds))} 2>/dev/null)"
        return f"{rtl} 2>/dev/null"


ENGINE = Engine()


def fm_command(station_id: str, freq: float, out_args: list[str]) -> list[str]:
    """Commande complète (bash) : rtl_fm → ffmpeg (désaccentuation 50 µs, 48 kHz) → segments du tampon."""
    src = ENGINE.fm_input(station_id, freq)
    ff = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "warning",
          "-f", "s16le", "-ar", "171000", "-ac", "1", "-i", "-",
          "-af", "lowpass=f=15000,aemphasis=mode=reproduction:type=50fm"] + out_args
    return ["bash", "-c", f"set -o pipefail; {src} | {' '.join(shlex.quote(a) for a in ff)}"]


def rds(station_id: str) -> dict:
    """Dernières infos RDS d'une station FM : {"ps": nom, "rt": texte}."""
    p = RDS_DIR / f"{re.sub(r'[^A-Za-z0-9_-]', '_', station_id)}.jsonl"
    out: dict = {}
    try:
        with open(p, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 20000))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return out
    names: dict[str, int] = {}
    for ln in lines:
        try:
            o = json.loads(ln)
        except ValueError:
            continue
        if o.get("ps"):
            out["ps"] = o["ps"].strip()
            names[out["ps"]] = names.get(out["ps"], 0) + 1
        rt = o.get("radiotext") or o.get("partial_radiotext")
        if o.get("radiotext"):
            out["rt"] = rt.strip()
    if names:  # nom stable : le plus fréquent, vu au moins 3 fois (certaines radios font défiler du texte dans le PS)
        best = max(names, key=names.get)
        if names[best] >= 3:
            out["name"] = best
    return out


UNNAMED = re.compile(r"(?i)^\s*(fm\s*)?\d{2,3}([.,]\d{1,2})?\s*(mhz)?\s*$")


def unnamed(name: str) -> bool:
    """« FM 97.3 », « 97,3 MHz » : station ajoutée sans nom RDS."""
    return bool(UNNAMED.match(name or ""))


# --- recherche FM ---------------------------------------------------------
fm_scan_state: dict = {"running": False, "step": "", "done": 0, "total": 0, "found": [], "error": ""}


FM_MAX = 60  # stations FM lues au plus (les plus fortes ; ~9 s de RDS chacune)


def find_peaks(rows: list[tuple[float, float]], min_db: float = 8.0, spacing: float = 0.2,
               limit: int | None = None) -> list[float]:
    """Fréquences (MHz, au 0,1 près) nettement au-dessus du bruit de fond ; les « limit » plus fortes."""
    if not rows:
        return []
    levels = sorted(db for _, db in rows)
    floor = levels[len(levels) // 3]
    cands = sorted(((db, f) for f, db in rows if db - floor >= min_db), reverse=True)
    peaks: list[float] = []
    for db, f in cands:
        f = round(f * 10) / 10
        if all(abs(f - p) >= spacing - 1e-6 for p in peaks):
            peaks.append(f)
            if limit and len(peaks) >= limit:
                break
    return sorted(peaks)


def parse_rtl_power(text: str) -> list[tuple[float, float]]:
    """Sortie CSV de rtl_power → [(MHz, dB)] (moyenne des balayages)."""
    acc: dict[float, list[float]] = {}
    for ln in text.splitlines():
        parts = [p.strip() for p in ln.split(",")]
        if len(parts) < 7:
            continue
        try:
            lo, step = float(parts[2]), float(parts[4])
            vals = [float(x) for x in parts[6:] if x not in ("", "nan", "-nan")]
        except ValueError:
            continue
        for i, v in enumerate(vals):
            f = round((lo + step * (i + 0.5)) / 1e6, 3)
            acc.setdefault(f, []).append(v)
    return sorted((f, sum(v) / len(v)) for f, v in acc.items())


def scan_progress() -> str:
    """« recherche FM en cours (10/35, ~3 min) » ou « recherche DAB+ en cours (canal 8B, 12/38) »."""
    from . import dab
    f, d = fm_scan_state, dab.scan_state
    if f.get("running"):
        left = max(0, (f.get("total") or 0) - (f.get("done") or 0))
        per = 15 if "Deuxième" in (f.get("step") or "") else 8
        return f"recherche FM en cours ({f.get('done', 0)}/{f.get('total', 0)}, ~{max(1, round(left * per / 60))} min)"
    if d.get("running"):
        left = max(0, (d.get("total") or 0) - (d.get("done") or 0))
        return f"recherche DAB+ en cours (canal {d.get('channel') or '?'}, {d.get('done', 0)}/{d.get('total', 0)}, ~{max(1, round(left * 8 / 60))} min)"
    return "recherche en cours"


def read_rds(freq: float, seconds: int) -> tuple[str, str]:
    """Écoute une fréquence quelques secondes et renvoie (nom RDS le plus fréquent, code PI)."""
    if not shutil.which("redsea"):
        return "", ""
    cmd = f"timeout {seconds} rtl_fm -f {freq:.2f}M -M fm -l 0 -A std -p 0 -s 171k -F 9 - 2>/dev/null | redsea -r 171k 2>/dev/null"
    # lancé dans son propre groupe : « Arrêter la recherche » coupe rtl_fm et redsea tout de suite (SIGTERM)
    import tempfile
    with tempfile.TemporaryFile("w+") as out:
        p = subprocess.Popen(["bash", "-c", cmd], stdout=out, stderr=subprocess.DEVNULL, text=True, start_new_session=True)
        t_end = time.time() + seconds + 6
        while p.poll() is None and time.time() < t_end and not fm_scan_state.get("cancel"):
            time.sleep(0.2)
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
                p.wait(timeout=3)
            except Exception:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except Exception:
                    pass
                p.wait()
        out.seek(0)
        res = out.read()
    ENGINE.released()
    time.sleep(ENGINE.SETTLE)
    names, pis = [], []
    for ln in res.splitlines():
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if (d.get("ps") or "").strip():
            names.append(d["ps"].strip())
        if d.get("pi"):
            pis.append(str(d["pi"]))
    name = max(set(names), key=names.count) if names else ""
    pi = max(set(pis), key=pis.count) if pis else ""
    return name, pi


def fm_scan(stop_tuners) -> list[dict]:
    """Repère les stations FM (rtl_power) puis lit leur nom RDS quelques secondes chacune."""
    st = fm_scan_state
    st.update(running=True, step="Balayage de la bande FM", done=0, total=0, found=[], error="", cancel=False)
    ENGINE.scanning = True
    found: list[dict] = []
    try:
        stop_tuners()
        ENGINE.stop_dab()
        time.sleep(1)
        try:
            out = subprocess.run(["rtl_power", "-f", "87.5M:108M:25k", "-g", "40", "-i", "10", "-1", "-"],
                                 capture_output=True, text=True, timeout=120).stdout
        except (OSError, subprocess.TimeoutExpired) as e:
            st["error"] = f"rtl_power : {e}"
            return []
        peaks = find_peaks(parse_rtl_power(out), min_db=6.0, limit=FM_MAX)
        st.update(step="Lecture des noms RDS", total=len(peaks))
        info: dict[float, tuple[str, str]] = {f: ("", "") for f in peaks}
        for f in peaks:
            if st.get("cancel"):
                break
            info[f] = read_rds(f, 8)
            found.append({"freq": f, "name": info[f][0], "url": f"fm://{f:.1f}", "pi": info[f][1]})
            st["found"] = list(found)
            st["done"] += 1
        # deuxième essai, plus long, sur les fréquences restées sans nom
        again = [f for f in peaks if not info[f][0]]
        if again and shutil.which("redsea"):
            st.update(step="Deuxième lecture RDS des stations sans nom", done=0, total=len(again))
            for f in again:
                if st.get("cancel"):
                    break
                info[f] = read_rds(f, 15)
                for x in found:
                    if x["freq"] == f:
                        x["name"], x["pi"] = info[f]
                st["found"] = list(found)
                st["done"] += 1
        # même code PI sur deux fréquences voisines = la même station vue deux fois : on garde la plus proche du centre
        out_list, seen = [], {}
        for x in found:
            pi = x.get("pi")
            if pi and pi in seen and abs(seen[pi]["freq"] - x["freq"]) <= 0.3:
                continue
            if pi:
                seen[pi] = x
            out_list.append(x)
        found[:] = out_list
        st["found"] = list(found)
        return found
    finally:
        ENGINE.scanning = False
        st.update(running=False, step="")
