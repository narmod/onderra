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
            cmd = ffmpeg_command(url, self.dir, self.run, self.kbps)
        log.info("tuner %s start: %s", self.station_id, self.url)
        err = open(self.stderr_path, "ab")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=err, start_new_session=True)
        err.close()

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self) -> None:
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


def ffmpeg_command(url: str, out_dir: Path, run: int, kbps: int) -> list[str]:
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "warning",
           "-user_agent", USER_AGENT]
    if url.startswith("http"):
        cmd += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_at_eof", "1",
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
            "error": (t.last_error if t else "") or "",
            "wanted": self.wanted(station_id),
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

    def tick(self, now: float | None = None) -> None:
        now = now or time.time()
        with self.lock:
            stations = {s["id"]: s for s in self.db.q(
                "SELECT id,url,always_buffer FROM stations")}
            wanted = {sid for sid in stations if self.wanted(sid, now)}
            # la clé radio ne fait qu'une chose à la fois : un bouquet DAB+ OU une station FM (OU une recherche)
            from . import sdr
            res = {sid: sdr.resource(stations[sid]["url"]) for sid in wanted if sdr.is_sdr(stations[sid]["url"])}
            res = {k: v for k, v in res.items() if v}
            if sdr.ENGINE.scanning:
                for sid in res:
                    wanted.discard(sid)
            elif len(set(res.values())) > 1:
                def prio(sid):
                    w = self.wants.get(sid, {})
                    return (any(r.startswith("rec") and u > now for r, u in w.items()), w.get("listen", 0), max(w.values(), default=0))
                keep = res[max(res, key=prio)]
                for sid, r in res.items():
                    if r != keep:
                        wanted.discard(sid)
                        t = self.tuners.get(sid)
                        if t:
                            t.last_error = "clé radio occupée (" + (f"bouquet {keep[1]}" if keep[0] == "dab" else f"FM {keep[1]} MHz") + ")"
            # arrêter d'abord ce qui n'est plus voulu (libère la clé radio)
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
                if t is None or t.url != st["url"]:
                    if t:
                        t.stop()
                    t = Tuner(sid, st["url"], self.root, int(self.settings()["buffer_kbps"]))
                    self.tuners[sid] = t
                if not t.running() and now >= t.next_try:
                    if t.proc is not None:  # il vient de s'arrêter
                        self.collect(t)
                        t.last_error = t.tail_error() or "flux interrompu"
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
