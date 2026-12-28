"""Enregistrements : extraits du tampon, exportés en AAC (.m4a) compact."""
from __future__ import annotations

import datetime as dt
import logging
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from .db import DB
from .tuner import TunerManager

log = logging.getLogger("onderra.recorder")


def occurrences(show: dict, frm: float, to: float, tz: ZoneInfo) -> list[tuple[float, float]]:
    """Créneaux (début, fin) d'une émission de la grille perso entre frm et to."""
    out = []
    h, m = (int(x) for x in show["start"].split(":"))
    day = dt.datetime.fromtimestamp(frm, tz).date() - dt.timedelta(days=1)
    last = dt.datetime.fromtimestamp(to, tz).date()
    while day <= last:
        if str(day.weekday()) in show["days"]:
            s = dt.datetime(day.year, day.month, day.day, h, m, tzinfo=tz).timestamp()
            e = s + int(show["duration"]) * 60
            if e > frm and s < to:
                out.append((s, e))
        day += dt.timedelta(days=1)
    return out


STOP = {"le", "la", "les", "l", "de", "du", "des", "d", "et", "en", "a", "au", "aux", "avec", "the", "emission", "integrale", "best", "of"}


def _words(t: str) -> set[str]:
    import unicodedata
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return {w for w in re.findall(r"[a-z0-9]+", t) if w not in STOP}


def follow_grid(db: DB, show: dict, a: float, b: float) -> tuple[float, float, str]:
    """Horaire réel d'une diffusion d'après la grille de la radio.
    « grid » : la grille donne l'émission (horaire repris) ; « absent » : la grille du jour est là mais sans
    l'émission (et elle l'a déjà donnée un autre jour) ; « fixed » : pas de grille, on garde l'horaire réglé."""
    sw = _words(show["title"])
    items = db.q("SELECT start, end, title FROM guide WHERE station_id=? AND end>? AND start<? ORDER BY start",
                 (show["station_id"], a - 4 * 3600, b + 4 * 3600))
    if not sw or not items:
        return a, b, "fixed"
    hits = [it for it in items if (iw := _words(it["title"])) and (sw <= iw or (iw <= sw and len(iw) >= 2))]
    if hits:
        it = min(hits, key=lambda it: abs(it["start"] - a))
        db.set(f"showgrid:{show['id']}", time.time())
        return it["start"], it["end"], "grid"
    covered = items[0]["start"] <= a + 600 and items[-1]["end"] >= b - 600
    if covered and db.get(f"showgrid:{show['id']}"):
        return a, b, "absent"
    return a, b, "fixed"


class Recorder:
    def __init__(self, db: DB, tuners: TunerManager, rec_dir: Path, settings):
        self.db = db
        self.tuners = tuners
        self.dir = rec_dir
        self.settings = settings
        self.dir.mkdir(parents=True, exist_ok=True)
        self._stop = threading.Event()
        self.busy = threading.Lock()
        self.notify = None  # fonction (titre, message) : prévient sur le téléphone (Home Assistant)
        self.after_export = None  # fonction (id) : coupe-pub, lancée après un export réussi

    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.settings()["timezone"])

    def start(self) -> None:
        threading.Thread(target=self._loop, name="recorder", daemon=True).start()

    def shutdown(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # pragma: no cover
                log.exception("recorder tick")
            self._stop.wait(5.0)

    def tick(self, now: float | None = None) -> None:
        now = now or time.time()
        s = self.settings()
        pre = float(s["preroll_minutes"]) * 60
        tz = self.tz()
        # 1) programmer les enregistrements des émissions marquées « enregistrer »
        for show in self.db.q("SELECT sh.*, s.margin_before mb, s.margin_after ma FROM shows sh "
                              "LEFT JOIN stations s ON s.id=sh.station_id WHERE sh.record=1"):
            mb, ma = (show.get("mb") or 0) * 60, (show.get("ma") or 0) * 60
            for a0, b0 in occurrences(show, now - 4 * 3600, now + 36 * 3600, tz):
                # l'horaire suit la grille de la radio (avancée, retard, émission supprimée ce jour-là)
                a, b, how = follow_grid(self.db, show, a0, b0)
                if b <= now:
                    continue
                # une diffusion = un enregistrement, même si les marges ou l'horaire changent entre-temps
                cur = self.db.one("SELECT * FROM recordings WHERE show_id=? AND start>? AND start<?",
                                  (show["id"], min(a, a0) - 4 * 3600, max(a, a0) + 4 * 3600))
                if cur:
                    if cur["status"] == "scheduled" and cur["start"] > now + pre + 60:
                        if how == "absent":
                            self.db.x("DELETE FROM recordings WHERE id=?", (cur["id"],))
                            log.info("« %s » absente de la grille : enregistrement retiré", show["title"])
                        elif abs(cur["start"] - (a - mb)) > 60 or abs(cur["end"] - (b + ma)) > 60:
                            self.db.x("UPDATE recordings SET start=?, end=? WHERE id=?", (a - mb, b + ma, cur["id"]))
                            log.info("« %s » : horaire repris de la grille", show["title"])
                    elif cur["status"] == "recording" and how == "grid" and b + ma > cur["end"] and a - mb < cur["end"]:
                        self.db.x("UPDATE recordings SET end=? WHERE id=?", (b + ma, cur["id"]))  # l'émission finit plus tard
                    continue
                if how == "absent" or a <= now:
                    continue
                self.db.x("INSERT OR IGNORE INTO recordings(station_id,show_id,title,start,end,status,created) "
                          "VALUES(?,?,?,?,?,'scheduled',?)",
                          (show["station_id"], show["id"], show["title"], a - mb, b + ma, now))
        # 2) préchargement : émissions préférées et enregistrements à venir
        for show in self.db.q("SELECT * FROM shows WHERE favorite=1 OR record=1"):
            for a, b in occurrences(show, now - 6 * 3600, now + pre + 60, tz):
                if a - pre <= now <= b + 120:
                    self.tuners.want(show["station_id"], f"show{show['id']}", b + 120)
        for r in self.db.q("SELECT * FROM recordings WHERE status IN ('scheduled','recording')"):
            if r["start"] - pre <= now <= r["end"] + 120:
                self.tuners.want(r["station_id"], f"rec{r['id']}", r["end"] + 120)
            if r["status"] == "scheduled" and r["start"] <= now < r["end"]:
                self.db.x("UPDATE recordings SET status='recording' WHERE id=?", (r["id"],))
            if r["start"] <= now < r["end"]:
                self.note_via(r)
            if r["start"] - 60 <= now:
                self.sync_parts(r)
        # 3) exporter les enregistrements terminés
        for r in self.db.q("SELECT * FROM recordings WHERE status IN ('scheduled','recording') "
                           "AND end + ? < ?", (SEGMENT_GRACE, now)):
            self.export(r["id"])
        # 4) ne garder que les N derniers épisodes de chaque émission
        for show in self.db.q("SELECT id, keep FROM shows WHERE record=1"):
            old = self.db.q("SELECT id FROM recordings WHERE show_id=? AND status='done' "
                            "ORDER BY start DESC LIMIT -1 OFFSET ?", (show["id"], max(1, show["keep"])))
            for r in old:
                self.delete(r["id"])

    def note_via(self, r: dict) -> None:
        """Retient par où l'enregistrement a été reçu (internet, DAB+, FM, sport en direct)."""
        t = self.tuners.tuners.get(r["station_id"])
        issue = (t.last_error if t else "") or self.tuners.busy.get(r["station_id"], "")
        if issue and (not t or not t.running() or t.fails):
            msg = "source en panne : " + issue[:200]
            if r.get("error") != msg:
                self.db.x("UPDATE recordings SET error=? WHERE id=?", (msg, r["id"]))
        if not t or not t.running():
            return
        u = t.url.lower()
        kinds = {"dab" if u.startswith("dab://") else "fm" if u.startswith("fm://") else "web"}
        if r["station_id"] in self.tuners.fallback:
            kinds.add("secours")
        if self.tuners.is_live_sport(r["station_id"], time.time()):
            kinds.add("sport")
        have = set(filter(None, (r.get("via") or "").split(",")))
        if not kinds <= have:
            self.db.x("UPDATE recordings SET via=? WHERE id=?", (",".join(sorted(have | kinds)), r["id"]))

    def parts_dir(self, rec_id: int) -> Path:
        return self.dir / "parts" / f"rec{rec_id}"

    def sync_parts(self, r: dict) -> int:
        """Copie au fil de l'eau les segments de l'enregistrement dans /data : un redémarrage d'Onderra
        (tampon en mémoire vidé) ne fait plus perdre ce qui a déjà été reçu."""
        d = self.parts_dir(r["id"])
        n = 0
        for sg in self.tuners.segments(r["station_id"], r["start"], r["end"]):
            dst = d / f"{sg['start']:.3f}_{sg['duration']:.3f}.ts"
            if dst.exists():
                continue
            src = self.tuners.root / sg["file"]
            try:
                if src.stat().st_size > 0:
                    d.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, dst)
                    n += 1
            except FileNotFoundError:
                continue
        return n

    def parts(self, rec_id: int) -> list[dict]:
        out = []
        for f in self.parts_dir(rec_id).glob("*.ts") if self.parts_dir(rec_id).exists() else []:
            m = re.match(r"^(\d+\.\d+)_(\d+\.\d+)\.ts$", f.name)
            if m and f.stat().st_size > 0:
                out.append({"path": f, "start": float(m.group(1)), "duration": float(m.group(2))})
        return sorted(out, key=lambda x: x["start"])

    def export(self, rec_id: int) -> dict:
        out = self._export(rec_id)
        if out and out["status"] == "done" and self.after_export:
            threading.Thread(target=self.after_export, args=(rec_id,), daemon=True).start()
        try:
            if self.notify and out and (out["status"] == "failed" or out.get("error")):
                st = self.db.one("SELECT name FROM stations WHERE id=?", (out["station_id"],))
                head = "Enregistrement raté" if out["status"] == "failed" else "Enregistrement incomplet"
                when = time.strftime("%d/%m %H:%M", time.localtime(out["start"]))
                self.notify(f"Onderra : {head}", f"« {out['title']} » ({st['name'] if st else '?'}, {when}) : {out.get('error') or 'échec'}")
        except Exception:  # pragma: no cover
            log.exception("notification")
        return out

    def _export(self, rec_id: int) -> dict:
        with self.busy:
            r = self.db.one("SELECT * FROM recordings WHERE id=?", (rec_id,))
            if not r:
                raise KeyError(rec_id)
            self.db.x("UPDATE recordings SET status='exporting' WHERE id=?", (rec_id,))
            self.sync_parts(r)
            segs = [sg for sg in self.parts(rec_id) if sg["start"] + sg["duration"] > r["start"] and sg["start"] < r["end"]]
            if not segs:
                why = (r.get("error") or "").removeprefix("source en panne : ")
                self.db.x("UPDATE recordings SET status='failed', error=? WHERE id=?",
                          (f"aucun son reçu : {why}" if why else "aucun son gardé pour ce créneau (flux coupé ou Onderra redémarré)", rec_id))
                return self.db.one("SELECT * FROM recordings WHERE id=?", (rec_id,))
            lst = self.dir / f"rec{rec_id}.txt"
            lst.write_text("".join(f"file '{sg['path'].as_posix()}'\n" for sg in segs))
            offset = max(0.0, r["start"] - segs[0]["start"])
            duration = min(r["end"], segs[-1]["start"] + segs[-1]["duration"]) - max(r["start"], segs[0]["start"])
            name = f"{time.strftime('%Y%m%d-%H%M', time.localtime(r['start']))}-{rec_id}.m4a"
            out = self.dir / name
            kbps = int(self.settings()["record_kbps"])
            cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                   "-f", "concat", "-safe", "0", "-i", str(lst),
                   "-ss", f"{offset:.2f}", "-t", f"{max(1.0, duration):.2f}",
                   "-vn", "-c:a", "aac", "-b:a", f"{kbps}k",
                   "-metadata", f"title={r['title']}",
                   "-movflags", "+faststart", str(out)]
            p = subprocess.run(cmd, capture_output=True, text=True)
            lst.unlink(missing_ok=True)
            if p.returncode != 0 or not out.exists():
                self.db.x("UPDATE recordings SET status='failed', error=? WHERE id=?",
                          ((p.stderr or "ffmpeg")[-300:], rec_id))  # morceaux gardés : « Réessayer »
            else:
                shutil.rmtree(self.parts_dir(rec_id), ignore_errors=True)
                gaps = coverage_gap(segs, r["start"], r["end"])
                why = (r.get("error") or "").removeprefix("source en panne : ")
                if gaps > 60 and why:
                    why = f" ; {why[:150]}"
                else:
                    why = ""
                self.db.x("UPDATE recordings SET status='done', file=?, size=?, error=? WHERE id=?",
                          (name, out.stat().st_size,
                           f"{int(gaps // 60)} min manquantes (flux coupé{why})" if gaps > 60 else None, rec_id))
            return self.db.one("SELECT * FROM recordings WHERE id=?", (rec_id,))

    def clip(self, station_id: str, start: float, end: float, out: Path, title: str) -> bool:
        """Extrait du tampon un passage court (partage) en .m4a."""
        segs = [sg for sg in self.tuners.segments(station_id, start, end)
                if (self.tuners.root / sg["file"]).exists()]
        if not segs:
            return False
        out.parent.mkdir(parents=True, exist_ok=True)
        lst = out.with_suffix(".txt")
        lst.write_text("".join(f"file '{(self.tuners.root / sg['file']).as_posix()}'\n" for sg in segs))
        offset = max(0.0, start - segs[0]["start"])
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
               "-f", "concat", "-safe", "0", "-i", str(lst), "-ss", f"{offset:.2f}", "-t", f"{end - start:.2f}",
               "-vn", "-c:a", "aac", "-b:a", "96k", "-metadata", f"title={title}", "-movflags", "+faststart", str(out)]
        p = subprocess.run(cmd, capture_output=True, text=True)
        lst.unlink(missing_ok=True)
        return p.returncode == 0 and out.exists()

    def delete(self, rec_id: int) -> None:
        shutil.rmtree(self.parts_dir(rec_id), ignore_errors=True)
        r = self.db.one("SELECT file, file_orig FROM recordings WHERE id=?", (rec_id,))
        for f in (r["file"], r["file_orig"]) if r else ():
            if f:
                (self.dir / f).unlink(missing_ok=True)
        self.db.x("DELETE FROM recordings WHERE id=?", (rec_id,))
        self.db.x("DELETE FROM progress WHERE item=?", (f"rec:{rec_id}",))


SEGMENT_GRACE = 20  # secondes après la fin pour laisser arriver le dernier segment


def coverage_gap(segs: list[dict], start: float, end: float) -> float:
    covered = 0.0
    for s in segs:
        a, b = max(start, s["start"]), min(end, s["start"] + s["duration"])
        covered += max(0.0, b - a)
    return max(0.0, (end - start) - covered)
