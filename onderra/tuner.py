"""Tampon serveur : chaque station écoutée est reçue par ffmpeg et découpée en
segments AAC de quelques secondes. Ces segments servent :
  - au direct (playlist HLS avec retour en arrière),
  - aux enregistrements (extraits du tampon),
  - plus tard à la coupure des pubs.
"""
from __future__ import annotations

import csv
import logging
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .db import DB

log = logging.getLogger("onderra.tuner")

SEGMENT_SECONDS = 6
USER_AGENT = "Onderra/0.1 (+https://github.com/narmod/onderra)"
DAB = {"url": "integre"}   # « integre » : welle-cli lancé par Onderra ; sinon adresse d'un récepteur externe


def dab_base() -> str:
    """Adresse du serveur welle-cli à utiliser (sans le démarrer)."""
    from . import sdr
    u = DAB["url"] or "integre"
    return sdr.ENGINE.base if u == "integre" else u


def explain_error(url: str, err: str) -> str:
    """Erreur de ffmpeg traduite quand on sait pourquoi (adresse bloquée par le DNS du réseau…)."""
    import socket
    from urllib.parse import urlparse
    if not url.startswith(("http://", "https://")) or not re.search(r"refused|resolve|Name or service|Network is unreachable|timed out", err or "", re.I):
        return err
    host = urlparse(url).hostname or ""
    try:
        addrs = {a[4][0] for a in socket.getaddrinfo(host, None)}
    except OSError:
        return f"adresse introuvable ({host}) : DNS du réseau ou site en panne"
    if addrs and addrs <= {"0.0.0.0", "::", "127.0.0.1", "::1"}:
        return f"adresse bloquée par le DNS du réseau ({host} → {', '.join(sorted(addrs))}) : bloqueur de pub (AdGuard) à régler"
    return err


@dataclass
class Tuner:
    station_id: str
    url: str
    root: Path
    kbps: int
    proc: subprocess.Popen | None = None
    run: int = 0
    csv_pos: int = 0
    base: float | None = None      # heure murale correspondant au temps 0 du run
    meta_events: list = field(default_factory=list)  # (heure, clé, valeur) des métadonnées ICY reçues
    pending_disc: bool = False
    started: float = 0.0
    fails: int = 0
    next_try: float = 0.0
    last_error: str = ""
    stderr_path: Path | None = None

    @property
    def dir(self) -> Path:
        return self.root / self.station_id

    def csv_path(self) -> Path:
        return self.dir / f"run{self.run}.csv"

    def start(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.run = int(time.time())
        self.csv_pos = 0
        self.base = None
        self.pending_disc = True
        self.started = time.time()
        self.stderr_path = self.dir / "ffmpeg.log"
        url = self.url
        from . import sdr
        if sdr.is_fm(url):
            full = ffmpeg_command("-", self.dir, self.run, self.kbps)
            out_args = full[full.index("-i") + 2:]
            cmd = sdr.fm_command(self.station_id, sdr.parse_fm(url), out_args)
        else:
            if url.startswith("dab://"):
                from . import dab
                url = dab.resolve(url, dab_base())
            cmd = ffmpeg_command(url, self.dir, self.run, self.kbps, meta=url.startswith("http"))
        log.info("tuner %s start: %s", self.station_id, self.url)
        if "+level+verbose" in cmd:
            # flux internet : ffmpeg signale chaque changement de métadonnées ICY (titre, marqueurs de pub des régies) ;
            # on les note avec l'heure, le reste (avertissements, erreurs) va dans ffmpeg.log comme avant
            self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.PIPE, start_new_session=True)
            threading.Thread(target=self._read_stderr, args=(self.proc,), daemon=True).start()
        else:
            err = open(self.stderr_path, "ab")
            self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=err, start_new_session=True)
            err.close()

    def _read_stderr(self, proc) -> None:
        try:
            with open(self.stderr_path, "ab") as out:
                for raw in proc.stderr:
                    line = raw.decode("utf-8", "replace").rstrip()
                    m = META_RE.search(line)
                    if m:
                        self.meta_events.append((time.time(), m.group(1).strip()[:60], m.group(2).strip()[:300]))
                        del self.meta_events[:-500]
                        continue
                    lv = LEVEL_RE.match(line)
                    if lv and lv.group(1) in ("verbose", "debug", "trace", "info"):
                        continue
                    out.write((LEVEL_RE.sub("", line) + "\n").encode())
                    out.flush()
        except Exception:  # pragma: no cover
            pass

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self) -> None:
        from . import sdr
        if self.proc is not None and sdr.is_fm(self.url):
            sdr.ENGINE.released()  # rtl_fm lâche la clé : petit repos avant le prochain usage
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
                self.proc.wait(timeout=5)
            except Exception:
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except Exception:
                    pass
        self.proc = None

    def tail_error(self) -> str:
        try:
            data = self.stderr_path.read_bytes()[-600:] if self.stderr_path else b""
            lines = [l for l in data.decode("utf-8", "replace").splitlines() if l.strip()]
            return lines[-1][:300] if lines else ""
        except OSError:
            return ""

    def read_new_segments(self) -> list[tuple[str, float, float]]:
        """Lit les segments terminés que ffmpeg a ajoutés à la liste CSV."""
        p = self.csv_path()
        try:
            with open(p, "r", encoding="utf-8") as fh:
                fh.seek(self.csv_pos)
                data = fh.read()
        except FileNotFoundError:
            return []
        if not data:
            return []
        # ne garder que les lignes complètes
        cut = data.rfind("\n")
        if cut < 0:
            return []
        self.csv_pos += len(data[: cut + 1].encode("utf-8"))
        out = []
        for row in csv.reader(data[: cut + 1].splitlines()):
            if len(row) < 3:
                continue
            try:
                out.append((row[0], float(row[1]), float(row[2])))
            except ValueError:
                continue
        return out


META_RE = re.compile(r"Metadata update for ([^:]+): (.*)$")
LEVEL_RE = re.compile(r"^(?:\[[^\]]*\] )*?\[(trace|debug|verbose|info|warning|error|fatal|panic)\] ")


def ffmpeg_command(url: str, out_dir: Path, run: int, kbps: int, meta: bool = False) -> list[str]:
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "+level+verbose" if meta else "warning",
           "-user_agent", USER_AGENT]
    if url.startswith("http"):
        # HLS : la fin d'une liste .m3u8 est normale ; « at_eof » la ferait relire en boucle (80 s de silence au départ)
        hls = url.split("?")[0].split("#")[0].lower().endswith((".m3u8", ".m3u"))
        cmd += ["-icy", "1", "-reconnect", "1", "-reconnect_streamed", "1", *([] if hls else ["-reconnect_at_eof", "1"]),
                "-reconnect_delay_max", "15", "-rw_timeout", "20000000"]
    cmd += ["-i", url, "-vn", "-map", "0:a:0",
            "-c:a", "aac", "-b:a", f"{kbps}k", "-ar", "48000", "-ac", "2",
            "-f", "segment", "-segment_time", str(SEGMENT_SECONDS),
            "-segment_format", "mpegts",
            "-segment_list", str(out_dir / f"run{run}.csv"),
            "-segment_list_type", "csv", "-segment_list_flags", "+live",
            "-reset_timestamps", "0",
            "-strftime", "1", str(out_dir / f"r{run}-%s.ts")]
    return cmd


SPORT_RE = re.compile(
    r"\b(match|matchs|foot(ball)?|ligue ?1|ligue des champions|champions league|coupe du monde|coupe de france|"
    r"euro 20\d\d|multiplex|rugby|top ?14|xv de france|tour de france|roland|jeux olympiques|JO 20\d\d|grand prix|"
    r"formule ?1|f1|moto ?gp|basket|handball|tennis|cyclisme|ol\b|om\b|psg|asse|bleus|en direct du stade|"
    r"tout le sport|sports? (en )?direct|radio foot|direct sport|intégrale sport|rmc sport)",
    re.I)


@dataclass
class Want:
    reason: str
    until: float


class TunerManager:
    """Démarre / arrête les récepteurs selon les besoins (écoute, favoris,
    émissions préchargées, enregistrements) et nettoie le tampon."""

    def __init__(self, db: DB, root: Path, settings):
        self.db = db
        self.root = root
        self.settings = settings
        self.tuners: dict[str, Tuner] = {}
        self.wants: dict[str, dict[str, float]] = {}
        self.lock = threading.RLock()
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.last_cleanup = 0.0
        self.fallback: dict[str, tuple[str, float]] = {}   # radio → (source de secours, jusqu'à)
        self.bad: dict[str, dict[str, float]] = {}   # radio → {source en panne: jusqu'à}
        self.notes: dict[str, str] = {}
        self.busy: dict[str, str] = {}                     # radios en attente de la clé (et pourquoi)                    # pourquoi une autre source que celle choisie
        self.root.mkdir(parents=True, exist_ok=True)

    # --- besoins -------------------------------------------------------
    def want(self, station_id: str, reason: str, until: float) -> None:
        with self.lock:
            w = self.wants.setdefault(station_id, {})
            w[reason] = max(w.get(reason, 0), until)

    def touch(self, station_id: str) -> None:
        """Appelé à chaque lecture : garde le récepteur actif un moment."""
        linger = float(self.settings()["linger_minutes"]) * 60
        self.want(station_id, "listen", time.time() + linger)

    def wanted(self, station_id: str, now: float | None = None) -> bool:
        now = now or time.time()
        st = self.db.one("SELECT always_buffer FROM stations WHERE id=?", (station_id,))
        if st and st["always_buffer"]:
            return True
        return any(until > now for until in self.wants.get(station_id, {}).values())

    def status(self, station_id: str) -> dict:
        t = self.tuners.get(station_id)
        first = self.db.one("SELECT MIN(start) a FROM segments WHERE station_id=?", (station_id,))
        last = self.db.one("SELECT start+duration e, seq FROM segments WHERE station_id=? "
                           "ORDER BY seq DESC LIMIT 1", (station_id,))
        return {
            "running": bool(t and t.running()),
            "since": t.started if t and t.running() else None,
            "first": first["a"] if first else None,
            "live": last["e"] if last else None,
            "error": (t.last_error if t else "") or self.busy.get(station_id, ""),
            "wanted": self.wanted(station_id),
            "source": t.url if t else None,
            "note": self.notes.get(station_id, ""),
            "fallback": station_id in self.fallback,
            "has_air": self.has_air(station_id),
            "sport": self.is_live_sport(station_id, time.time()),
        }

    # --- boucle ---------------------------------------------------------
    def start(self) -> None:
        self.thread = threading.Thread(target=self._loop, name="tuners", daemon=True)
        self.thread.start()

    def shutdown(self) -> None:
        self._stop.set()
        with self.lock:
            for t in self.tuners.values():
                t.stop()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # pragma: no cover - ne jamais tuer la boucle
                log.exception("tuner tick")
            self._stop.wait(1.0)

    FAILS_BEFORE_FALLBACK = 3
    FALLBACK_SECONDS = 600

    @staticmethod
    def web_alt(st: dict) -> str | None:
        from .multisource import sources_of
        return next((s["url"] for s in sources_of(st) if s["kind"] == "web"), None)

    def key_holder(self, now: float | None = None) -> dict | None:
        """Enregistrement qui tient la clé radio en ce moment (None si la clé est libre pour l'écoute)."""
        from . import sdr
        now = now or time.time()
        for sid, t in self.tuners.items():
            if not sdr.is_sdr(t.url):
                continue
            for reason, until in self.wants.get(sid, {}).items():
                if reason.startswith("rec") and until > now:
                    r = self.db.one("SELECT r.id, r.title, r.start, r.end, r.status, s.name station FROM recordings r "
                                    "LEFT JOIN stations s ON s.id=r.station_id WHERE r.id=?", (reason[3:],)) if reason[3:].isdigit() else None
                    res = sdr.resource(t.url)
                    return {"recording": r, "station_id": sid, "source": t.url,
                            "what": f"bouquet DAB+ {res[1]}" if res and res[0] == "dab" else f"FM {res[1]} MHz" if res else t.url}
        return None

    def has_air(self, sid: str) -> bool:
        from .multisource import sources_of
        st = self.db.one("SELECT url, sources FROM stations WHERE id=?", (sid,))
        return bool(st) and any(s["kind"] != "web" for s in sources_of(st))

    def is_live_sport(self, sid: str, now: float) -> bool:
        g = self.db.one("SELECT title, subtitle, description FROM guide WHERE station_id=? AND start<=? AND end>? "
                        "ORDER BY start DESC LIMIT 1", (sid, now, now))
        return bool(g and SPORT_RE.search(" ".join(filter(None, (g["title"], g["subtitle"], g["description"])))))

    def priority(self, use: str) -> list[str]:
        """Ordre des types de flux (Admin › Priorité des flux) pour « listen », « record » ou « sport »."""
        default = {"listen": ["web", "dab", "fm"], "record": ["web", "dab", "fm"], "sport": ["fm", "dab", "web"]}[use]
        got = (self.settings().get("source_priority") or {}).get(use) or default
        got = [k for k in got if k in ("web", "dab", "fm")]
        return got + [k for k in default if k not in got]

    @staticmethod
    def pick(srcs: list[dict], order: list[str], prefer: str | None = None, clean_first: bool = False) -> str | None:
        """Première source selon l'ordre des types ; à type égal, celle choisie dans la fiche.

        clean_first : parmi les flux internet, ceux du diffuseur passent avant ceux qui ajoutent de la pub
        (régie, TuneIn, myTuner), même si un flux à pub est celui de la fiche.
        """
        from .multisource import ad_score
        for k in order:
            same = [s for s in srcs if s["kind"] == k]
            if not same:
                continue
            if clean_first and k == "web":
                best = min(ad_score(s["url"], s.get("origin")) for s in same)
                same = [s for s in same if ad_score(s["url"], s.get("origin")) == best]
            urls = [s["url"] for s in same]
            return prefer if prefer in urls else urls[0]
        return None

    def choose_sources(self, stations: dict, wanted: set, now: float) -> dict[str, str]:
        """Source utilisée par chaque radio voulue.

        - écoute : la source fixée dans la fiche, sinon la première selon la priorité « écoute » ;
        - sport en direct écouté : priorité « sport » (antenne d'abord par défaut, moins de retard) ;
        - enregistrement : priorité « enregistrement » (internet d'abord par défaut : la clé reste libre) ;
        - si le flux tombe (3 échecs de suite), il est mis de côté 10 min et la source suivante prend le relais.
        """
        from .multisource import kind_of, sources_of
        urls = {}
        for sid in wanted:
            st = stations[sid]
            srcs = sources_of(st)
            fixed = st.get("source_mode") == "fixed"
            rec = any(r.startswith("rec") and t > now for r, t in self.wants.get(sid, {}).items())
            listen = self.wants.get(sid, {}).get("listen", 0) > now
            if listen and self.is_live_sport(sid, now) and self.settings().get("sport_on_air", True):
                order = self.priority("sport")
            elif rec:
                order = self.priority("record")
            elif fixed:
                order = [kind_of(st["url"])] + [k for k in self.priority("listen") if k != kind_of(st["url"])]
            else:
                order = self.priority("listen")
            bad = {x: t for x, t in self.bad.get(sid, {}).items() if t > now}
            self.bad[sid] = bad
            ok = [x for x in srcs if x["url"] not in bad] or srcs
            clean = self.settings().get("prefer_clean_streams", True) and not fixed
            u = self.pick(ok, order, st["url"], clean) or st["url"]
            fb = self.fallback.get(sid)
            if fb and fb[1] > now and any(x["url"] == fb[0] for x in srcs) and fb[0] not in bad:
                u = fb[0]
            elif fb:
                self.fallback.pop(sid, None)
                self.notes.pop(sid, None)
            t = self.tuners.get(sid)
            if t and t.url == u and t.fails >= self.FAILS_BEFORE_FALLBACK:
                # garde-fou : la source en panne est mise de côté 10 min et on essaie la suivante
                # (autre flux internet, DAB+ ou FM), puis encore la suivante si elle tombe aussi
                bad[u] = now + self.FALLBACK_SECONDS
                alt = self.pick([x for x in srcs if x["url"] not in bad], order, None, clean)
                if alt:
                    log.warning("tuner %s : %s en panne, bascule sur %s", sid, u, alt)
                    self.notes[sid] = "flux en panne (" + (t.last_error or "?")[:80] + "), bascule " + \
                        ("sur un autre flux internet" if kind_of(alt) == "web" == kind_of(u) else
                         "sur internet" if kind_of(alt) == "web" else "sur l'antenne")
                    u = alt
                    self.fallback[sid] = (u, now + self.FALLBACK_SECONDS)
                else:
                    self.bad[sid] = {}  # plus rien d'autre : on réessaie la même source (le récepteur se relance)
            urls[sid] = u
        return urls

    def tick(self, now: float | None = None) -> None:
        now = now or time.time()
        with self.lock:
            stations = {s["id"]: s for s in self.db.q(
                "SELECT id,url,sources,codec,bitrate,always_buffer,source_mode,kbps FROM stations")}
            wanted = {sid for sid in stations if self.wanted(sid, now)}
            self.busy.clear()
            urls = self.choose_sources(stations, wanted, now)
            from . import sdr
            res = {sid: sdr.resource(u) for sid, u in urls.items()}
            res = {k: v for k, v in res.items() if v}
            web_alt = {sid: self.web_alt(stations[sid]) for sid in res}
            if sdr.ENGINE.scanning:
                for sid in res:  # recherche en cours : internet si possible, sinon on attend
                    if web_alt[sid]:
                        urls[sid] = web_alt[sid]
                        self.fallback.pop(sid, None)
                    else:
                        wanted.discard(sid)
                        self.busy[sid] = "clé radio occupée : " + sdr.scan_progress()
            elif len(set(res.values())) > 1:
                def prio(sid):
                    w = self.wants.get(sid, {})
                    # une bascule de secours ne prend jamais la clé à une radio qui l'utilise déjà
                    return (sid not in self.fallback, any(r.startswith("rec") and u > now for r, u in w.items()),
                            w.get("listen", 0), max(w.values(), default=0))
                keep = res[max(res, key=prio)]
                for sid, r in res.items():
                    if r != keep:
                        busy = "clé radio occupée (" + (f"bouquet {keep[1]}" if keep[0] == "dab" else f"FM {keep[1]} MHz") + ")"
                        if web_alt[sid]:  # la radio a aussi un flux internet : on le prend
                            urls[sid] = web_alt[sid]
                            self.fallback.pop(sid, None)
                            self.notes[sid] = busy + " : flux internet utilisé"
                        else:
                            wanted.discard(sid)
                            self.busy[sid] = busy
                            t = self.tuners.get(sid)
                            if t:
                                t.last_error = busy
            res = {sid: sdr.resource(urls[sid]) for sid in wanted if sdr.resource(urls[sid])}
            # arrêter d'abord ce qui n'est plus voulu (libère la clé radio)
            for sid in list(self.fallback):
                if sid not in wanted:
                    del self.fallback[sid]
            for sid, t in list(self.tuners.items()):
                if sid not in wanted:
                    t.stop()
                    self.collect(t)
                    del self.tuners[sid]
            # welle-cli intégré : relâché une minute après la dernière radio DAB+
            if any(r[0] == "dab" for sid, r in res.items() if sid in wanted):
                sdr.ENGINE.last_dab_use = now
            elif sdr.ENGINE.welle_running() and not sdr.ENGINE.scanning and now - sdr.ENGINE.last_dab_use > 60:
                sdr.ENGINE.stop_dab()
            # démarrer / relancer
            for sid in wanted:
                st = stations[sid]
                t = self.tuners.get(sid)
                url = urls.get(sid, st["url"])
                kb = int(st.get("kbps") or self.settings()["buffer_kbps"])
                if t is None or t.url != url or getattr(t, "kbps", kb) != kb:
                    if t:
                        t.stop()
                        self.collect(t)
                    t = Tuner(sid, url, self.root, kb)
                    self.tuners[sid] = t
                if not t.running() and now >= t.next_try:
                    if sdr.is_sdr(url) and not sdr.ENGINE.ready() and not (url.startswith("dab://") and sdr.ENGINE.welle_running()):
                        continue  # la clé vient d'être lâchée : on attend son repos (1,5 s) avant de la reprendre
                    if t.proc is not None:  # il vient de s'arrêter
                        self.collect(t)
                        err = explain_error(t.url, t.tail_error() or "flux interrompu")
                        if err != t.last_error:
                            log.warning("tuner %s : %s s'est arrêté : %s", sid, t.url[:80], err)
                        t.last_error = err
                        t.fails += 1
                        t.proc = None
                    t.next_try = now + min(60, 2 ** min(t.fails, 6))
                    try:
                        t.start()
                    except Exception as e:  # OSError, récepteur DAB+ injoignable…
                        t.last_error = str(e) or e.__class__.__name__
                        t.fails += 1
            for t in self.tuners.values():
                n = self.collect(t)
                if n and t.running() and time.time() - t.started > 30:
                    t.fails = 0
                    t.last_error = ""
            # oublier les besoins expirés
            for sid in list(self.wants):
                self.wants[sid] = {r: u for r, u in self.wants[sid].items() if u > now}
                if not self.wants[sid]:
                    del self.wants[sid]
        if now - self.last_cleanup > 30:
            self.last_cleanup = now
            self.cleanup(now)

    def collect(self, t: Tuner) -> int:
        if t.meta_events:  # métadonnées du flux (titres, marqueurs de pub) : gardées 10 jours
            ev, t.meta_events[:] = list(t.meta_events), []
            self.db.many("INSERT INTO stream_meta(station_id,at,k,v) VALUES(?,?,?,?)",
                         [(t.station_id, a, k, v) for a, k, v in ev])
        new = t.read_new_segments()
        if not new:
            return 0
        rows = []
        last = self.db.one("SELECT MAX(seq) m FROM segments WHERE station_id=?", (t.station_id,))
        seq = (last["m"] or 0) if last else 0
        for fname, s, e in new:
            path = t.dir / fname
            if t.base is None:
                # nom r<run>-<epoch>.ts : heure murale de création du 1er segment
                try:
                    wall = float(fname.rsplit("-", 1)[1].split(".")[0])
                except (IndexError, ValueError):
                    wall = time.time() - (e - s)
                t.base = wall - s
            seq += 1
            rows.append((t.station_id, seq, str(path.relative_to(self.root)), t.base + s,
                         max(0.1, e - s), 1 if t.pending_disc else 0))
            t.pending_disc = False
        self.db.many("INSERT OR REPLACE INTO segments(station_id,seq,file,start,duration,disc) "
                     "VALUES(?,?,?,?,?,?)", rows)
        return len(rows)

    # --- nettoyage --------------------------------------------------------
    def retention(self, station: dict) -> float:
        s = self.settings()
        hours = float(s["buffer_hours"]) if station.get("always_buffer") or station.get("favorite") \
            else float(s["demand_minutes"]) / 60
        return hours * 3600

    def cleanup(self, now: float | None = None) -> int:
        now = now or time.time()
        removed = 0
        protected = self.db.q("SELECT station_id, start, end FROM recordings "
                              "WHERE status IN ('scheduled','recording','exporting')")
        for st in self.db.q("SELECT id, favorite, always_buffer FROM stations"):
            limit = now - self.retention(st)
            keep_from = min([r["start"] - 60 for r in protected
                             if r["station_id"] == st["id"] and r["start"] < now] + [limit])
            old = self.db.q("SELECT seq, file FROM segments WHERE station_id=? AND start+duration < ?",
                            (st["id"], keep_from))
            for seg in old:
                try:
                    (self.root / seg["file"]).unlink()
                except FileNotFoundError:
                    pass
            if old:
                self.db.x("DELETE FROM segments WHERE station_id=? AND start+duration < ?",
                          (st["id"], keep_from))
                removed += len(old)
        # supprimer les vieux CSV de runs terminés
        for d in self.root.iterdir() if self.root.exists() else []:
            if not d.is_dir():
                continue
            if not self.db.one("SELECT 1 FROM stations WHERE id=?", (d.name,)):
                shutil.rmtree(d, ignore_errors=True)
                self.db.x("DELETE FROM segments WHERE station_id=?", (d.name,))
                continue
            active = self.tuners.get(d.name)
            for c in d.glob("run*.csv"):
                if active and c == active.csv_path():
                    continue
                if now - c.stat().st_mtime > 3600:
                    c.unlink(missing_ok=True)
            # segments orphelins (non indexés)
            known = {r["file"].split("/")[-1] for r in self.db.q(
                "SELECT file FROM segments WHERE station_id=?", (d.name,))}
            for f in d.glob("*.ts"):
                if f.name not in known and now - f.stat().st_mtime > 120:
                    f.unlink(missing_ok=True)
        return removed

    # --- HLS --------------------------------------------------------------
    def segments(self, station_id: str, start: float | None = None, end: float | None = None):
        sql = "SELECT seq,file,start,duration,disc FROM segments WHERE station_id=?"
        args: list = [station_id]
        if start is not None:
            sql += " AND start+duration > ?"
            args.append(start)
        if end is not None:
            sql += " AND start < ?"
            args.append(end)
        return self.db.q(sql + " ORDER BY seq", args)

    def playlist(self, station_id: str, at: float | None = None, window: float | None = None) -> str | None:
        segs = self.segments(station_id, start=(time.time() - window) if window else None)
        if not segs:
            return None
        lines = ["#EXTM3U", "#EXT-X-VERSION:6",
                 f"#EXT-X-TARGETDURATION:{SEGMENT_SECONDS + 2}",
                 f"#EXT-X-MEDIA-SEQUENCE:{segs[0]['seq']}",
                 "#EXT-X-INDEPENDENT-SEGMENTS"]
        disc_count = 0
        if at is not None:
            off = 0.0
            for s in segs:
                if s["start"] + s["duration"] > at:
                    off += max(0.0, at - s["start"])
                    break
                off += s["duration"]
            lines.append(f"#EXT-X-START:TIME-OFFSET={off:.2f},PRECISE=YES")
        else:
            lines.append(f"#EXT-X-START:TIME-OFFSET=-{SEGMENT_SECONDS * 3}")
        first = True
        for s in segs:
            if s["disc"] and not first:
                lines.append("#EXT-X-DISCONTINUITY")
                disc_count += 1
            if first or s["disc"]:
                lines.append("#EXT-X-PROGRAM-DATE-TIME:" + iso_ms(s["start"]))
            lines.append(f"#EXTINF:{s['duration']:.3f},")
            lines.append(f"seg/{s['seq']}.ts")
            first = False
        return "\n".join(lines) + "\n"


def iso_ms(ts: float) -> str:
    t = time.gmtime(ts)
    return time.strftime("%Y-%m-%dT%H:%M:%S", t) + f".{int((ts % 1) * 1000):03d}Z"
