"""Serveur web : API + web app installable."""
from __future__ import annotations

import json
import logging
import re
import os
import secrets
import shutil
import sqlite3
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from xml.sax.saxutils import escape

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import details, linkdir, multisource, myradio, plex, poddl, __version__, APP_NAME, artwork, dab, mytuner, rflive, sdr, sources, tuner, webgrids
from .db import DB
from .recorder import Recorder
from .tuner import TunerManager

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("onderra")

DATA = Path(os.environ.get("DATA_DIR", "/data"))
STATIC = Path(__file__).parent / "static"

DEFAULTS = {
    "buffer_hours": 3,          # tampon des stations favorites
    "demand_minutes": 60,       # tampon des autres stations écoutées
    "buffer_disk": True,        # tampon sur le disque de /data : le retour en arrière survit aux redémarrages
    "backup_keep": 14,          # sauvegardes de nuit de la base gardées (data/sauvegardes)
    "ad_cut": True,             # coupe-pub à la fin des enregistrements (marqueurs des régies, jingles appris)
    "ad_keep_days": 7,          # original gardé N jours après la coupe (pour remettre une coupure)
    "prefer_clean_streams": True,  # flux du diffuseur avant les flux avec pub ajoutée (régie, TuneIn, myTuner)
    "sport_on_air": True,       # sport en direct : écouter par l'antenne (DAB+/FM) si la radio y est captée
    "source_priority": {"listen": ["web", "dab", "fm"], "record": ["web", "dab", "fm"], "sport": ["fm", "dab", "web"]},  # Admin › Priorité des flux
    "linger_minutes": 10,       # récepteur gardé actif après l'écoute (zapping)
    "preroll_minutes": 5,       # préchargement avant une émission préférée
    "buffer_kbps": 96,          # qualité du tampon (AAC)
    "record_kbps": 64,          # qualité des enregistrements (AAC, ~29 Mo/h)
    "country": "FR",
    "timezone": os.environ.get("TZ", "Europe/Paris"),
    "radiofrance_token": "",
    "base_url": "",             # adresse publique pour le flux podcast (sinon celle de la requête)
    "skin": "studio",
    "ha_url": "",               # Home Assistant, pour Music Assistant (ex. http://192.168.3.3:8123)
    "ha_token": "",             # jeton longue durée créé dans le profil HA
    "ha_notify": "",            # service de notification HA (ex. mobile_app_iphone_d_arnaud) ; vide = notification persistante
    "plex_library": False,      # copie rangée des enregistrements et podcasts dans data/plex (bibliothèque Plex)
    "podcastindex_key": "",     # Podcast Index (facultatif, gratuit sur api.podcastindex.org)
    "podcastindex_secret": "",
    "dab_url": "integre",       # récepteur DAB+ : « integre » (welle-cli lancé par Onderra) ou adresse d'un welle-cli externe
}


class App:
    def __init__(self, data: Path):
        self.data = data
        self.port = int(os.environ.get("PORT") or 8790)
        self.db = DB(data / "onderra.db")
        if not self.db.get("feed_token"):
            self.db.set("feed_token", secrets.token_urlsafe(12))
        self._settings_cache: dict | None = None
        disk = bool(dict(DEFAULTS, **(self.db.get("settings", {}) or {})).get("buffer_disk"))
        self.buffer_dir = data / "buffer" if disk else Path(os.environ.get("BUFFER_DIR") or data / "buffer")
        self.tuners = TunerManager(self.db, self.buffer_dir, self.settings)
        self.recorder = Recorder(self.db, self.tuners, data / "recordings", self.settings)
        self.recorder.after_export = self.ad_process
        self.ad_lock = threading.Lock()
        self.recorder.notify = self.notify
        self.poddl = poddl.Downloader(self.db, data / "podcasts")
        self._stop = threading.Event()
        self.doing: dict[str, str] = {}      # tâches de fond en cours : clé → libellé (panneau Activité)
        self.history: list[dict] = []        # tâches récentes (50 dernières)
        self.slides: dict[str, tuple[str, bytes, str]] = {}   # diaporama DAB+ : station → (empreinte, image, type)

    def settings(self) -> dict:
        if self._settings_cache is None:
            s = dict(DEFAULTS)
            s.update(self.db.get("settings", {}) or {})
            self._settings_cache = s
            tuner.DAB["url"] = s.get("dab_url") or DEFAULTS["dab_url"]
        return self._settings_cache

    def save_settings(self, patch: dict) -> dict:
        s = dict(self.db.get("settings", {}) or {})
        for k, v in patch.items():
            if k in DEFAULTS:
                s[k] = type(DEFAULTS[k])(v) if DEFAULTS[k] is not None and v is not None else v
        self.db.set("settings", s)
        self._settings_cache = None
        return self.settings()

    # tâches de fond : grilles, podcasts, titres en cours
    def start(self) -> None:
        gone = [g for g in self.db.q("SELECT station_id, seq, file FROM segments") if not (self.tuners.root / g["file"]).exists()]
        if gone:
            self.db.many("DELETE FROM segments WHERE station_id=? AND seq=?", [(g["station_id"], g["seq"]) for g in gone])
        if gone:
            log.info("%d segments du tampon disparus au redémarrage (retirés de l'index)", len(gone))
        # logos HD : les logos Wikimedia passent de 256 à 512 px (copie locale refaite au prochain passage)
        if not self.db.get("logos_hd_v1"):
            self.db.x("UPDATE stations SET logo=REPLACE(logo, 'width=256', 'width=512'), logo_file=NULL "
                      "WHERE logo LIKE '%Special:FilePath%width=256%'")
            self.db.set("logos_hd_v1", True)
        # radios ajoutées avant qu'un lecteur de grille existe pour elles
        for st in self.db.q("SELECT id, name FROM stations WHERE guide_provider IS NULL"):
            ref = webgrids.guess(st["name"])
            if ref:
                self.db.x("UPDATE stations SET guide_provider='web', guide_ref=? WHERE id=?", (ref, st["id"]))
            elif mytuner.guess(st["name"]):
                self.db.x("UPDATE stations SET guide_provider='mytuner', guide_ref=? WHERE id=?",
                          (mytuner.guess(st["name"]), st["id"]))
        self.tuners.start()
        self.recorder.start()
        self.poddl.start()
        # reprendre les téléchargements interrompus par un redémarrage
        for e in self.db.q("SELECT podcast_id, guid FROM episodes WHERE dl IN ('queued','downloading')"):
            self.db.x("UPDATE episodes SET dl=NULL WHERE podcast_id=? AND guid=?", (e["podcast_id"], e["guid"]))
            self.poddl.enqueue(e["podcast_id"], e["guid"])
        threading.Thread(target=self._background, name="background", daemon=True).start()

    def fetch_slide(self, sid: str, service: str) -> str | None:
        """Image du diaporama DAB+ (pochette, animateur…) gardée en mémoire ; renvoie son adresse dans l'app."""
        import hashlib
        try:
            import httpx
            r = httpx.get(f"{tuner.dab_base()}/slide/{service}", timeout=5)
        except Exception:
            return None
        ctype = r.headers.get("content-type", "")
        if r.status_code != 200 or not ctype.startswith("image/") or len(r.content) < 200:
            return None
        h = hashlib.sha1(r.content).hexdigest()[:10]
        self.slides[sid] = (h, r.content, ctype)
        # gardée sur disque (5 dernières par radio) : l'image reste après un redémarrage
        return artwork.save_image(self.data / "images", "slide-" + artwork.safe_id(sid), r.content, keep=5) \
            or f"api/stations/{sid}/slide?h={h}"

    def _act(self, key: str, label: str):
        """Note une tâche de fond pour le panneau « Activité » (contexte : with self._act(...))."""
        app = self

        class _Ctx:
            def __enter__(self):
                app.doing[key] = label
                self.t0 = time.time()
                self.result = ""
                return self

            def __exit__(self, et, ev, tb):
                app.doing.pop(key, None)
                app.history.append({"at": time.time(), "label": label, "seconds": round(time.time() - self.t0, 1),
                                    "result": (f"erreur : {ev}" if ev else self.result)[:200]})
                del app.history[:-50]
                return False
        return _Ctx()

    # ------------------------------------------------------------ coupe-pub
    def ad_dir(self) -> Path:
        return self.data / "adcut"

    def ad_process(self, rid: int, detect: bool = True, cuts: list | None = None) -> dict | None:
        """Repère les pubs d'un enregistrement (si detect) et refait la version sans pub depuis l'original."""
        from . import adcut
        with self.ad_lock:
            r = self.db.one("SELECT * FROM recordings WHERE id=? AND status='done'", (rid,))
            if not r or not r["file"]:
                return None
            if detect and not self.settings().get("ad_cut", True) and cuts is None:
                return None
            orig = r["file_orig"] or r["file"]
            src = self.recorder.dir / orig
            if not src.exists():
                self.db.x("UPDATE recordings SET ads_state=? WHERE id=?", ("error : original effacé, coupures figées", rid))
                return self.db.one("SELECT * FROM recordings WHERE id=?", (rid,))
            self.db.x("UPDATE recordings SET ads_state='en cours' WHERE id=?", (rid,))
            with self._act(f"adcut{rid}", f"Coupe-pub : {r['title']}") as act:
                try:
                    old = json.loads(r["ads"]) if r["ads"] else []
                    if cuts is None:
                        cuts = old
                    if detect:
                        keep = [c for c in cuts if c.get("source") == "à la main"]
                        ev = self.db.q("SELECT at, k, v FROM stream_meta WHERE station_id=? AND at>=? AND at<=? ORDER BY at",
                                       (r["station_id"], r["start"] - 5, r["end"] + 5))
                        found = adcut.icy_breaks(ev, r["start"], r["end"])
                        tpls = self.db.q("SELECT * FROM ad_jingles WHERE station_id=?", (r["station_id"],))
                        found += adcut.jingle_breaks(src, tpls, self.ad_dir())
                        pc = self.podcast_cuts(r, src)
                        if pc:  # le podcast dit précisément ce qui manque : il remplace les autres indices
                            found = pc
                        # une coupure retirée à la main reste retirée si on relance la recherche
                        off = [(c["start"], c["end"]) for c in old if not c.get("on")]
                        for c in found:
                            if any(abs(c["start"] - a) < 10 and abs(c["end"] - b) < 10 for a, b in off):
                                c["on"] = False
                        cuts = adcut.merge(keep + found)
                    cuts = [{**c, "start": float(c["start"]), "end": float(c["end"])} for c in cuts]
                    s = adcut.summary(cuts)
                    stem = orig.rsplit(".", 1)[0]
                    dst_name = f"{stem}-sanspub.m4a"
                    dst = self.recorder.dir / dst_name
                    if s["count"] and adcut.cut(src, dst, cuts, int(self.settings()["record_kbps"]), r["title"]):
                        self.db.x("UPDATE recordings SET file=?, file_orig=?, size=?, ads=?, ads_state=? WHERE id=?",
                                  (dst_name, orig, dst.stat().st_size, adcut.dumps(cuts),
                                   f"done : {s['count']} pub(s), {round(s['seconds'] / 60, 1)} min", rid))
                        act.result = f"{s['count']} pub(s) coupée(s)"
                    else:
                        if r["file_orig"]:  # plus rien à couper : on revient à l'original
                            dst.unlink(missing_ok=True)
                        self.db.x("UPDATE recordings SET file=?, file_orig=NULL, size=?, ads=?, ads_state=? WHERE id=?",
                                  (orig, src.stat().st_size, adcut.dumps(cuts) if cuts else None,
                                   "done : aucune pub repérée" if not cuts else "done : coupures remises", rid))
                        act.result = "aucune pub" if not cuts else "coupures remises"
                except Exception as e:  # pragma: no cover
                    log.exception("coupe-pub %s", rid)
                    self.db.x("UPDATE recordings SET ads_state=? WHERE id=?", (f"error : {e}"[:200], rid))
            return self.db.one("SELECT * FROM recordings WHERE id=?", (rid,))

    # le podcast de l'émission (même titre, même jour) sert de modèle : ce qu'il n'a pas, c'est de la pub
    POD_STOP = {"le", "la", "les", "l", "de", "du", "des", "d", "et", "en", "a", "au", "aux", "avec", "sur", "the", "podcast", "emission", "integrale"}

    @classmethod
    def _words(cls, t: str) -> set[str]:
        import unicodedata
        t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
        return {w for w in re.findall(r"[a-z0-9]+", t) if w not in cls.POD_STOP}

    MONTHS = ["janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout", "septembre", "octobre", "novembre", "decembre"]
    POD_EXTRA = re.compile(r"best[ -]?of|immanquable|meilleurs? moments?|livre du jour|varietes|extrait|bonus|coup de coeur|bande[ -]annonce|teaser")

    def _ep_date(self, title: str) -> tuple[int, int] | None:
        import unicodedata
        t = unicodedata.normalize("NFKD", title or "").encode("ascii", "ignore").decode().lower()
        m = re.search(r"\b(\d{1,2})(?:er)?\s+(" + "|".join(self.MONTHS) + r")\b", t)
        if m:
            return int(m.group(1)), self.MONTHS.index(m.group(2)) + 1
        m = re.search(r"\b(\d{1,2})[/.](\d{1,2})(?:[/.]\d{2,4})?\b", t)
        if m and 1 <= int(m.group(2)) <= 12:
            return int(m.group(1)), int(m.group(2))
        return None

    def podcast_episodes(self, r: dict) -> list[list[dict]]:
        """Épisodes de podcast qui sont cette émission, ce jour-là : des groupes à comparer chacun à part
        (un groupe = un épisode, ou les parties horaires d'un même jour), les plus sûrs d'abord."""
        import unicodedata
        from datetime import datetime
        from zoneinfo import ZoneInfo
        rw = self._words(r["title"])
        if not rw:
            return []
        tz = ZoneInfo(self.settings().get("timezone") or "Europe/Paris")
        day = datetime.fromtimestamp(r["start"], tz)
        rnorm = unicodedata.normalize("NFKD", r["title"]).encode("ascii", "ignore").decode().lower()
        pods = [p for p in self.db.q("SELECT id, title FROM podcasts")
                if (pw := self._words(p["title"])) and (rw <= pw or pw <= rw)]
        scored = []
        for p in pods:
            for e in self.db.q("SELECT * FROM episodes WHERE podcast_id=? AND published BETWEEN ? AND ?",
                               (p["id"], r["start"] - 3 * 3600, r["end"] + 48 * 3600)):
                e = dict(e)
                if e["duration"] and (e["duration"] < 8 * 60 or e["duration"] > (r["end"] - r["start"]) * 1.3 + 600):
                    continue  # extrait, ou plus long que l'émission
                t = unicodedata.normalize("NFKD", e["title"] or "").encode("ascii", "ignore").decode().lower()
                d = self._ep_date(e["title"])
                if d and d != (day.day, day.month):
                    continue  # un autre jour
                pub = datetime.fromtimestamp(e["published"] or 0, tz).date()
                if not d and (pub - day.date()).days not in (0, 1):
                    continue
                extra = bool(self.POD_EXTRA.search(t)) and not self.POD_EXTRA.search(rnorm)
                score = (3 if d else 0) + (2 if "integrale" in t else 0) + (1 if re.search(r"emission du|journal du", t) else 0) - (4 if extra else 0)
                e["_extra"] = extra
                e["_hour"] = bool(re.search(r"\b\d{1,2}h", t))
                scored.append((score, e))
        scored.sort(key=lambda x: (-x[0], -(x[1]["duration"] or 0)))
        groups, hourly = [], []
        for _, e in scored:
            (hourly if e["_hour"] and not e["_extra"] else groups).append(e)
        if hourly:  # parties horaires du même jour : comparées ensemble
            groups.insert(0, sorted(hourly, key=lambda e: e["published"] or 0)[:4])
            groups = [g if isinstance(g, list) else [g] for g in groups]
        else:
            groups = [[g] for g in groups]
        return groups[:3]

    def _pod_files(self, eps: list[dict], fetched: list[dict]) -> list[Path]:
        files = []
        for e in eps:
            if e.get("dl") != "done" or not e.get("local_file") or not (self.poddl.root / e["local_file"]).exists():
                self.poddl.download(e["podcast_id"], e["guid"])
                fetched.append(e)
                e = self.db.one("SELECT * FROM episodes WHERE podcast_id=? AND guid=?", (e["podcast_id"], e["guid"])) or e
            if e.get("dl") == "done" and e.get("local_file"):
                files.append(self.poddl.root / e["local_file"])
        return files

    def podcast_cuts(self, r: dict, src: Path) -> list[dict] | None:
        from . import adcut
        groups = self.podcast_episodes(r)
        if not groups:
            return None
        fetched: list[dict] = []
        best = None
        try:
            FR = None
            for g in groups:
                files = self._pod_files(g, fetched)
                if not files:
                    continue
                if FR is None:
                    FR = adcut.features(adcut.decode(src))
                cuts, info = adcut.podcast_breaks(FR, [adcut.features(adcut.decode(f)) for f in files])
                info["episodes"] = [e["title"] for e in g]
                info["extra"] = any(e["_extra"] for e in g)
                if best is None or (bool(cuts), info["matched_s"]) > (bool(best[0]), best[1]["matched_s"]):
                    best = (cuts, info)
                if cuts and info["cover"] >= 0.8 and not info["extra"]:
                    break  # le bon épisode : inutile d'essayer les autres
            if best is None:
                return None
            cuts, info = best
            inner = sum(c["end"] - c["start"] for c in cuts if c["source"] == "podcast")
            # prudence : un best-of ou trop de coupures = le podcast est sans doute un montage, pas l'émission entière
            if cuts and (info["extra"] or inner > 0.3 * (r["end"] - r["start"])):
                info["doubt"] = "best-of" if info["extra"] else "beaucoup de coupures"
                for c in cuts:
                    c["on"] = False
                    c["source"] += " (à vérifier)"
            self.db.set(f"podcut:{r['id']}", {"at": time.time(), "v": 2, **info})
            if cuts and not info.get("doubt") and len(self.db.q("SELECT id FROM ad_jingles WHERE station_id=?", (r["station_id"],))) < 6:
                for j in adcut.learn_from(src, cuts, self.ad_dir(), r["station_id"]):
                    self.db.x("INSERT INTO ad_jingles(station_id,kind,file,offset,rec_id,created) VALUES(?,?,?,?,?,?)",
                              (r["station_id"], j["kind"], j["file"], j["offset"], r["id"], time.time()))
            return cuts or None
        finally:
            for e in fetched:  # téléchargé seulement pour la comparaison : on ne garde pas
                pod = self.db.one("SELECT auto_dl FROM podcasts WHERE id=?", (e["podcast_id"],))
                if not (pod and pod["auto_dl"]):
                    self.poddl.remove(e["podcast_id"], e["guid"])

    def podcast_pass(self) -> int:
        """Les podcasts sortent souvent après l'émission : on repasse sur les enregistrements récents."""
        n = 0
        for r in self.db.q("SELECT * FROM recordings WHERE status='done' AND end>? AND end<? ORDER BY end DESC",
                           (time.time() - 7 * 86400, time.time() - 1800)):
            pc = self.db.get(f"podcut:{r['id']}")
            if pc and pc.get("v") == 2 and (pc.get("cuts") or pc["at"] > r["end"] + 48 * 3600 or time.time() - pc["at"] < 6 * 3600):
                continue  # déjà fait, ou réessai plus tard (le bon épisode n'était peut-être pas encore sorti)
            if not (self.recorder.dir / (r["file_orig"] or r["file"] or "x")).exists():
                continue
            if self.podcast_episodes(r):
                self.ad_process(r["id"], detect=True, cuts=json.loads(r["ads"]) if r["ads"] else [])
                n += 1
        return n

    def ad_cleanup(self) -> None:
        """Originaux effacés après quelques jours ; métadonnées des flux gardées 10 jours."""
        days = float(self.settings().get("ad_keep_days", 7))
        for r in self.db.q("SELECT id, file_orig FROM recordings WHERE file_orig IS NOT NULL AND end<?",
                           (time.time() - days * 86400,)):
            (self.recorder.dir / r["file_orig"]).unlink(missing_ok=True)
            self.db.x("UPDATE recordings SET file_orig=NULL WHERE id=?", (r["id"],))
        self.db.x("DELETE FROM stream_meta WHERE at<?", (time.time() - 10 * 86400,))

    def nightly_backup(self) -> str | None:
        """Copie de la base (radios, réglages, programmations, grilles) chaque nuit, N dernières gardées."""
        folder = self.data / "sauvegardes"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"onderra-nuit-{time.strftime('%Y%m%d')}.db"
        if path.exists():
            return None
        try:
            with self.db.lock:
                dst = sqlite3.connect(path)
                self.db.conn.backup(dst)
                dst.close()
        except Exception:
            log.exception("sauvegarde de nuit")
            return None
        keep = int(self.settings().get("backup_keep") or 14)
        for old in sorted(folder.glob("onderra-nuit-*.db"))[:-keep]:
            old.unlink(missing_ok=True)
        log.info("sauvegarde de nuit : %s", path.name)
        return path.name

    def notify(self, title: str, message: str) -> bool:
        """Notification via Home Assistant : sur le téléphone (service notify.*) ou dans HA (notification persistante)."""
        s = self.settings()
        if not s.get("ha_url") or not s.get("ha_token"):
            return False
        import httpx
        svc = (s.get("ha_notify") or "").strip().removeprefix("notify.")
        url = s["ha_url"].rstrip("/") + (f"/api/services/notify/{svc}" if svc else "/api/services/persistent_notification/create")
        try:
            r = httpx.post(url, json={"title": title, "message": message},
                           headers={"Authorization": f"Bearer {s['ha_token']}"}, timeout=10)
            ok = r.status_code < 300
        except Exception as e:
            log.warning("notification HA : %s", e)
            ok = False
        log.info("notification %s : %s", "envoyée" if ok else "ÉCHEC", title)
        return ok

    def check_sources(self, now: float) -> dict:
        """Teste le flux internet des radios qui ont un enregistrement dans les 26 h : une source bloquée
        (DNS, flux mort) est signalée dans « Programmées » bien avant l'heure."""
        from .multisource import sources_of
        health = {}
        sids = {r["station_id"] for r in self.db.q("SELECT DISTINCT station_id FROM recordings WHERE status='scheduled' "
                                                    "AND start < ?", (now + 26 * 3600,))}
        for sid in sids:
            st = self.db.one("SELECT * FROM stations WHERE id=?", (sid,))
            if not st:
                continue
            srcs = sources_of(st)
            webs = [x["url"] for x in srcs if x["kind"] == "web"]
            errs = [e for e in (sources.probe(u) for u in webs) if e]
            if webs and len(errs) == len(webs) and len(srcs) == len(webs):
                health[sid] = {"at": now, "error": errs[0]}
            elif webs and len(errs) == len(webs):
                health[sid] = {"at": now, "error": None, "note": "internet en panne, l'antenne prendra le relais : " + errs[0]}
            else:
                health[sid] = {"at": now, "error": None}
        old = self.db.get("source_health", {}) or {}
        for sid, h in health.items():
            prev = old.get(sid) or {}
            if h.get("error") and (not prev.get("error") or now - prev.get("notified", 0) > 12 * 3600):
                nxt = self.db.one("SELECT title, start FROM recordings WHERE station_id=? AND status='scheduled' ORDER BY start LIMIT 1", (sid,))
                st = self.db.one("SELECT name FROM stations WHERE id=?", (sid,))
                if nxt and self.notify("Onderra : source en panne",
                                       f"{st['name'] if st else sid} ne répond pas ({h['error']}). Prochain enregistrement : "
                                       f"« {nxt['title']} » à {time.strftime('%d/%m %H:%M', time.localtime(nxt['start']))}."):
                    h["notified"] = now
            elif h.get("error"):
                h["notified"] = prev.get("notified", 0)
        self.db.set("source_health", health)
        return health

    def not_tracks(self, sid: str, now: float) -> list[str]:
        """Textes qui ne sont pas des morceaux : nom de la radio, émission en cours (pas de pochette pour eux)."""
        st = self.db.one("SELECT name FROM stations WHERE id=?", (sid,))
        cur = self.db.one("SELECT title, subtitle, hosts FROM guide WHERE station_id=? AND start<=? AND end>? LIMIT 1", (sid, now, now))
        out = [st["name"]] if st else []
        if cur:
            out += [cur["title"], cur["subtitle"], *artwork.host_names(cur["hosts"])]
        return [x for x in out if x]

    def shutdown(self) -> None:
        self._stop.set()
        self.recorder.shutdown()
        self.tuners.shutdown()

    def _background(self) -> None:
        last_guide = last_pod = last_logo = last_health = last_sync = last_plex = 0.0
        last_podcut = time.time() - 3000  # première comparaison 10 min après le démarrage
        last_backup_day = ""
        last_icy: dict[str, float] = {}
        last_try: dict[str, float] = {}
        last_rf: dict[str, float] = {}
        rf_fail: dict[str, int] = {}
        while not self._stop.is_set():
            now = time.time()
            try:
                full = now - last_guide > 3 * 3600
                if full:
                    last_guide = now
                for st in self.db.q("SELECT * FROM stations WHERE favorite=1"):
                    # toutes les 3 h ; plus tôt (toutes les 30 min) pour une radio qui n'a encore rien d'à venir
                    empty = not self.db.one("SELECT 1 FROM guide WHERE station_id=? AND end>? LIMIT 1", (st["id"], now))
                    if full or (empty and now - last_try.get(st["id"], 0) > 1800):
                        last_try[st["id"]] = now
                        with self._act("guide", f"Lecture de la grille : {st['name']}") as a:
                            res = sources.refresh_guide_status(self.db, st, self.settings())
                            a.result = f"{res} émissions" if isinstance(res, int) else str(res)
                        if isinstance(res, str):
                            log.warning("grille %s : %s", st["name"], res)
                # les autres radios (liste générale, clé DAB+/FM) : grille cherchée une fois par jour, 3 à la fois
                n_other = 0
                for st in self.db.q("SELECT * FROM stations WHERE favorite=0"):
                    if n_other >= 3 or sdr.unnamed(st.get("name")):
                        continue
                    if now - last_try.get(st["id"], 0) < 86400:
                        continue
                    if self.db.one("SELECT 1 FROM guide WHERE station_id=? AND end>? LIMIT 1", (st["id"], now)):
                        continue
                    last_try[st["id"]] = now
                    n_other += 1
                    with self._act("guide", f"Recherche d'une grille : {st['name']}") as a:
                        res = sources.refresh_guide_status(self.db, st, self.settings())
                        a.result = f"{res} émissions" if isinstance(res, int) else str(res)
                if now - last_logo > 600:
                    last_logo = now
                    with self._act("art", "Logos, visuels d'émissions, photos d'animateurs"):
                        artwork.fill_station_logos(self.db)
                        artwork.fill_guide_images(self.db)
                        artwork.fill_host_photos(self.db)
                        artwork.clean_shared_images(self.db)
                        artwork.cache_logos(self.db, self.data / "images")
                day = time.strftime("%Y%m%d")
                if day != last_backup_day and time.localtime().tm_hour >= 4:
                    last_backup_day = day
                    self.ad_cleanup()
                    with self._act("backup", "Sauvegarde de nuit de la base") as a:
                        a.result = self.nightly_backup() or "déjà faite"
                if now - last_sync > 300 and getattr(self, "sync_sources", None):
                    last_sync = now
                    with self._act("sync", "Synchro des flux (même nom, DAB+/FM)") as a:
                        r = self.sync_sources() or {}
                        a.result = ", ".join(f"{len(v)} {k}" for k, v in r.items() if isinstance(v, list) and v) or "rien à changer"
                if now - last_health > 1800:  # avant les enregistrements : la source répond-elle ?
                    last_health = now
                    with self._act("health", "Test des flux des prochains enregistrements") as a:
                        h = self.check_sources(now)
                        bad = [k for k, v in h.items() if v.get("error")]
                        a.result = f"{len(bad)} en panne" if bad else f"{len(h)} radio(s) OK"
                if now - last_pod > 2 * 3600:
                    last_pod = now
                    with self._act("podcasts", "Mise à jour des podcasts"):
                        for p in self.db.q("SELECT id FROM podcasts"):
                            sources.refresh_podcast(self.db, p["id"])
                        self.poddl.auto()
                if now - last_podcut > 3600 and self.settings().get("ad_cut", True) and not getattr(self, "_podcut_busy", False):
                    last_podcut = now

                    def _pc():
                        self._podcut_busy = True
                        try:
                            with self._act("podcut", "Coupe-pub : comparaison avec les podcasts") as a:
                                a.result = f"{self.podcast_pass()} enregistrement(s) comparé(s)"
                        finally:
                            self._podcut_busy = False
                    threading.Thread(target=_pc, name="podcut", daemon=True).start()
                if now - last_plex > 600 and (self.settings().get("plex_library") or self.db.get(plex.MANIFEST)):
                    last_plex = now
                    with self._act("plex", "Dossier pour Plex") as a:
                        r = plex.sync_library(self)
                        a.result = f"{r['files']} fichiers, {r['added']} ajoutés, {r['removed']} retirés"
                # Radio France : émission précédente / en cours / suivante, sans clé (toutes les 60 s)
                for st in self.db.q("SELECT id, guide_ref FROM stations WHERE guide_provider='radiofrance' "
                                    "AND guide_ref IS NOT NULL AND favorite=1"):
                    sid = st["id"]
                    wait = 60 if rf_fail.get(sid, 0) < 3 else 1800
                    if now - last_rf.get(sid, 0) < wait:
                        continue
                    last_rf[sid] = now
                    try:
                        raw = rflive.fetch_raw(st["guide_ref"])
                        live = rflive.parse(raw) if raw else {}
                    except Exception as e:
                        log.warning("direct Radio France %s : %s", sid, e)
                        live = {}
                    if not live:
                        rf_fail[sid] = rf_fail.get(sid, 0) + 1
                        continue
                    rf_fail[sid] = 0
                    rflive.store(self.db, sid, live)
                    tr = (live.get("now") or {}).get("track")
                    if tr:
                        prev = self.db.one("SELECT title FROM nowplaying WHERE station_id=? ORDER BY at DESC LIMIT 1", (sid,))
                        if not prev or prev["title"] != tr["title"]:
                            cover = tr.get("image")
                            artist_img = None
                            if not cover:
                                cover, artist_img = artwork.track_art(tr["title"], avoid=self.not_tracks(sid, now))
                            self.db.x("INSERT OR REPLACE INTO nowplaying(station_id,at,title,image,artist_image) "
                                      "VALUES(?,?,?,?,?)", (sid, now, tr["title"], cover, artist_img))
                # DAB+ : texte défilant (DLS) du récepteur comme titre en cours
                dab_tuners = {sid: dab.parse(t.url) for sid, t in self.tuners.tuners.items() if t.running() and dab.is_dab(t.url)}
                if dab_tuners and now - last_icy.get("_dab", 0) > 30:
                    last_icy["_dab"] = now
                    try:
                        svc = {s["sid"]: s for s in dab.services(dab.mux(tuner.dab_base()), "")}
                    except Exception:
                        svc = {}
                    for sid, p in dab_tuners.items():
                        title = (svc.get(p[1]) or {}).get("dls") if p else None
                        img = self.fetch_slide(sid, p[1]) if p else None
                        prev = self.db.one("SELECT title, at, image FROM nowplaying WHERE station_id=? ORDER BY at DESC LIMIT 1", (sid,))
                        if title and (not prev or prev["title"] != title):
                            self.db.x("INSERT OR REPLACE INTO nowplaying(station_id,at,title,image) VALUES(?,?,?,?)", (sid, now, title, img))
                        elif img and prev and prev["image"] != img:
                            self.db.x("UPDATE nowplaying SET image=? WHERE station_id=? AND at=?", (img, sid, prev["at"]))
                # FM : RadioText (sinon nom de la station) lu par redsea
                for sid, t in list(self.tuners.tuners.items()):
                    if sdr.is_fm(t.url) and t.running() and now - last_icy.get(sid, 0) > 20:
                        last_icy[sid] = now
                        info = sdr.rds(sid)
                        if info.get("name"):  # station ajoutée sans nom : on prend celui du RDS
                            st = self.db.one("SELECT name FROM stations WHERE id=?", (sid,))
                            if st and sdr.unnamed(st["name"]):
                                self.db.x("UPDATE stations SET name=? WHERE id=?", (info["name"].title() if info["name"].isupper() and len(info["name"]) > 4 else info["name"], sid))
                                log.info("station %s renommée « %s » (RDS)", sid, info["name"])
                        title = info.get("rt")
                        if title:
                            prev = self.db.one("SELECT title FROM nowplaying WHERE station_id=? ORDER BY at DESC LIMIT 1", (sid,))
                            if not prev or prev["title"] != title:
                                cover, artist_img = artwork.track_art(title, avoid=self.not_tracks(sid, now))
                                self.db.x("INSERT OR REPLACE INTO nowplaying(station_id,at,title,image,artist_image) "
                                          "VALUES(?,?,?,?,?)", (sid, now, title, cover, artist_img))
                for sid, t in list(self.tuners.tuners.items()):
                    if sdr.is_sdr(t.url):
                        continue
                    if t.running() and now - last_icy.get(sid, 0) > 45:
                        last_icy[sid] = now
                        title = sources.icy_title(t.url)
                        if title:
                            prev = self.db.one("SELECT title FROM nowplaying WHERE station_id=? "
                                               "ORDER BY at DESC LIMIT 1", (sid,))
                            if not prev or prev["title"] != title:
                                cover, artist_img = artwork.track_art(title, avoid=self.not_tracks(sid, now))
                                self.db.x("INSERT OR REPLACE INTO nowplaying(station_id,at,title,image,artist_image) "
                                          "VALUES(?,?,?,?,?)", (sid, now, title, cover, artist_img))
                self.db.x("DELETE FROM nowplaying WHERE at < ?", (now - 2 * 86400,))
                self.db.x("DELETE FROM guide WHERE end < ?", (now - 8 * 86400,))  # vue Semaine complète
            except Exception:
                log.exception("tâche de fond")
            self._stop.wait(10)


def create_app(data: Path | None = None, background: bool = True) -> FastAPI:
    core = App(data or DATA)

    @asynccontextmanager
    async def lifespan(_):
        if background:
            core.start()
        yield
        core.shutdown()

    app = FastAPI(title=APP_NAME, version=__version__, lifespan=lifespan)
    app.state.core = core
    app.add_middleware(GZipMiddleware, minimum_size=800)
    db = core.db

    def station_or_404(sid: str) -> dict:
        st = db.one("SELECT * FROM stations WHERE id=?", (sid,))
        if not st:
            raise HTTPException(404, "station inconnue")
        return st

    # ------------------------------------------------------------ état
    @app.get("/api/state")
    def state():
        s = dict(core.settings())
        s["radiofrance_token"] = bool(s.get("radiofrance_token"))
        s["podcastindex_secret"] = bool(s.get("podcastindex_secret"))
        s["ha_token"] = bool(s.get("ha_token"))
        return {"name": APP_NAME, "version": __version__, "settings": s, "admin_password": bool(db.get("admin_pw")),
                "feed_token": db.get("feed_token"), "time": time.time()}

    @app.put("/api/settings")
    def put_settings(request: Request, patch: dict = Body(...)):
        require_admin(request)
        for secret in ("radiofrance_token", "ha_token", "podcastindex_secret"):
            if patch.get(secret) is True:
                patch.pop(secret)
        s = dict(core.save_settings(patch))
        s["radiofrance_token"] = bool(s.get("radiofrance_token"))
        s["podcastindex_secret"] = bool(s.get("podcastindex_secret"))
        s["ha_token"] = bool(s.get("ha_token"))
        return s

    @app.get("/api/storage")
    def storage():
        def size(p: Path) -> int:
            return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0
        du = shutil.disk_usage(core.data)
        return {"podcasts": core.poddl.size(), "buffer": size(core.buffer_dir), "buffer_in_ram": core.buffer_dir != core.data / "buffer", "recordings": size(core.data / "recordings"),
                "free": du.free, "total": du.total}

    # ------------------------------------------------------------ annuaire
    def provider_of(url: str) -> str:
        """Fournisseur d'un flux internet, lisible (« Radio France », « Infomaniak »…)."""
        import re as _re
        host = _re.sub(r"^https?://", "", url or "").split("/")[0].split(":")[0].lower()
        known = {"radiofrance": "Radio France", "streamtheworld": "StreamTheWorld", "infomaniak": "Infomaniak",
                 "creacast": "Creacast", "rtl.fr": "RTL", "lagardere": "Lagardère", "europe1": "Europe 1",
                 "nrjaudio": "NRJ", "ice.rfm": "RFM", "radioking": "RadioKing", "zeno": "Zeno.fm", "radio.co": "Radio.co",
                 "bfmtv": "BFM", "rmc": "RMC", "streamakaci": "Streamakaci", "ouifm": "OÜI FM", "skyrock": "Skyrock",
                 "listenradio": "Listen Radio", "shoutcast": "SHOUTcast", "icecast": "Icecast"}
        for k, v in known.items():
            if k in host:
                return v
        parts = [p for p in host.split(".") if p not in ("www", "stream", "streaming", "live", "ice", "icecast", "radio")]
        return (parts[-2] if len(parts) >= 2 else (parts[0] if parts else host)).capitalize() or "?"

    @app.get("/api/directory")
    def directory(q: str = "", country: str = "", tag: str = "", kind: str = ""):
        owned = multisource.all_urls(db)
        favs = {r["id"] for r in db.q("SELECT id FROM stations WHERE favorite=1")}
        arts = {r["id"]: r["art"] for r in db.q("SELECT id, COALESCE(NULLIF(logo_custom,''), NULLIF(logo_file,''), NULLIF(logo,''), "
                                                  "NULLIF(favicon,'')) art FROM stations") if r["art"]}
        out = []
        qn = multisource.compact(q) if q else ""
        if kind in ("", "dab", "fm"):
            # radios captées par la clé (dernière recherche) et sources antenne de vos radios
            seen = set()
            for f in radio_found():
                if kind and f["kind"] != kind:
                    continue
                if qn and qn not in multisource.compact(f["name"]):
                    continue
                sid = owned.get(f["url"]) or (f"dab-{f['channel']}-{f['sid'].replace('0x', '')}" if f["kind"] == "dab"
                                               else f"fm-{f['sid'].replace('.', '-')}")
                seen.add(f["url"])
                out.append({"id": sid, "name": f["name"], "url": f["url"], "kind": f["kind"], "favorite": f["added"] and sid in favs,
                            "provider": (f"DAB+ {f.get('ensemble') or ''} · canal {f['channel']}" if f["kind"] == "dab" else f"FM {f['freq']:.1f} MHz"),
                            "favicon": arts.get(sid, ""), "country": "FR", "codec": "", "bitrate": 0, "tags": ""})
            for st in db.q("SELECT * FROM stations WHERE favorite=1"):
                for src in multisource.sources_of(st):
                    if src["kind"] == "web" or src["url"] in seen or (kind and src["kind"] != kind):
                        continue
                    if qn and qn not in multisource.compact(st["name"]):
                        continue
                    seen.add(src["url"])
                    out.append({"id": st["id"], "name": st["name"], "url": src["url"], "kind": src["kind"], "favorite": True,
                                "provider": src["label"], "favicon": st.get("logo_custom") or st.get("logo_file") or st.get("logo") or st.get("favicon") or "", "country": "FR",
                                "codec": "", "bitrate": 0, "tags": ""})
        if kind in ("", "web"):
            try:
                rows = sources.directory_search(q, country, tag)
            except Exception as e:
                if not out:
                    raise HTTPException(502, str(e))
                rows = []
            fav_rows = db.q("SELECT id, name FROM stations WHERE favorite=1")
            for r in rows:
                if r["url"] in owned and arts.get(owned[r["url"]]):
                    r["favicon"] = arts[owned[r["url"]]]  # même image que la fiche de la radio
                r["kind"] = "web"
                r["provider"] = provider_of(r["url"])
                r["favorite"] = r["id"] in favs or r["url"] in owned
                if not r["favorite"]:
                    twin = next((f for f in fav_rows if multisource.same_radio(f["name"], r["name"])), None)
                    if twin:  # même radio déjà dans vos radios : le flux s'y ajoutera comme autre source
                        r["twin"] = {"id": twin["id"], "name": twin["name"]}
                out.append(r)
        return out

    # ------------------------------------------------------------ stations
    @app.get("/api/stations")
    def stations(all: bool = False, hidden: bool = False):
        where = [] if all else ["favorite=1"]
        if not all and not hidden:
            where.append("COALESCE(hidden,0)=0")
        rows = db.q("SELECT * FROM stations " + ("WHERE " + " AND ".join(where) + " " if where else "") +
                    "ORDER BY favorite DESC, position, name COLLATE NOCASE")
        return [enrich(r) for r in rows]

    def enrich(st: dict) -> dict:
        now = time.time()
        st = dict(st)
        st["buffer"] = core.tuners.status(st["id"])
        st["art"] = st.get("logo_custom") or st.get("logo_file") or st.get("logo") or st.get("favicon") or None
        st["sources"] = multisource.sources_of(st)
        st["source_kind"] = multisource.kind_of(st.get("url"))
        cols = "title, subtitle, start, end, image, description, hosts, url"
        cur = db.one(f"SELECT {cols} FROM guide WHERE station_id=? AND start<=? AND end>? "
                     "ORDER BY start DESC LIMIT 1", (st["id"], now, now))
        st["on_air"] = cur or current_show(st["id"], now)
        ref = st["on_air"]["start"] if st["on_air"] else now
        st["prev_show"] = db.one(f"SELECT {cols} FROM guide WHERE station_id=? AND end<=? AND end>? "
                                 "ORDER BY start DESC LIMIT 1", (st["id"], ref + 60, ref - 6 * 3600))
        nref = st["on_air"]["end"] if st["on_air"] else now
        st["next_show"] = db.one(f"SELECT {cols} FROM guide WHERE station_id=? AND start>=? AND start<? "
                                 "ORDER BY start LIMIT 1", (st["id"], nref - 60, nref + 12 * 3600)) or next_mine(st["id"], nref)
        np = db.one("SELECT title, at, image, artist_image FROM nowplaying WHERE station_id=? ORDER BY at DESC LIMIT 1",
                    (st["id"],))
        st["now_playing"] = np if np and now - np["at"] < 1800 else None
        return st

    def next_mine(sid: str, after: float):
        from .recorder import occurrences
        best = None
        for sh in db.q("SELECT * FROM shows WHERE station_id=?", (sid,)):
            for a, b in occurrences(sh, after - 60, after + 12 * 3600, core.recorder.tz()):
                if a >= after - 60 and (not best or a < best["start"]):
                    best = {"title": sh["title"], "subtitle": None, "start": a, "end": b}
        return best

    def current_show(sid: str, now: float):
        from .recorder import occurrences
        for sh in db.q("SELECT * FROM shows WHERE station_id=?", (sid,)):
            for a, b in occurrences(sh, now, now + 1, core.recorder.tz()):
                if a <= now < b:
                    return {"title": sh["title"], "subtitle": None, "start": a, "end": b}
        return None

    @app.get("/api/onair")
    def onair():
        """« En ce moment » : ce qui passe maintenant sur toutes les radios non masquées, avec le type d'émission."""
        from .themes import station_themes, theme_of
        out = []
        for r in db.q("SELECT * FROM stations WHERE COALESCE(hidden,0)=0 ORDER BY favorite DESC, position, name COLLATE NOCASE"):
            st = enrich(r)
            on = st.get("on_air")
            if not on and not st.get("favorite"):
                continue  # radio sans grille et hors favoris : rien à montrer
            sth = station_themes(st.get("tags"), st.get("name"))
            st["theme"] = theme_of(on["title"], on.get("subtitle"), sth) if on else (sth[0] if sth else None)
            if on and on.get("description") and not st["theme"]:
                st["theme"] = theme_of(on["description"], None, sth)
            out.append(st)
        return out

    @app.post("/api/stations")
    def add_station(st: dict = Body(...)):
        if not st.get("url") or not st.get("name"):
            raise HTTPException(400, "nom et adresse du flux obligatoires")
        sid = st.get("id") or f"custom-{uuid.uuid4().hex[:10]}"
        url = st["url"].strip()
        if not db.one("SELECT 1 FROM stations WHERE id=?", (sid,)) and not st.get("separate"):
            # une seule fiche par radio : même flux déjà connu, ou même radio sous un autre nom de flux
            owner = multisource.all_urls(db).get(url)
            twin = db.one("SELECT * FROM stations WHERE id=?", (owner,)) if owner else \
                multisource.find_twin(db, st["name"], favorites_only=True)
            if twin:
                multisource.add_source(db, twin["id"], {"url": url, "codec": st.get("codec"), "bitrate": st.get("bitrate"),
                                                        "origin": st.get("origin") or ("clé" if multisource.kind_of(url) != "web" else "annuaire")})
                if st.get("favorite", True):
                    db.x("UPDATE stations SET favorite=1 WHERE id=?", (twin["id"],))
                out = enrich(station_or_404(twin["id"]))
                out["merged"] = True
                return out
        rf = sources.guess_radiofrance(st["name"])
        web = None if rf else webgrids.guess(st["name"])
        myt = None if rf or web else mytuner.guess(st["name"])
        pos = (db.one("SELECT MAX(position) m FROM stations")["m"] or 0) + 1
        db.x("""INSERT INTO stations(id,name,url,homepage,favicon,country,tags,codec,bitrate,favorite,position,
                guide_provider,guide_ref,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET favorite=MAX(favorite, excluded.favorite), url=excluded.url""",
             (sid, st["name"].strip(), url, st.get("homepage"), st.get("favicon"), st.get("country"),
              st.get("tags"), st.get("codec"), st.get("bitrate") or 0, 1 if st.get("favorite", True) else 0, pos,
              "radiofrance" if rf else "web" if web else "mytuner" if myt else None, rf or web or myt, time.time()))
        if not sid.startswith(("custom-", "dab-", "fm-")):
            threading.Thread(target=sources.directory_click, args=(sid,), daemon=True).start()
        if background and st.get("favorite", True):  # grille lue tout de suite, sans attendre le passage des 3 h
            threading.Thread(target=sources.refresh_guide_status, args=(db, station_or_404(sid), core.settings()),
                             daemon=True).start()
        if not st.get("no_artwork"):
            threading.Thread(target=artwork.resolve_station_logo, args=(db, station_or_404(sid)), daemon=True).start()
        return enrich(station_or_404(sid))

    @app.patch("/api/stations/{sid}")
    def patch_station(sid: str, request: Request, patch: dict = Body(...)):
        station_or_404(sid)
        if {"guide_provider", "guide_ref", "name", "url", "logo", "favicon"} & set(patch):
            require_admin(request)
        allowed = {"name", "url", "favicon", "logo", "favorite", "position", "always_buffer", "guide_provider", "guide_ref",
                   "hidden", "kbps", "margin_before", "margin_after"}
        for k, v in patch.items():
            if k in {"margin_before", "margin_after"}:
                v = max(0, min(60, int(v or 0)))
            if k == "kbps":
                v = int(v) if v and int(v) in (48, 64, 96, 128, 160, 192) else None
            if k in allowed:
                db.x(f"UPDATE stations SET {k}=? WHERE id=?", (v, sid))
        if {"guide_provider", "guide_ref"} & set(patch):
            res = sources.refresh_guide_status(db, station_or_404(sid), core.settings())
            if isinstance(res, str):
                raise HTTPException(502, f"grille : {res}")
        return enrich(station_or_404(sid))

    @app.post("/api/stations/order")
    def order(ids: list[str] = Body(...)):
        for i, sid in enumerate(ids):
            db.x("UPDATE stations SET position=? WHERE id=?", (i, sid))
        return {"ok": True}

    @app.delete("/api/stations/{sid}")
    def del_station(sid: str):
        if db.one("SELECT 1 FROM recordings WHERE station_id=?", (sid,)):
            db.x("UPDATE stations SET favorite=0, always_buffer=0 WHERE id=?", (sid,))
        else:
            db.x("DELETE FROM stations WHERE id=?", (sid,))
            db.x("DELETE FROM shows WHERE station_id=?", (sid,))
        return {"ok": True}

    # ------------------------------------------------------------ direct + tampon
    # ------------------------------------------------------------ appareils qui écoutent
    # chaque lecteur se signale toutes les 15 s ; on peut couper l'écoute d'un appareil depuis un autre
    listeners: dict[str, dict] = {}
    kicked: dict[str, dict] = {}

    def listener_rows() -> list[dict]:
        t = time.time()
        for cid in [c for c, x in listeners.items() if t - x["seen"] > 75]:
            listeners.pop(cid, None)
        names = {s["id"]: s["name"] for s in db.q("SELECT id, name FROM stations")}
        return [{"client": cid, **{k: v for k, v in x.items() if k != "ip"}, "station_name": names.get(x.get("station_id"))}
                for cid, x in sorted(listeners.items(), key=lambda kv: -kv[1]["since"])]

    @app.post("/api/listen/beat")
    def listen_beat(request: Request, b: dict = Body(...)):
        cid = str(b.get("client") or "")[:40]
        if not cid:
            raise HTTPException(400, "client manquant")
        k = kicked.pop(cid, None)
        if k and time.time() - k["at"] < 600 and (b.get("station_id") or b.get("playing")):
            listeners.pop(cid, None)
            return {"stop": True, "by": k.get("by") or "un autre appareil"}
        if not b.get("playing") and not b.get("station_id"):
            listeners.pop(cid, None)
            return {"stop": False}
        prev = listeners.get(cid) or {}
        same = prev.get("station_id") == b.get("station_id") and prev.get("title") == b.get("title")
        listeners[cid] = {
            "name": str(b.get("name") or "Appareil")[:60], "station_id": b.get("station_id"), "kind": b.get("kind") or "live",
            "title": str(b.get("title") or "")[:120], "playing": bool(b.get("playing")),
            "since": prev.get("since") if same and prev.get("since") else time.time(), "seen": time.time(),
            "ip": request.client.host if request.client else "",
        }
        return {"stop": False}

    # ---- écouter ensemble : un état partagé (quoi, où, lecture/pause) que chaque appareil suit
    together: dict = {}

    @app.get("/api/together")
    def together_get(client: str = "", name: str = ""):
        t = time.time()
        if together and client in together.get("members", []):
            together.setdefault("mseen", {})[client] = t
            if name:
                together.setdefault("names", {})[client] = name[:60]
        if together:  # un appareil qui ne donne plus signe de vie depuis 30 s a quitté le groupe
            ms = together.get("mseen", {})
            together["members"] = [c for c in together.get("members", []) if t - ms.get(c, t) < 30]
            if not together["members"] or t - together.get("seen", 0) > 6 * 3600:
                together.clear()
        g = {k: v for k, v in together.items() if k not in ("mseen", "names")} if together else None
        if g:
            names = together.get("names", {})
            g["members"] = [{"client": c, "name": names.get(c) or (listeners.get(c) or {}).get("name") or "Appareil"} for c in g["members"]]
        return {"now": t, "group": g}

    @app.post("/api/together")
    def together_set(b: dict = Body(...)):
        """Un appareil du groupe a changé quelque chose (radio, position, lecture/pause) : tout le monde suit."""
        cid = str(b.get("client") or "")[:40]
        item = b.get("item")
        if not cid or not isinstance(item, dict) or item.get("kind") not in ("live", "rec", "episode"):
            raise HTTPException(400, "écoute incomplète")
        members = list(dict.fromkeys([*(together.get("members") or []), cid])) if together and not b.get("new") else [cid]
        together.clear()
        at_ = time.time()
        try:  # heure (du serveur) à laquelle l'appareil a lu cette position : évite l'erreur due au trajet réseau
            if b.get("at") and abs(float(b["at"]) - at_) < 2:
                at_ = float(b["at"])
        except (TypeError, ValueError):
            pass
        ms = together.get("mseen", {}) if not b.get("new") else {}
        names = together.get("names", {}) if not b.get("new") else {}
        together.update({"item": item, "pos": float(b.get("pos") or 0), "playing": bool(b.get("playing", True)),
                         "rate": float(b.get("rate") or 1), "t": at_, "by": cid, "seen": time.time(),
                         "rev": int(time.time() * 1000), "members": members,
                         "mseen": {**ms, cid: time.time()}, "names": {**names, cid: str(b.get("name") or "")[:60] or names.get(cid, "")}})
        return together_get()

    @app.post("/api/together/join")
    def together_join(b: dict = Body(...)):
        cid = str(b.get("client") or "")[:40]
        if not together:
            raise HTTPException(404, "aucune écoute commune")
        if b.get("leave"):
            together["members"] = [c for c in together.get("members", []) if c != cid]
            if not together["members"]:
                together.clear()
        else:
            if cid not in together.get("members", []):
                together.setdefault("members", []).append(cid)
            together.setdefault("mseen", {})[cid] = time.time()
            if b.get("name"):
                together.setdefault("names", {})[cid] = str(b["name"])[:60]
        return together_get()

    @app.get("/api/listen")
    def listen_list():
        rows = listener_rows()
        busy = {}
        with core.tuners.lock:
            wants = {sid: dict(w) for sid, w in core.tuners.wants.items()}
            running = {sid: t.started for sid, t in core.tuners.tuners.items() if t.running()}
        names = {s["id"]: (s["name"], s["always_buffer"]) for s in db.q("SELECT id, name, always_buffer FROM stations")}
        t = time.time()
        for sid, since in running.items():
            why = []
            w = wants.get(sid, {})
            if any(k.startswith("rec") and v > t for k, v in w.items()):
                why.append("enregistrement")
            if any(k.startswith("show") and v > t for k, v in w.items()):
                why.append("émission préchargée")
            if w.get("alarm", 0) > t:
                why.append("réveil")
            if names.get(sid, ("", 0))[1]:
                why.append("toujours en mémoire")
            if any(r["station_id"] == sid and r["kind"] == "live" for r in rows):
                why.append("écoute")
            elif w.get("listen", 0) > t:
                why.append(f"écoutée récemment (fermeture dans {int((w['listen'] - t) // 60) + 1} min)")
            busy[sid] = {"station_id": sid, "station_name": names.get(sid, (sid, 0))[0], "since": since, "why": why,
                         "closable": not any(x in why for x in ("enregistrement", "émission préchargée", "réveil", "toujours en mémoire"))}
        return {"listeners": rows, "radios": sorted(busy.values(), key=lambda x: x["station_name"] or "")}

    def release_listen(sid: str | None) -> None:
        """Plus personne n'écoute cette radio : on rend la main au récepteur tout de suite (enregistrements intacts)."""
        if not sid or any(r["station_id"] == sid for r in listener_rows()):
            return
        with core.tuners.lock:
            core.tuners.wants.get(sid, {}).pop("listen", None)
        core.tuners.tick()

    @app.post("/api/listen/{cid}/stop")
    def listen_stop(cid: str, b: dict = Body(default={})):
        x = listeners.pop(cid, None)
        kicked[cid] = {"at": time.time(), "by": str((b or {}).get("by") or "")[:60]}
        if x:
            release_listen(x.get("station_id"))
        return {"ok": True, "was": x and x.get("station_id")}

    @app.post("/api/listen/radios/{sid}/close")
    def listen_close_radio(sid: str):
        """Coupe une radio ouverte pour l'écoute : les appareils qui l'écoutent s'arrêtent, les enregistrements continuent."""
        for cid, x in list(listeners.items()):
            if x.get("station_id") == sid:
                listeners.pop(cid, None)
                kicked[cid] = {"at": time.time(), "by": "la fermeture de la radio"}
        release_listen(sid)
        return {"ok": True, "running": core.tuners.status(sid)["running"]}

    @app.post("/api/stations/{sid}/tune")
    def tune(sid: str):
        station_or_404(sid)
        core.tuners.touch(sid)
        db.x("UPDATE stations SET last_played=? WHERE id=?", (time.time(), sid))
        core.tuners.tick()
        stt = core.tuners.status(sid)
        if stt["error"].startswith("clé radio occupée : recherche"):
            raise HTTPException(409, {"message": stt["error"][0].upper() + stt["error"][1:] +
                                      ". Cette radio n'a pas de flux internet de secours.", "scan": True})
        if stt["error"].startswith("clé radio occupée"):
            # garde-fou : on ne coupe jamais un enregistrement pour écouter ; on dit pourquoi et on propose
            holder = core.tuners.key_holder()
            if holder:
                core.tuners.wants.get(sid, {}).pop("listen", None)
                r = holder["recording"]
                msg = (f"La clé radio enregistre « {r['title']} » ({r['station'] or ''}) sur {holder['what']}"
                       + (f" jusqu'à {time.strftime('%H:%M', time.localtime(r['end']))}" if r else "")
                       + ". Cette radio n'a pas de flux internet de secours.")
                raise HTTPException(409, {"message": msg, "busy": holder})
        return stt

    @app.get("/api/activity")
    def activity():
        """Ce qu'Onderra fait en ce moment (panneau « Activité ») et ce qu'il a fait récemment."""
        now = time.time()
        names = {s["id"]: s["name"] for s in db.q("SELECT id, name FROM stations")}
        run = []
        for r in db.q("SELECT * FROM recordings WHERE status IN ('recording','exporting') ORDER BY start"):
            pct = max(0, min(100, round((now - r["start"]) / max(1, r["end"] - r["start"]) * 100)))
            run.append({"kind": "rec", "label": f"Enregistrement : {r['title']}", "detail": f"{names.get(r['station_id'], '?')} · "
                        + ("finalisation du fichier" if r["status"] == "exporting" else f"jusqu'à {time.strftime('%H:%M', time.localtime(r['end']))}")
                        + (f" · ⚠ {r['error']}" if r.get("error") else ""), "progress": None if r["status"] == "exporting" else pct})
        if scan_all_state["running"]:
            run.append({"kind": "scan", "label": "Tout scanner", "detail": scan_all_state.get("step", "")})
        if dab.scan_state["running"]:
            sc = dab.scan_state
            run.append({"kind": "scan", "label": "Recherche DAB+", "detail": f"canal {sc.get('channel') or '?'}",
                        "progress": round(sc["done"] / sc["total"] * 100) if sc.get("total") else None})
        if sdr.fm_scan_state["running"]:
            fm = sdr.fm_scan_state
            run.append({"kind": "scan", "label": "Recherche FM", "detail": fm.get("step", ""),
                        "progress": round(fm["done"] / fm["total"] * 100) if fm.get("total") else None})
        if linkdir.state["running"]:
            run.append({"kind": "link", "label": "Rattachement à l'annuaire", "detail": f"{linkdir.state['done']}/{linkdir.state['total']}",
                        "progress": round(linkdir.state["done"] / linkdir.state["total"] * 100) if linkdir.state["total"] else None})
        for e in db.q("SELECT e.title, e.dl, p.title pt FROM episodes e JOIN podcasts p ON p.id=e.podcast_id WHERE e.dl IN ('queued','downloading')"):
            run.append({"kind": "dl", "label": f"Podcast : {e['title']}", "detail": f"{e['pt']} · " + ("téléchargement" if e["dl"] == "downloading" else "en attente")})
        for key, label in list(core.doing.items()):
            run.append({"kind": "bg", "label": label, "detail": ""})
        tuners = []
        for sid, t in list(core.tuners.tuners.items()):
            stt = core.tuners.status(sid)
            tuners.append({"name": names.get(sid, sid), "source": multisource.kind_of(t.url), "running": t.running(),
                           "error": stt.get("error") or None, "note": core.tuners.notes.get(sid)})
        nxt = db.one("SELECT r.title, r.start, s.name FROM recordings r LEFT JOIN stations s ON s.id=r.station_id "
                     "WHERE r.status='scheduled' AND r.start>? ORDER BY r.start LIMIT 1", (now,))
        failed = db.q("SELECT title, start, error FROM recordings WHERE status='failed' AND start>? ORDER BY start DESC", (now - 2 * 86400,))
        health = db.get("source_health", {}) or {}
        return {"running": run, "tuners": tuners, "recent": core.history[::-1][:25], "next": nxt,
                "failed": failed, "sources_down": [{"name": names.get(k, k), "error": v["error"]} for k, v in health.items() if v.get("error")]}

    @app.post("/api/notify/test")
    def notify_test(request: Request):
        require_admin(request)
        return {"ok": core.notify("Onderra", "Test : les alertes d'enregistrement arriveront ici.")}

    @app.post("/api/recordings/{rid}/retry")
    def retry_recording(rid: int):
        """Refait le fichier d'un enregistrement en échec avec ce qui a été gardé (morceaux dans /data, tampon)."""
        r = db.one("SELECT * FROM recordings WHERE id=?", (rid,))
        if not r:
            raise HTTPException(404)
        if r["status"] != "failed":
            raise HTTPException(409, "cet enregistrement n'est pas en échec")
        return core.recorder.export(rid)

    @app.post("/api/recordings/{rid}/stop")
    def stop_recording(rid: int):
        """Arrête un enregistrement maintenant (ce qui est déjà reçu est gardé) ou annule s'il n'a pas commencé."""
        r = db.one("SELECT * FROM recordings WHERE id=?", (rid,))
        if not r:
            raise HTTPException(404)
        now = time.time()
        with core.tuners.lock:
            core.tuners.wants.get(r["station_id"], {}).pop(f"rec{rid}", None)
            if r["status"] in ("scheduled", "recording") and r["start"] < now:
                db.x("UPDATE recordings SET end=?, status='recording' WHERE id=?", (now, rid))
                return {"ok": True, "stopped": True}
            if r["status"] == "scheduled":
                core.recorder.delete(rid)
                return {"ok": True, "cancelled": True}
        return {"ok": True}

    @app.get("/api/stations/{sid}/buffer")
    def buffer(sid: str):
        station_or_404(sid)
        return core.tuners.status(sid)

    @app.get("/api/stations/{sid}/live.m3u8")
    def live(sid: str, at: float | None = None):
        station_or_404(sid)
        core.tuners.touch(sid)
        pl = core.tuners.playlist(sid, at=at)
        if pl is None:
            raise HTTPException(425, "tampon en préparation")
        return Response(pl, media_type="application/vnd.apple.mpegurl",
                        headers={"Cache-Control": "no-cache"})

    @app.get("/api/stations/{sid}/seg/{seq}.ts")
    def segment(sid: str, seq: int):
        row = db.one("SELECT file FROM segments WHERE station_id=? AND seq=?", (sid, seq))
        if not row:
            raise HTTPException(404)
        path = core.tuners.root / row["file"]
        if not path.exists():
            raise HTTPException(404)
        return FileResponse(path, media_type="video/mp2t",
                            headers={"Cache-Control": "public, max-age=86400, immutable"})

    @app.get("/api/stations/{sid}/history")
    def history(sid: str, since: float = 0):
        """Titres diffusés (ICY) et émissions, pour la frise du tampon."""
        return {"tracks": db.q("SELECT at, title, image, artist_image FROM nowplaying WHERE station_id=? AND at>=? ORDER BY at",
                               (sid, since)),
                "shows": db.q("SELECT start, end, title, subtitle, image, description, hosts FROM guide WHERE station_id=? AND end>=? ORDER BY start",
                              (sid, since))}

    # ------------------------------------------------------------ grilles
    guide_asked: dict[str, float] = {}

    @app.get("/api/guide")
    def guide(day: str | None = None, station: str | None = None, days: int = 1, stations: str | None = None):
        """Grille de un ou plusieurs jours (31 max), pour une sélection de radios favorites."""
        import datetime as dt
        from .themes import station_themes, theme_of
        tz = core.recorder.tz()
        d = dt.date.fromisoformat(day) if day else dt.datetime.now(tz).date()
        days = max(1, min(31, int(days)))
        a = dt.datetime(d.year, d.month, d.day, tzinfo=tz).timestamp()
        e = d + dt.timedelta(days=days)
        b = dt.datetime(e.year, e.month, e.day, tzinfo=tz).timestamp()
        if station:
            sts = [station_or_404(station)]
        else:
            sts = db.q("SELECT * FROM stations WHERE favorite=1 ORDER BY position, name")
            if stations:
                keep = set(stations.split(","))
                sts = [x for x in sts if x["id"] in keep]
        # une radio sans grille connue (radio de la clé, pas en favori…) : on la cherche à la demande
        if background:
            for st in sts:
                if not db.one("SELECT 1 FROM guide WHERE station_id=? AND end>? LIMIT 1", (st["id"], time.time())):
                    last = guide_asked.get(st["id"], 0)
                    if time.time() - last > 6 * 3600:
                        guide_asked[st["id"]] = time.time()
                        threading.Thread(target=sources.refresh_guide_status, args=(db, st, core.settings()), daemon=True).start()
        from .recorder import occurrences
        out = []
        for st in sts:
            sth = station_themes(st.get("tags"), st.get("name"))
            items = [dict(x, kind="guide") for x in db.q(
                "SELECT start,end,title,subtitle,url,image,description,hosts FROM guide WHERE station_id=? AND end>? AND start<? ORDER BY start",
                (st["id"], a, b))]
            for sh in db.q("SELECT * FROM shows WHERE station_id=?", (st["id"],)):
                for s0, e0 in occurrences(sh, a, b, tz):
                    items.append({"start": s0, "end": e0, "title": sh["title"], "subtitle": None, "kind": "mine",
                                  "show_id": sh["id"], "favorite": sh["favorite"], "record": sh["record"]})
            for it in items:
                it["theme"] = theme_of(it["title"], it.get("subtitle"), sth)
            items.sort(key=lambda x: x["start"])
            out.append({"station": {**{k: st[k] for k in ("id", "name", "favicon", "guide_provider")},
                                    "art": st.get("logo_custom") or st.get("logo_file") or st.get("logo") or st.get("favicon"), "themes": sth},
                        "items": items})
        return {"day": d.isoformat(), "days": days, "start": a, "end": b, "stations": out}

    @app.post("/api/guide/refresh")
    def guide_refresh():
        res = {}
        for st in db.q("SELECT * FROM stations WHERE favorite=1"):
            res[st["name"]] = sources.refresh_guide_status(db, st, core.settings())
        return res

    # ------------------------------------------------------------ émissions (grille perso)
    @app.get("/api/shows")
    def shows():
        return db.q("SELECT s.*, st.name station_name FROM shows s JOIN stations st ON st.id=s.station_id "
                    "ORDER BY s.start")

    @app.post("/api/shows")
    def add_show(sh: dict = Body(...)):
        station_or_404(sh["station_id"])
        validate_show(sh)
        sid = db.x("INSERT INTO shows(station_id,title,days,start,duration,favorite,record,keep,created) "
                   "VALUES(?,?,?,?,?,?,?,?,?)",
                   (sh["station_id"], sh["title"], sh["days"], sh["start"], int(sh["duration"]),
                    1 if sh.get("favorite", True) else 0, 1 if sh.get("record") else 0,
                    int(sh.get("keep") or 10), time.time()))
        core.recorder.tick()
        return db.one("SELECT * FROM shows WHERE id=?", (sid,))

    @app.patch("/api/shows/{show_id}")
    def patch_show(show_id: int, patch: dict = Body(...)):
        cur = db.one("SELECT * FROM shows WHERE id=?", (show_id,))
        if not cur:
            raise HTTPException(404)
        cur.update({k: v for k, v in patch.items() if k in
                    {"title", "days", "start", "duration", "favorite", "record", "keep"}})
        validate_show(cur)
        db.x("UPDATE shows SET title=?,days=?,start=?,duration=?,favorite=?,record=?,keep=? WHERE id=?",
             (cur["title"], cur["days"], cur["start"], int(cur["duration"]), int(bool(cur["favorite"])),
              int(bool(cur["record"])), int(cur["keep"]), show_id))
        if not cur["record"]:
            db.x("DELETE FROM recordings WHERE show_id=? AND status='scheduled'", (show_id,))
        core.recorder.tick()
        return cur

    @app.delete("/api/shows/{show_id}")
    def del_show(show_id: int):
        db.x("DELETE FROM recordings WHERE show_id=? AND status='scheduled'", (show_id,))
        db.x("DELETE FROM shows WHERE id=?", (show_id,))
        return {"ok": True}

    def validate_show(sh: dict) -> None:
        import re
        if not sh.get("title") or not re.fullmatch(r"[0-6]{1,7}", str(sh.get("days", ""))) \
                or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(sh.get("start", ""))) \
                or not 1 <= int(sh.get("duration") or 0) <= 24 * 60:
            raise HTTPException(400, "émission incomplète (titre, jours, heure HH:MM, durée en minutes)")

    # ------------------------------------------------------------ administration
    def admin_ok(request: Request) -> bool:
        if not db.get("admin_pw"):
            return True
        tok = request.headers.get("x-onderra-admin") or ""
        sessions = db.get("admin_sessions", {}) or {}
        return bool(tok) and sessions.get(tok, 0) > time.time()

    def require_admin(request: Request) -> None:
        if not admin_ok(request):
            raise HTTPException(401, "mot de passe administrateur demandé")

    def hash_pw(pw: str, salt: bytes | None = None) -> dict:
        import hashlib
        salt = salt or os.urandom(16)
        return {"salt": salt.hex(), "hash": hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000).hex()}

    def check_pw(pw: str) -> bool:
        import hmac
        stored = db.get("admin_pw")
        if not stored:
            return True
        return hmac.compare_digest(hash_pw(pw, bytes.fromhex(stored["salt"]))["hash"], stored["hash"])

    def new_session() -> str:
        tok = secrets.token_urlsafe(24)
        now = time.time()
        sessions = {k: v for k, v in (db.get("admin_sessions", {}) or {}).items() if v > now}
        sessions[tok] = now + 30 * 86400
        db.set("admin_sessions", sessions)
        return tok

    @app.get("/api/admin/status")
    def admin_status(request: Request):
        return {"password": bool(db.get("admin_pw")), "ok": admin_ok(request)}

    @app.post("/api/admin/login")
    def admin_login(body: dict = Body(...)):
        if not db.get("admin_pw"):
            return {"token": ""}
        if not check_pw(str(body.get("password") or "")):
            time.sleep(1.5)
            raise HTTPException(403, "mot de passe incorrect")
        return {"token": new_session()}

    @app.post("/api/admin/logout")
    def admin_logout(request: Request):
        tok = request.headers.get("x-onderra-admin") or ""
        sessions = db.get("admin_sessions", {}) or {}
        sessions.pop(tok, None)
        db.set("admin_sessions", sessions)
        return {"ok": True}

    @app.put("/api/admin/password")
    def admin_password(request: Request, body: dict = Body(...)):
        """Pose, change ou retire (mot de passe vide) le mot de passe administrateur."""
        require_admin(request)
        new = str(body.get("password") or "")
        if not new:
            db.x("DELETE FROM kv WHERE k IN ('admin_pw','admin_sessions')")
            return {"password": False, "token": ""}
        if len(new) < 4:
            raise HTTPException(400, "4 caractères minimum")
        db.set("admin_pw", hash_pw(new))
        db.set("admin_sessions", {})
        return {"password": True, "token": new_session()}

    def guide_info(st: dict) -> dict:
        now = time.time()
        nxt = db.one("SELECT COUNT(*) n, MAX(end) last FROM guide WHERE station_id=? AND end>?", (st["id"], now))
        return {"id": st["id"], "name": st["name"], "art": st.get("logo_custom") or st.get("logo_file") or st.get("logo") or st.get("favicon"),
                "homepage": st.get("homepage"), "provider": st.get("guide_provider"), "ref": st.get("guide_ref"),
                "scraper": db.get(f"scraper:{st['id']}"), "status": db.get(f"guide_status:{st['id']}"),
                "upcoming": nxt["n"], "until": nxt["last"],
                "tunein": db.get(f"tunein:{st['id']}")}

    @app.get("/api/admin/guides")
    def admin_guides(request: Request):
        require_admin(request)
        rows = db.q("SELECT * FROM stations WHERE favorite=1 ORDER BY position, name COLLATE NOCASE")
        return {"stations": [guide_info(r) for r in rows],
                "web": sorted(set(webgrids.KNOWN.values())), "radiofrance": sorted(webgrids.RF_SLUGS)}

    @app.put("/api/admin/stations/{sid}/guide")
    def admin_set_guide(sid: str, request: Request, body: dict = Body(...)):
        """Choisit la source de grille d'une radio (et règle son lecteur sur mesure), puis la relit."""
        from . import scraper
        require_admin(request)
        st = station_or_404(sid)
        prov = body.get("provider") or None
        if prov not in (None, "radiofrance", "web", "tunein", "mytuner", "spi", "scraper", "none"):
            raise HTTPException(400, "source inconnue")
        ref = (body.get("ref") or "").strip() or None
        if prov == "scraper":
            try:
                db.set(f"scraper:{sid}", scraper.clean(body.get("scraper")))
            except scraper.ScraperError as e:
                raise HTTPException(400, str(e))
        if prov in ("radiofrance", "web", "spi", "mytuner") and not ref:
            raise HTTPException(400, "référence manquante pour cette source")
        if prov == "tunein" and ref:
            db.set(f"tunein:{sid}", ref)
        elif prov in (None, "tunein") and body.get("tunein_reset"):
            db.x("DELETE FROM kv WHERE k=?", (f"tunein:{sid}",))
        db.x("UPDATE stations SET guide_provider=?, guide_ref=? WHERE id=?",
             (prov, ref if prov not in ("tunein", "scraper", "none", None) else None, sid))
        if prov == "none":
            db.x("DELETE FROM guide WHERE station_id=? AND source!='rflive'", (sid,))
        st = station_or_404(sid)
        sources.refresh_guide_status(db, st, core.settings())
        return guide_info(st)

    @app.post("/api/admin/stations/{sid}/refresh")
    def admin_refresh(sid: str, request: Request):
        require_admin(request)
        st = station_or_404(sid)
        sources.refresh_guide_status(db, st, core.settings())
        return guide_info(st)

    @app.post("/api/admin/scraper/test")
    def admin_scraper_test(request: Request, cfg: dict = Body(...)):
        """Essaie un lecteur sur mesure sans l'enregistrer : renvoie les créneaux trouvés (pas la page)."""
        from zoneinfo import ZoneInfo

        from . import scraper
        require_admin(request)
        try:
            res = scraper.run(cfg, ZoneInfo(core.settings().get("timezone") or "Europe/Paris"))
        except scraper.ScraperError as e:
            raise HTTPException(400, str(e))
        items = res["items"]
        return {"count": len(items), "pages": res["pages"],
                "items": [{k: i.get(k) for k in ("start", "end", "title", "subtitle", "hosts")} for i in items[:60]]}

    # ------------------------------------------------------------ tuner DAB+
    @app.get("/api/stations/{sid}/slide")
    def station_slide(sid: str):
        sl = core.slides.get(sid)
        if not sl:
            raise HTTPException(404, "pas d'image DAB+ pour cette radio")
        return Response(sl[1], media_type=sl[2], headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/api/stations/{sid}/details")
    def station_details(sid: str, at: float | None = None):
        """Émission, présentateurs, invités et morceau du moment (grille, page de l'émission, Wikipédia)."""
        st = station_or_404(sid)
        at = at or time.time()
        entry = db.one("SELECT title, subtitle, start, end, url, image, description, hosts FROM guide WHERE station_id=? "
                       "AND start<=? AND end>? ORDER BY start DESC LIMIT 1", (sid, at, at))
        shared = bool(entry and entry["url"] and (db.one("SELECT COUNT(DISTINCT title) n FROM guide WHERE station_id=? AND url=?",
                                                          (sid, entry["url"]))["n"] > 1))
        tr = db.one("SELECT at, title, image FROM nowplaying WHERE station_id=? AND at<=? ORDER BY at DESC LIMIT 1", (sid, at + 10))
        if tr and at - tr["at"] > 900:
            tr = None
        return {"at": at, **details.collect(db, st, entry, tr, shared, core.not_tracks(sid, at))}

    @app.get("/api/images/{name}")
    def image_file(name: str):
        if not artwork.IMG_NAME.match(name):
            raise HTTPException(404, "image inconnue")
        path = core.data / "images" / name
        if not path.is_file():
            raise HTTPException(404, "image inconnue")
        return FileResponse(path, headers={"Cache-Control": "public, max-age=2592000, immutable",
                                           "X-Content-Type-Options": "nosniff"})

    @app.post("/api/stations/{sid}/logo")
    async def station_logo_upload(sid: str, request: Request):
        """Logo choisi à la main (fichier image envoyé tel quel, 3 Mo au plus)."""
        require_admin(request)
        station_or_404(sid)
        data = await request.body()
        url = artwork.save_image(core.data / "images", "own-" + artwork.safe_id(sid), data, keep=1)
        if not url:
            raise HTTPException(400, "image PNG, JPEG, GIF ou WebP de 3 Mo au plus")
        db.x("UPDATE stations SET logo_custom=? WHERE id=?", (url, sid))
        return enrich(station_or_404(sid))

    @app.delete("/api/stations/{sid}/logo")
    def station_logo_reset(sid: str, request: Request):
        require_admin(request)
        station_or_404(sid)
        db.x("UPDATE stations SET logo_custom=NULL WHERE id=?", (sid,))
        return enrich(station_or_404(sid))

    @app.get("/api/dab/status")
    def dab_status():
        base = tuner.dab_base()
        builtin = base == sdr.ENGINE.base
        info = {"url": base, "builtin": builtin, "available": sdr.available() if builtin else True,
                "scan": dab.scan_state, "fm_scan": sdr.fm_scan_state}
        if builtin and not sdr.ENGINE.welle_running():
            busy = [t.url for t in core.tuners.tuners.values() if t.running() and sdr.is_fm(t.url)]
            return {**info, "ok": info["available"], "idle": True,
                    "fm": busy[0][5:] if busy else None,
                    "error": "" if info["available"] else "outils radio absents de cette installation"}
        try:
            m = dab.mux(base)
        except Exception as e:
            return {**info, "ok": False, "error": str(e) or e.__class__.__name__}
        ens = m.get("ensemble") or {}
        ch = sdr.ENGINE.welle_channel if builtin else dab._current.get(base)
        return {**info, "ok": True, "ensemble": dab._label(ens.get("label")), "channel": ch,
                "snr": (m.get("demodulator") or {}).get("snr"), "services": dab.services(m, ch or "")}

    @app.post("/api/dab/scan")
    def dab_scan(request: Request, body: dict = Body(default={})):
        require_admin(request)
        if dab.scan_state["running"]:
            return dab.scan_state
        chans = [c.upper() for c in (body.get("channels") or []) if c and c.upper() in dab.CHANNELS] or None
        if sdr.fm_scan_state["running"]:
            raise HTTPException(409, "recherche FM en cours")
        guard_scan()
        threading.Thread(target=dab.scan, args=(tuner.dab_base(), chans), daemon=True).start()
        time.sleep(0.2)
        return dab.scan_state

    @app.get("/api/admin/guide-log")
    def admin_guide_log(request: Request):
        require_admin(request)
        return db.get("guide_log", [])

    @app.get("/api/admin/sitegrids")
    def admin_sitegrids(request: Request):
        """Grilles lues sur les sites des radios : page trouvée, découpage, dernière réussite."""
        require_admin(request)
        out = []
        for st in db.q("SELECT id, name, homepage, favorite, guide_provider FROM stations WHERE COALESCE(hidden,0)=0 "
                       "ORDER BY favorite DESC, name COLLATE NOCASE"):
            cfg = db.get(f"autogrid:{st['id']}") or {}
            out.append({"id": st["id"], "name": st["name"], "homepage": st.get("homepage"), "favorite": bool(st.get("favorite")),
                        "skip": st.get("guide_provider") in sources.SITE_FIRST_SKIP,
                        "url": cfg.get("url"), "count": cfg.get("count"), "block": cfg.get("block"), "ok_at": cfg.get("ok_at"),
                        "at": cfg.get("at"), "none_at": cfg.get("none_at"), "notes": cfg.get("notes") or []})
        return out

    @app.post("/api/admin/sitegrids/{sid}/retry")
    def admin_sitegrid_retry(sid: str, request: Request):
        """Oublie la page retenue et relance toute la recherche sur le site de la radio."""
        require_admin(request)
        st = station_or_404(sid)
        from . import autogrid
        autogrid.forget(db, sid)
        threading.Thread(target=sources.refresh_guide_status, args=(db, st, core.settings()), daemon=True).start()
        return {"ok": True}

    clean_state = {"running": False, "done": [], "kept": [], "at": None}

    @app.post("/api/admin/clean-streams")
    def admin_clean_streams(request: Request):
        """Essaie chaque flux marqué par une régie ou un agrégateur sans ses paramètres de pub ; garde la version
        propre seulement si elle envoie du son. Ne touche ni à l'antenne ni aux flux déjà propres."""
        require_admin(request)
        if clean_state["running"]:
            return clean_state

        def run():
            clean_state.update(running=True, done=[], kept=[], at=time.time())
            try:
                for st in db.q("SELECT * FROM stations"):
                    lst = multisource.sources_of(st)
                    changed = False
                    for s in lst:
                        nu = multisource.clean_url(s["url"])
                        if nu == s["url"]:
                            continue
                        if sources.probe(nu) is None:
                            clean_state["done"].append(f"{st['name']} : {nu}")
                            if st.get("url") == s["url"]:
                                db.x("UPDATE stations SET url=? WHERE id=?", (nu, st["id"]))
                            s["url"] = nu
                            changed = True
                        else:
                            clean_state["kept"].append(st["name"])
                    if changed:
                        db.x("UPDATE stations SET sources=? WHERE id=?", (multisource.dump(lst), st["id"]))
            finally:
                clean_state["running"] = False
        threading.Thread(target=run, daemon=True).start()
        time.sleep(0.1)
        return clean_state

    @app.get("/api/admin/clean-streams")
    def admin_clean_streams_state(request: Request):
        require_admin(request)
        ads = []
        for st in db.q("SELECT * FROM stations WHERE COALESCE(hidden,0)=0"):
            for s in multisource.sources_of(st):
                if s["ads"]:
                    ads.append({"id": st["id"], "name": st["name"], "url": s["url"], "cleanable": multisource.clean_url(s["url"]) != s["url"]})
        return {**clean_state, "ads": ads}

    def guard_scan():
        holder = core.tuners.key_holder()
        if holder:
            r = holder["recording"]
            raise HTTPException(409, f"La clé enregistre « {r['title'] if r else '?'} » sur {holder['what']} : "
                                     "recherche impossible tant que l'enregistrement n'est pas fini (ou arrêté).")

    def radio_found() -> list[dict]:
        """Radios trouvées par la clé (DAB+ puis FM), marquées « added » si déjà dans Onderra."""
        # résultats des recherches gardés en base : ils survivent aux redémarrages et mises à jour
        for name, state in (("dab", dab.scan_state), ("fm", sdr.fm_scan_state)):
            if state["running"]:
                continue
            if state["found"]:
                if db.get(f"scan_found:{name}") != state["found"]:
                    db.set(f"scan_found:{name}", state["found"])
            else:
                state["found"] = db.get(f"scan_found:{name}", [])
        mine = multisource.all_urls(db)
        out = [{**f, "kind": "dab", "added": f["url"] in mine} for f in dab.scan_state["found"]]
        out += [{**f, "kind": "fm", "added": f["url"] in mine, "channel": "FM", "sid": f"{f['freq']:.1f}",
                 "name": f["name"] or f"FM {f['freq']:.1f}", "ensemble": f"{f['freq']:.1f} MHz"} for f in sdr.fm_scan_state["found"]]
        for f in out:
            if f["added"] and f["kind"] == "fm" and f.get("name") and not sdr.unnamed(f["name"]):
                st = db.one("SELECT id, name FROM stations WHERE id=?", (mine[f["url"]],))
                if st and sdr.unnamed(st["name"]):  # ajoutée sans nom, la nouvelle recherche l'a lu
                    db.x("UPDATE stations SET name=? WHERE id=?", (f["name"], st["id"]))
                    log.info("station %s renommée « %s » (RDS, recherche FM)", st["id"], f["name"])
            if not f["added"]:
                twin = multisource.find_twin(db, f["name"], favorites_only=True)
                if twin:
                    f["twin"] = twin["name"]
        return out

    def sync_sources() -> dict:
        """Flux de chaque radio tenus à jour (même nom = même fiche ; source antenne ajoutée/retirée)."""
        if dab.scan_state["running"] or sdr.fm_scan_state["running"]:
            return {"skipped": "recherche en cours"}
        found = radio_found()
        scanned = {k for k in ("dab", "fm") if db.get(f"scan_found:{k}")}
        res = multisource.sync(db, found, scanned)
        if any(res.values()):
            log.info("synchro des flux : %s", res)
            db.set("sync_report", {"at": time.time(), **res})
        return res

    core.sync_sources = sync_sources

    @app.get("/api/radio/unnamed")
    def radio_unnamed():
        """Stations FM sans nom RDS (« FM 97.3 »)."""
        return [{"id": s["id"], "name": s["name"], "url": s["url"], "favorite": s["favorite"],
                 "recordings": bool(db.one("SELECT 1 FROM recordings WHERE station_id=?", (s["id"],)))}
                for s in db.q("SELECT id, name, url, favorite FROM stations ORDER BY name") if sdr.unnamed(s["name"])]

    @app.post("/api/radio/unnamed/remove")
    def radio_unnamed_remove(request: Request):
        """Retire les stations FM sans nom (celles qui ont des enregistrements quittent seulement les favoris)."""
        require_admin(request)
        n = 0
        for s in radio_unnamed():
            del_station(s["id"])
            n += 1
        return {"count": n}

    @app.post("/api/radio/sync")
    def radio_sync(request: Request):
        require_admin(request)
        return sync_sources()

    @app.get("/api/dab/scan")
    def dab_scan_state():
        return {**dab.scan_state, "found": radio_found()}

    @app.post("/api/fm/scan")
    def fm_scan(request: Request):
        require_admin(request)
        if dab.scan_state["running"] or sdr.fm_scan_state["running"]:
            raise HTTPException(409, "une recherche est déjà en cours")
        if not shutil.which("rtl_power"):
            raise HTTPException(400, "outils FM absents de cette installation")
        guard_scan()

        def stop_sdr():
            time.sleep(2.5)  # la boucle des récepteurs arrête les radios de la clé (ENGINE.scanning)
        threading.Thread(target=sdr.fm_scan, args=(stop_sdr,), daemon=True).start()
        time.sleep(0.2)
        return sdr.fm_scan_state

    @app.get("/api/fm/scan")
    def fm_scan_get():
        return {**sdr.fm_scan_state, "found": [f for f in radio_found() if f["kind"] == "fm"]}

    def add_found(kind: str | None = None, favorite: bool = True, skip_unnamed: bool = False) -> dict:
        """Ajoute les radios trouvées par la clé ; une radio déjà connue reçoit seulement la nouvelle source."""
        added, linked, unnamed = [], [], []
        for f in radio_found():
            if f["added"] or (kind and f["kind"] != kind):
                continue
            if f["kind"] == "fm" and sdr.unnamed(f["name"]) and skip_unnamed:
                unnamed.append(f["name"])
                continue
            sid = f"dab-{f['channel']}-{f['sid'].replace('0x', '')}" if f["kind"] == "dab" else f"fm-{f['sid'].replace('.', '-')}"
            twin = multisource.find_twin(db, f["name"], favorites_only=False)
            if twin:  # la radio existe déjà (internet ou autre bouquet) : on lui ajoute la source antenne
                multisource.add_source(db, twin["id"], {"url": f["url"], "origin": "clé"})
                linked.append(f"{f['name']} → {twin['name']}")
                continue
            add_station({"id": sid, "name": f["name"], "url": f["url"], "tags": f["kind"], "country": "FR",
                         "separate": True, "favorite": favorite})
            added.append(f["name"])
        return {"added": added, "linked": linked, "unnamed": unnamed}

    @app.post("/api/radio/add-found")
    def radio_add_found(request: Request, body: dict = Body(default={})):
        """Ajoute d'un coup toutes les radios trouvées par la clé (ou seulement celles d'un type)."""
        require_admin(request)
        res = add_found(body.get("kind"), favorite=False)
        sync_sources()
        if background and res["added"]:
            linkdir.link_all_bg(db, after_link)
        return res

    scan_all_state = {"running": False, "step": "", "report": db.get("scan_all_report")}

    @app.post("/api/radio/scan-all")
    def radio_scan_all(request: Request, body: dict = Body(default={})):
        """Tout scanner : DAB+ puis FM, puis ajout des radios et rattachement aux fiches existantes."""
        require_admin(request)
        if scan_all_state["running"] or dab.scan_state["running"] or sdr.fm_scan_state["running"]:
            raise HTTPException(409, "une recherche est déjà en cours")
        guard_scan()
        favorite = False  # règle d'Arnaud : liste générale, pas les favoris (sauf radio déjà favorite : source ajoutée)

        def run():
            scan_all_state.update(running=True, step="Recherche DAB+ (canaux 5A à 13F)")
            t0 = time.time()
            try:
                scan_all_state["cancel"] = False
                dab.scan(tuner.dab_base(), None)
                if shutil.which("rtl_power") and not scan_all_state.get("cancel"):
                    scan_all_state["step"] = "Recherche FM et lecture des noms RDS"
                    sdr.fm_scan(lambda: time.sleep(2.5))
                scan_all_state["step"] = "Ajout et rattachement des radios"
                res = add_found(None, favorite=favorite, skip_unnamed=True)
                res["sync"] = sync_sources()
                dups = multisource.duplicates(db)
                report = {"at": time.time(), "minutes": round((time.time() - t0) / 60, 1),
                          "dab": len(dab.scan_state["found"]), "fm": len(sdr.fm_scan_state["found"]),
                          **res, "duplicates": [[x["name"] for x in g] for g in dups],
                          "error": " ; ".join(e for e in (dab.scan_state.get("error"), sdr.fm_scan_state.get("error")) if e)}
                db.set("scan_all_report", report)
                scan_all_state["report"] = report
                if background:  # puis infos de l'annuaire (logo, grille, flux de secours) pour les nouvelles radios
                    linkdir.link_all_bg(db, after_link)
                log.info("tout scanner : %d ajoutées, %d rattachées, %d FM sans nom, %d doublons à vérifier",
                         len(res["added"]), len(res["linked"]), len(res["unnamed"]), len(dups))
            except Exception as e:  # pragma: no cover
                log.exception("tout scanner")
                scan_all_state["report"] = {"at": time.time(), "error": str(e)}
            finally:
                scan_all_state.update(running=False, step="")
        threading.Thread(target=run, daemon=True).start()
        time.sleep(0.2)
        return scan_all_state

    def key_only_favorites() -> list[dict]:
        """Favoris venus de la clé (fm-/dab-, sans source internet, sans émission ni enregistrement)."""
        out = []
        for st in db.q("SELECT * FROM stations WHERE favorite=1 AND (id LIKE 'fm-%' OR id LIKE 'dab-%')"):
            if any(x["kind"] == "web" for x in multisource.sources_of(st)) or st.get("always_buffer"):
                continue
            if db.one("SELECT 1 FROM shows WHERE station_id=?", (st["id"],)) or db.one("SELECT 1 FROM recordings WHERE station_id=?", (st["id"],)):
                continue
            out.append({"id": st["id"], "name": st["name"]})
        return out

    @app.get("/api/radio/key-favorites")
    def key_favorites():
        return key_only_favorites()

    @app.post("/api/radio/key-favorites/unfavorite")
    def key_favorites_off(request: Request):
        require_admin(request)
        ids = [x["id"] for x in key_only_favorites()]
        for i in ids:
            db.x("UPDATE stations SET favorite=0 WHERE id=?", (i,))
        return {"count": len(ids)}

    # ------------------------------------------------------------ annuaire ↔ radios de la clé
    def after_link(sid: str):
        """Après un rattachement : grille et logo tout de suite."""
        st = db.one("SELECT * FROM stations WHERE id=?", (sid,))
        if not st or not background:
            return
        threading.Thread(target=sources.refresh_guide_status, args=(db, st, core.settings()), daemon=True).start()
        threading.Thread(target=artwork.resolve_station_logo, args=(db, st), daemon=True).start()

    @app.get("/api/stations/{sid}/directory")
    def station_directory(sid: str, q: str = ""):
        """Radios de l'annuaire qui pourraient être celle-ci (« Associer à… »)."""
        st = station_or_404(sid)
        name = q.strip() or st["name"]
        try:
            rows = linkdir.candidates(name) if not q.strip() else sources.directory_search(name, limit=40)
        except Exception as e:
            raise HTTPException(502, f"annuaire injoignable : {e}")
        return {"query": linkdir.search_name(name), "linked": (db.get("directory_links", {}) or {}).get(sid),
                "results": [{k: r.get(k) for k in ("name", "url", "homepage", "favicon", "tags", "country", "codec", "bitrate", "clicks")}
                            for r in rows[:30]]}

    @app.post("/api/stations/{sid}/directory")
    def station_directory_link(sid: str, request: Request, r: dict = Body(...)):
        require_admin(request)
        st = station_or_404(sid)
        if not r.get("url") or not r.get("name"):
            raise HTTPException(400, "radio de l'annuaire manquante")
        res = linkdir.apply(db, st, r, rename=bool(r.get("rename", True)))
        after_link(sid)
        return {**res, "station": enrich(station_or_404(sid))}

    @app.post("/api/radio/link-directory")
    def radio_link_directory(request: Request):
        """Relie à l'annuaire toutes les radios de la clé sans flux internet (rattachements sûrs seulement)."""
        require_admin(request)
        if not linkdir.link_all_bg(db, after_link):
            raise HTTPException(409, "rattachement déjà en cours")
        return linkdir.state

    @app.get("/api/radio/link-directory")
    def radio_link_directory_state():
        return {**linkdir.state, "report": linkdir.state["report"] or db.get("directory_link_report"),
                "todo": len(linkdir.key_stations(db))}

    # ------------------------------------------------------------ remise à zéro (Admin › Réinitialiser)
    KEEP_SETTINGS = ("radiofrance_token", "ha_url", "ha_token", "podcastindex_key", "podcastindex_secret",
                     "base_url", "dab_url", "timezone", "skin")
    RESET_LABELS = {"settings": "Paramètres par défaut", "favorites": "Favoris par défaut",
                    "fm": "Radios FM remises à zéro", "dab": "Radios DAB+ remises à zéro", "undo": "Dernière remise à zéro annulée"}
    backups = core.data / "sauvegardes"

    def default_favorites() -> list[str]:
        got = db.get("default_favorites")
        if got is not None:
            return got
        # au départ : les favoris qui ont un flux internet (pas ceux ajoutés depuis la clé)
        return [s["id"] for s in db.q("SELECT * FROM stations WHERE favorite=1")
                if any(x["kind"] == "web" for x in multisource.sources_of(s))]

    def reset_guard():
        if db.one("SELECT 1 FROM recordings WHERE status IN ('recording','exporting')"):
            raise HTTPException(409, "un enregistrement est en cours : remise à zéro impossible tant qu'il n'est pas fini")
        if scan_all_state["running"] or dab.scan_state["running"] or sdr.fm_scan_state["running"]:
            raise HTTPException(409, "une recherche DAB+/FM est en cours : attendez la fin (ou arrêtez-la)")

    def reset_backup(kind: str) -> str:
        backups.mkdir(parents=True, exist_ok=True)
        path = backups / f"onderra-avant-{kind}-{time.strftime('%Y%m%d-%H%M%S')}.db"
        with db.lock:
            dst = sqlite3.connect(path)
            db.conn.backup(dst)
            dst.close()
        for old in sorted(backups.glob("onderra-avant-*.db"))[:-10]:  # garde les 10 dernières
            old.unlink(missing_ok=True)
        return path.name

    def reset_note(kind: str, detail: str, backup: str | None):
        log = db.get("reset_log", [])
        log.append({"at": time.time(), "kind": kind, "label": RESET_LABELS[kind], "detail": detail, "backup": backup})
        db.set("reset_log", log[-50:])

    def drop_kind(kind: str) -> str:
        removed = cleaned = kept = 0
        for st in db.q("SELECT * FROM stations"):
            srcs = multisource.sources_of(st)
            rest = [s for s in srcs if s["kind"] != kind]
            if len(rest) == len(srcs):
                continue
            if rest:  # la fiche garde ses autres flux (internet, l'autre bande)
                url = st["url"] if any(s["url"] == st["url"] for s in rest) else rest[0]["url"]
                db.x("UPDATE stations SET url=?, sources=? WHERE id=?", (url, multisource.dump(rest), st["id"]))
                cleaned += 1
            elif db.one("SELECT 1 FROM recordings WHERE station_id=?", (st["id"],)):
                db.x("UPDATE stations SET favorite=0, always_buffer=0 WHERE id=?", (st["id"],))  # enregistrements gardés
                kept += 1
            else:
                for t in ("shows", "guide", "nowplaying"):
                    db.x(f"DELETE FROM {t} WHERE station_id=?", (st["id"],))
                db.x("DELETE FROM stations WHERE id=?", (st["id"],))
                removed += 1
        db.x("DELETE FROM kv WHERE k=?", (f"scan_found:{kind}",))
        (dab.scan_state if kind == "dab" else sdr.fm_scan_state)["found"] = []
        return (f"{removed} radio(s) retirée(s), {cleaned} fiche(s) gardée(s) sans cette source"
                + (f", {kept} gardée(s) pour leurs enregistrements" if kept else "") + ", résultats de recherche effacés")

    @app.get("/api/admin/reset")
    def reset_info(request: Request):
        require_admin(request)
        favs = default_favorites()
        names = {s["id"]: s["name"] for s in db.q("SELECT id,name FROM stations")}
        return {"default_favorites": [{"id": i, "name": names[i]} for i in favs if i in names],
                "custom_default": db.get("default_favorites") is not None,
                "log": db.get("reset_log", [])[::-1],
                "can_undo": bool(sorted(backups.glob("onderra-avant-*.db"))) if backups.exists() else False}

    @app.post("/api/admin/reset/{kind}")
    def reset_do(kind: str, request: Request):
        require_admin(request)
        if kind == "undo":
            return reset_undo(request)
        if kind not in ("settings", "favorites", "fm", "dab"):
            raise HTTPException(404, "remise à zéro inconnue")
        reset_guard()
        backup = reset_backup(kind)
        if kind == "settings":
            cur = db.get("settings", {}) or {}
            db.set("settings", {k: cur[k] for k in KEEP_SETTINGS if k in cur})
            core._settings_cache = None
            detail = "réglages et priorité des flux remis par défaut (jetons, adresses et habillage gardés)"
        elif kind == "favorites":
            favs = set(default_favorites())
            for st in db.q("SELECT id,favorite FROM stations"):
                want = 1 if st["id"] in favs else 0
                if st["favorite"] != want:
                    db.x("UPDATE stations SET favorite=? WHERE id=?", (want, st["id"]))
            detail = f"{len(favs)} radio(s) en favori"
        else:
            detail = drop_kind(kind)
            core.tuners.fallback.clear()
            sync_sources()
        reset_note(kind, detail, backup)
        return {"ok": True, "detail": detail}

    @app.put("/api/admin/reset/default-favorites")
    def reset_set_default(request: Request):
        """Garde les favoris actuels comme liste « par défaut »."""
        require_admin(request)
        ids = [s["id"] for s in db.q("SELECT id FROM stations WHERE favorite=1 ORDER BY position")]
        db.set("default_favorites", ids)
        return {"count": len(ids)}

    @app.post("/api/admin/reset/undo")
    def reset_undo(request: Request):
        require_admin(request)
        reset_guard()
        files = sorted(backups.glob("onderra-avant-*.db")) if backups.exists() else []
        if not files:
            raise HTTPException(404, "aucune sauvegarde à remettre")
        last = files[-1]
        log = db.get("reset_log", [])  # le journal survit à l'annulation
        with db.lock:
            src = sqlite3.connect(last)
            src.backup(db.conn)
            src.close()
        core._settings_cache = None
        core.tuners.fallback.clear()
        db.set("reset_log", log)
        reset_note("undo", f"base remise comme avant ({last.name})", None)
        last.rename(last.with_suffix(".remise"))
        return {"ok": True}

    @app.post("/api/radio/scan-stop")
    def radio_scan_stop():
        """Arrête la recherche DAB+/FM en cours (les radios déjà trouvées sont gardées)."""
        dab.scan_state["cancel"] = True
        sdr.fm_scan_state["cancel"] = True
        scan_all_state["cancel"] = True
        return {"ok": True}

    @app.get("/api/radio/scan-all")
    def radio_scan_all_state():
        return {**scan_all_state, "dab": {k: dab.scan_state.get(k) for k in ("done", "total", "channel")},
                "fm": {k: sdr.fm_scan_state.get(k) for k in ("done", "total", "step")}}

    # ------------------------------------------------------------ sources d'une radio
    @app.get("/api/stations/{sid}/sources")
    def station_sources(sid: str, suggest: bool = False):
        st = station_or_404(sid)
        out = {"sources": multisource.sources_of(st), "status": core.tuners.status(sid), "suggestions": [], "error": None,
               "auto": st.get("source_mode") != "fixed"}
        if suggest:
            have = multisource.all_urls(db)
            for f in radio_found():  # trouvées par la clé
                if f["url"] not in have and multisource.same_radio(f["name"], st["name"]):
                    out["suggestions"].append({"url": f["url"], "label": multisource.label_of(f), "kind": f["kind"],
                                               "name": f["name"], "origin": "clé"})
            try:  # autres flux internet de l'annuaire
                for r in sources.directory_search(st["name"], limit=40):
                    if r["url"] not in have and multisource.same_radio(r["name"], st["name"]):
                        out["suggestions"].append({"url": r["url"], "kind": "web", "name": r["name"], "codec": r["codec"],
                                                   "bitrate": r["bitrate"], "label": multisource.label_of(r), "origin": "annuaire"})
            except Exception as e:
                out["error"] = str(e)
        return out

    @app.post("/api/stations/{sid}/sources")
    def station_source_add(sid: str, request: Request, src: dict = Body(...)):
        require_admin(request)
        station_or_404(sid)
        url = (src.get("url") or "").strip()
        if not url.startswith(("http://", "https://", "dab://", "fm://")):
            raise HTTPException(400, "adresse de flux invalide")
        owner = multisource.all_urls(db).get(url)
        if owner and owner != sid:
            raise HTTPException(409, "ce flux appartient déjà à une autre radio : utilisez « Rassembler »")
        multisource.add_source(db, sid, {"url": url, "codec": src.get("codec"), "bitrate": src.get("bitrate"),
                                         "label": src.get("label"), "origin": src.get("origin") or "à la main"})
        if src.get("use"):
            db.x("UPDATE stations SET url=? WHERE id=?", (url, sid))
        return station_sources(sid)

    @app.put("/api/stations/{sid}/source")
    def station_source_use(sid: str, body: dict = Body(...)):
        st = station_or_404(sid)
        if body.get("auto"):  # revenir à la priorité des flux réglée dans l'Admin
            db.x("UPDATE stations SET source_mode=NULL WHERE id=?", (sid,))
            core.tuners.fallback.pop(sid, None)
            return enrich(station_or_404(sid))
        url = body.get("url")
        if url not in {s["url"] for s in multisource.sources_of(st)}:
            raise HTTPException(400, "source inconnue pour cette radio")
        lst = multisource.sources_of(st)  # garde l'ancienne source dans la liste
        db.x("UPDATE stations SET url=?, sources=?, source_mode='fixed' WHERE id=?", (url, multisource.dump(lst), sid))
        core.tuners.fallback.pop(sid, None)
        core.tuners.notes.pop(sid, None)
        return enrich(station_or_404(sid))

    @app.delete("/api/stations/{sid}/sources")
    def station_source_del(sid: str, url: str, request: Request):
        require_admin(request)
        st = station_or_404(sid)
        lst = [s for s in multisource.sources_of(st) if s["url"] != url]
        if not lst:
            raise HTTPException(400, "il faut garder au moins une source")
        new_url = st["url"] if st["url"] != url else lst[0]["url"]
        db.x("UPDATE stations SET url=?, sources=? WHERE id=?", (new_url, multisource.dump(lst), sid))
        return station_sources(sid)

    @app.post("/api/stations/{sid}/merge")
    def station_merge(sid: str, request: Request, body: dict = Body(...)):
        require_admin(request)
        other = body.get("other")
        station_or_404(sid)
        station_or_404(other)
        if other == sid:
            raise HTTPException(400, "même radio")
        if db.one("SELECT 1 FROM recordings WHERE station_id=? AND status IN ('recording','exporting')", (other,)):
            raise HTTPException(409, "un enregistrement de cette radio est en cours : réessayez après")
        with core.tuners.lock:
            t = core.tuners.tuners.pop(other, None)
            if t:
                t.stop()
            core.tuners.wants.pop(other, None)
            multisource.merge(db, sid, other)
        shutil.rmtree(core.buffer_dir / other, ignore_errors=True)
        return enrich(station_or_404(sid))

    @app.get("/api/stations-duplicates")
    def station_duplicates():
        return [[{"id": s["id"], "name": s["name"], "kind": multisource.kind_of(s["url"])} for s in g]
                for g in multisource.duplicates(db)]

    # ------------------------------------------------------------ enregistrements
    @app.get("/api/recordings")
    def recordings():
        rows = db.q("SELECT r.*, s.name station_name, s.favicon, COALESCE(NULLIF(s.logo_custom,''), NULLIF(s.logo_file,''), NULLIF(s.logo,'')) logo FROM recordings r "
                    "LEFT JOIN stations s ON s.id=r.station_id ORDER BY r.start DESC LIMIT 500")
        prog = {p["item"]: p for p in db.q("SELECT * FROM progress WHERE item LIKE 'rec:%'")}
        health = db.get("source_health", {}) or {}
        from . import adcut
        for r in rows:
            r["progress"] = prog.get(f"rec:{r['id']}")
            r["ads_summary"] = adcut.summary(json.loads(r["ads"])) if r.get("ads") else None
            r.pop("ads", None)
            h = health.get(r["station_id"])
            r["warning"] = h["error"] if r["status"] == "scheduled" and h and h.get("error") else None
        return rows

    @app.post("/api/recordings")
    def add_recording(r: dict = Body(...)):
        """Programmer un enregistrement, ou garder un extrait déjà dans le tampon."""
        st = station_or_404(r["station_id"])
        start, end = float(r["start"]), float(r["end"])
        if not r.get("exact"):
            start -= (st.get("margin_before") or 0) * 60
            end += (st.get("margin_after") or 0) * 60
        if end <= start or end - start > 12 * 3600:
            raise HTTPException(400, "créneau invalide (12 h maximum)")
        rid = db.x("INSERT INTO recordings(station_id,title,start,end,status,created) VALUES(?,?,?,?,'scheduled',?)",
                   (st["id"], r.get("title") or f"{st['name']} – {time.strftime('%d/%m %H:%M', time.localtime(start))}",
                    start, end, time.time()))
        if end < time.time() - 5:
            return core.recorder.export(rid)
        core.recorder.tick()
        return db.one("SELECT * FROM recordings WHERE id=?", (rid,))

    # ------------------------------------------------------------ coupe-pub
    def rec_or_404(rid: int) -> dict:
        r = db.one("SELECT * FROM recordings WHERE id=?", (rid,))
        if not r:
            raise HTTPException(404, "enregistrement inconnu")
        return r

    @app.get("/api/recordings/{rid}/ads")
    def get_ads(rid: int):
        from . import adcut
        r = rec_or_404(rid)
        cuts = json.loads(r["ads"]) if r["ads"] else []
        return {"cuts": cuts, "state": r["ads_state"], "summary": adcut.summary(cuts),
                "editable": bool(r["file_orig"]) or not any(c.get("on") for c in cuts),
                "jingles": db.q("SELECT id, kind, hits, created FROM ad_jingles WHERE station_id=? ORDER BY created", (r["station_id"],)),
                "keep_days": core.settings().get("ad_keep_days", 7), "podcast": db.get(f"podcut:{rid}"),
                "podcast_candidates": [e["title"] for g in core.podcast_episodes(r) for e in g]}

    def _ad_bg(fn, *args, **kw):
        threading.Thread(target=fn, args=args, kwargs=kw, daemon=True).start()

    @app.put("/api/recordings/{rid}/ads")
    def put_ads(rid: int, body: dict = Body(...)):
        r = rec_or_404(rid)
        if r["status"] != "done":
            raise HTTPException(409, "enregistrement pas terminé")
        if any(c.get("on") for c in json.loads(r["ads"] or "[]")) and not r["file_orig"]:
            raise HTTPException(409, "l'original n'est plus gardé : coupures figées")
        dur = r["end"] - r["start"]
        cuts = []
        for c in body.get("cuts") or []:
            a, b = float(c["start"]), float(c["end"])
            if not 0 <= a < b <= dur + 60:
                raise HTTPException(400, "coupure hors de l'enregistrement")
            cuts.append({"start": a, "end": b, "source": c.get("source") or "à la main", "on": bool(c.get("on", True))})
        db.x("UPDATE recordings SET ads_state='en cours' WHERE id=?", (rid,))
        _ad_bg(core.ad_process, rid, detect=False, cuts=cuts)
        return {"ok": True}

    @app.post("/api/recordings/{rid}/ads/detect")
    def detect_ads(rid: int):
        r = rec_or_404(rid)
        if r["status"] != "done":
            raise HTTPException(409, "enregistrement pas terminé")
        db.x("UPDATE recordings SET ads_state='en cours' WHERE id=?", (rid,))
        _ad_bg(core.ad_process, rid, detect=True, cuts=json.loads(r["ads"]) if r["ads"] else [])
        return {"ok": True}

    @app.post("/api/recordings/{rid}/ads/learn")
    def learn_ad(rid: int, body: dict = Body(...)):
        """Une page de pub marquée à la main : on la coupe, on apprend ses jingles, on cherche ailleurs."""
        from . import adcut
        r = rec_or_404(rid)
        if r["status"] != "done":
            raise HTTPException(409, "enregistrement pas terminé")
        cuts = json.loads(r["ads"]) if r["ads"] else []
        a, b = sorted((float(body["start"]), float(body["end"])))
        if body.get("in_cut", True) and r["file_orig"]:  # positions lues dans la version sans pub
            a, b = adcut.to_original(a, cuts), adcut.to_original(b, cuts)
        if not 5 <= b - a <= 15 * 60:
            raise HTTPException(400, "une page de pub dure de 5 s à 15 min : marquez le début puis la fin")
        src = core.recorder.dir / (r["file_orig"] or r["file"])
        learned = adcut.learn(src, a, b, core.ad_dir(), r["station_id"])
        for t in learned:
            db.x("INSERT INTO ad_jingles(station_id,kind,file,offset,rec_id,created) VALUES(?,?,?,?,?,?)",
                 (r["station_id"], t["kind"], t["file"], t["offset"], rid, time.time()))
        cuts.append({"start": a, "end": b, "source": "à la main", "on": True})

        def run():
            core.ad_process(rid, detect=True, cuts=cuts)
            # les autres enregistrements de la radio encore modifiables profitent tout de suite de l'empreinte
            for o in db.q("SELECT id, ads, file_orig FROM recordings WHERE station_id=? AND status='done' AND id<>? "
                          "ORDER BY start DESC LIMIT 30", (r["station_id"], rid)):
                if o["file_orig"] or not any(c.get("on") for c in json.loads(o["ads"] or "[]")):
                    core.ad_process(o["id"], detect=True, cuts=json.loads(o["ads"]) if o["ads"] else [])
        db.x("UPDATE recordings SET ads_state='en cours' WHERE id=?", (rid,))
        _ad_bg(run)
        return {"ok": True, "learned": len(learned), "start": a, "end": b}

    @app.delete("/api/adcut/jingles/{jid}")
    def forget_jingle(jid: int):
        j = db.one("SELECT file FROM ad_jingles WHERE id=?", (jid,))
        if j:
            (core.ad_dir() / j["file"]).unlink(missing_ok=True)
            db.x("DELETE FROM ad_jingles WHERE id=?", (jid,))
        return {"ok": True}

    @app.patch("/api/recordings/{rid}")
    def patch_recording(rid: int, patch: dict = Body(...)):
        if "title" in patch:
            db.x("UPDATE recordings SET title=? WHERE id=?", (patch["title"], rid))
        if "end" in patch:
            db.x("UPDATE recordings SET end=? WHERE id=? AND status IN ('scheduled','recording')",
                 (float(patch["end"]), rid))
        return db.one("SELECT * FROM recordings WHERE id=?", (rid,))

    @app.delete("/api/recordings/{rid}")
    def del_recording(rid: int):
        core.recorder.delete(rid)
        return {"ok": True}

    @app.api_route("/api/recordings/{rid}/audio", methods=["GET", "HEAD"])
    def rec_audio(rid: int, token: str | None = None, orig: bool = False):
        r = db.one("SELECT file, file_orig, title FROM recordings WHERE id=? AND status='done'", (rid,))
        if not r:
            raise HTTPException(404)
        f = r["file_orig"] if orig and r["file_orig"] else r["file"]
        return FileResponse(core.data / "recordings" / f, media_type="audio/mp4",
                            filename=f"{r['title']}.m4a"[:120])

    @app.get("/feed/{token}/recordings.xml")
    def feed(token: str, request: Request):
        if token != db.get("feed_token"):
            raise HTTPException(404)
        base = core.settings().get("base_url") or str(request.base_url).rstrip("/")
        rows = db.q("SELECT r.*, s.name station_name FROM recordings r LEFT JOIN stations s ON s.id=r.station_id "
                    "WHERE status='done' ORDER BY start DESC LIMIT 300")
        items = []
        for r in rows:
            url = f"{base}/media/{token}/{r['id']}.m4a"
            items.append(
                f"<item><title>{escape(r['title'])}</title><guid isPermaLink=\"false\">rec-{r['id']}</guid>"
                f"<pubDate>{time.strftime('%a, %d %b %Y %H:%M:%S +0000', time.gmtime(r['end']))}</pubDate>"
                f"<description>{escape((r['station_name'] or '') + ' – ' + time.strftime('%d/%m/%Y %H:%M', time.localtime(r['start'])))}</description>"
                f"<enclosure url=\"{escape(url)}\" length=\"{r['size'] or 0}\" type=\"audio/mp4\"/>"
                f"<itunes:duration>{int(r['end'] - r['start'])}</itunes:duration></item>")
        xml = ('<?xml version="1.0" encoding="UTF-8"?>'
               '<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>'
               f"<title>{escape(APP_NAME)} – mes enregistrements</title><link>{escape(base)}</link>"
               "<language>fr</language><description>Émissions enregistrées par Onderra</description>"
               f"<itunes:image href=\"{escape(base)}/icons/icon-1024.png\"/>"
               "<itunes:block>Yes</itunes:block>"
               + "".join(items) + "</channel></rss>")
        return Response(xml, media_type="application/rss+xml")

    @app.get("/media/{token}/{rid}.m4a")
    def media(token: str, rid: int):
        if token != db.get("feed_token"):
            raise HTTPException(404)
        return rec_audio(rid)

    # ------------------------------------------------------------ podcasts
    @app.get("/api/podcasts")
    def podcasts():
        rows = db.q("SELECT p.*, (SELECT MAX(published) FROM episodes e WHERE e.podcast_id=p.id) latest "
                    "FROM podcasts p ORDER BY latest DESC")
        return rows

    @app.get("/api/podcasts/search")
    def pod_search(q: str):
        try:
            return sources.podcast_search(q, core.settings())
        except Exception as e:
            raise HTTPException(502, str(e))

    @app.get("/api/podcasts/top")
    def pod_top(genre: str = ""):
        try:
            rows = sources.podcast_top(genre)
        except Exception as e:
            raise HTTPException(502, f"classement Apple injoignable : {e}")
        mine = {r["feed_url"] for r in db.q("SELECT feed_url FROM podcasts")}
        return {"genres": sources.PODCAST_GENRES, "items": [{**r, "subscribed": r.get("feed_url") in mine} for r in rows]}

    @app.post("/api/podcasts")
    def add_podcast(p: dict = Body(...)):
        url = (p.get("feed_url") or "").strip()
        if not url and p.get("title"):  # Apple ne donne pas le flux (Radio France…) : on le retrouve ailleurs
            url = sources.find_feed(p["title"], p.get("itunes_id"), core.settings()) or ""
            if not url:
                raise HTTPException(404, "flux RSS introuvable pour ce podcast (Apple ne le publie pas). Collez l'adresse du flux si vous l'avez.")
        if not url.startswith("http"):
            raise HTTPException(400, "adresse de flux RSS invalide")
        db.x("INSERT OR IGNORE INTO podcasts(feed_url, title, image) VALUES(?,?,?)",
             (url, p.get("title"), p.get("image")))
        pid = db.one("SELECT id FROM podcasts WHERE feed_url=?", (url,))["id"]
        n = sources.refresh_podcast(db, pid)
        if p.get("auto_dl"):
            db.x("UPDATE podcasts SET auto_dl=? WHERE id=?", (int(p["auto_dl"]), pid))
            core.poddl.auto()
        row = db.one("SELECT * FROM podcasts WHERE id=?", (pid,))
        if n == 0 and row.get("error"):
            raise HTTPException(502, f"flux illisible : {row['error']}")
        return row

    @app.patch("/api/podcasts/{pid}")
    def patch_podcast(pid: int, body: dict = Body(...)):
        if "auto_dl" in body:
            db.x("UPDATE podcasts SET auto_dl=? WHERE id=?", (max(0, min(50, int(body["auto_dl"] or 0))), pid))
            core.poddl.auto()
        return db.one("SELECT * FROM podcasts WHERE id=?", (pid,))

    @app.post("/api/podcasts/{pid}/download")
    def pod_download(pid: int, body: dict = Body(...)):
        core.poddl.enqueue(pid, body["guid"])
        return db.one("SELECT guid, dl, local_file FROM episodes WHERE podcast_id=? AND guid=?", (pid, body["guid"]))

    @app.delete("/api/podcasts/{pid}/download")
    def pod_download_del(pid: int, guid: str):
        core.poddl.remove(pid, guid)
        return {"ok": True}

    @app.get("/api/podcasts/{pid}/audio")
    def pod_audio(pid: int, guid: str):
        e = db.one("SELECT local_file, title FROM episodes WHERE podcast_id=? AND guid=? AND dl='done'", (pid, guid))
        if not e or not e["local_file"]:
            raise HTTPException(404)
        f = core.poddl.root / e["local_file"]
        return FileResponse(f, media_type="audio/mp4" if f.suffix in (".m4a", ".aac") else "audio/mpeg")

    @app.delete("/api/podcasts/{pid}")
    def del_podcast(pid: int):
        for e in db.q("SELECT guid FROM episodes WHERE podcast_id=? AND local_file IS NOT NULL", (pid,)):
            core.poddl.remove(pid, e["guid"])
        db.x("DELETE FROM episodes WHERE podcast_id=?", (pid,))
        db.x("DELETE FROM podcasts WHERE id=?", (pid,))
        return {"ok": True}

    @app.post("/api/podcasts/{pid}/refresh")
    def refresh_pod(pid: int):
        return {"episodes": sources.refresh_podcast(db, pid)}

    @app.get("/api/podcasts/{pid}/episodes")
    def episodes(pid: int, limit: int = 100):
        rows = db.q("SELECT * FROM episodes WHERE podcast_id=? ORDER BY published DESC LIMIT ?", (pid, limit))
        prog = {p["item"]: p for p in db.q("SELECT * FROM progress WHERE item LIKE ?", (f"ep:{pid}:%",))}
        for r in rows:
            r["progress"] = prog.get(f"ep:{pid}:{r['guid']}")
        return rows

    @app.get("/api/episodes/latest")
    def latest_episodes(limit: int = 30):
        rows = db.q("SELECT e.*, p.title podcast_title, p.image podcast_image FROM episodes e "
                    "JOIN podcasts p ON p.id=e.podcast_id ORDER BY e.published DESC LIMIT ?", (limit,))
        prog = {p["item"]: p for p in db.q("SELECT * FROM progress WHERE item LIKE 'ep:%'")}
        for r in rows:
            r["progress"] = prog.get(f"ep:{r['podcast_id']}:{r['guid']}")
        return rows

    # ------------------------------------------------------------ reprise de lecture
    @app.put("/api/progress")
    def put_progress(p: dict = Body(...)):
        meta = p.get("meta")
        db.x("INSERT INTO progress(item,position,duration,done,updated,meta) VALUES(?,?,?,?,?,?) "
             "ON CONFLICT(item) DO UPDATE SET position=excluded.position, duration=excluded.duration, "
             "done=excluded.done, updated=excluded.updated, meta=COALESCE(excluded.meta, progress.meta)",
             (p["item"], float(p.get("position") or 0), p.get("duration"), 1 if p.get("done") else 0, time.time(),
              json.dumps(meta, ensure_ascii=False) if isinstance(meta, dict) else None))
        return {"ok": True}

    @app.get("/api/progress")
    def get_progress(item: str):
        return db.one("SELECT item, position, duration, done, updated FROM progress WHERE item=?", (item,)) or {}

    @app.get("/api/progress/recent")
    def recent_progress(limit: int = 6):
        """Écoutes commencées et pas finies (podcasts, enregistrements) : reprise depuis n'importe quel appareil."""
        out = []
        for p in db.q("SELECT * FROM progress WHERE done=0 AND meta IS NOT NULL AND position>30 AND updated>? "
                      "ORDER BY updated DESC LIMIT ?", (time.time() - 30 * 86400, max(1, min(30, limit)))):
            try:
                p["meta"] = json.loads(p["meta"])
            except ValueError:
                continue
            if p["item"].startswith("rec:") and not db.one("SELECT 1 FROM recordings WHERE id=? AND status='done'",
                                                           (int(p["item"][4:]),)):
                continue
            out.append(p)
        return out

    # ------------------------------------------------------------ recherche dans toute l'app
    def _norm(s: str | None) -> str:
        import unicodedata
        s = unicodedata.normalize("NFKD", s or "")
        return "".join(c for c in s if not unicodedata.combining(c)).lower()

    @app.get("/api/search")
    def search(q: str, limit: int = 20):
        words = [w for w in _norm(q).split() if w]
        if not words:
            return {"stations": [], "shows": [], "podcasts": [], "episodes": [], "recordings": []}
        hit = lambda *xs: all(w in _norm(" ".join(x or "" for x in xs)) for w in words)  # noqa: E731
        now = time.time()
        sts = [s for s in db.q("SELECT * FROM stations ORDER BY favorite DESC, position, name") if hit(s["name"], s.get("tags"))]
        names = {s["id"]: s for s in db.q("SELECT id, name, favicon, logo, logo_file, logo_custom FROM stations")}
        shows, seen = [], set()
        for g in db.q("SELECT station_id, start, end, title, subtitle, hosts, description, image FROM guide "
                      "WHERE end>? AND start<? ORDER BY start", (now - 86400, now + 8 * 86400)):
            if g["station_id"] in names and hit(g["title"], g["subtitle"], g["hosts"]):
                key = (g["station_id"], _norm(g["title"]))
                if key in seen and g["start"] > now:  # une émission quotidienne : seulement sa prochaine diffusion
                    continue
                seen.add(key)
                st = names[g["station_id"]]
                g["station_name"] = st["name"]
                g["station_art"] = st.get("logo_custom") or st.get("logo_file") or st.get("logo") or st.get("favicon")
                shows.append(g)
        shows.sort(key=lambda g: (g["end"] < now, abs(g["start"] - now)))
        pods = [p for p in db.q("SELECT id, title, author, image FROM podcasts") if hit(p["title"], p["author"])]
        eps = [e for e in db.q("SELECT e.podcast_id, e.guid, e.title, e.published, e.audio_url, e.duration, e.image, e.local_file, "
                               "p.title podcast_title, p.image podcast_image FROM episodes e JOIN podcasts p ON p.id=e.podcast_id "
                               "ORDER BY e.published DESC LIMIT 3000") if hit(e["title"], e["podcast_title"])]
        recs = [r for r in db.q("SELECT r.*, s.name station_name FROM recordings r LEFT JOIN stations s ON s.id=r.station_id "
                                "WHERE r.status IN ('done','scheduled','recording') ORDER BY r.start DESC LIMIT 2000")
                if hit(r["title"], r["station_name"])]
        return {"stations": [enrich(s) for s in sts[:limit]], "shows": shows[:limit], "podcasts": pods[:limit],
                "episodes": eps[:limit], "recordings": recs[:limit]}

    # ------------------------------------------------------------ partage d'un extrait
    @app.post("/api/clips")
    def make_clip(body: dict = Body(...), request: Request = None):
        st = station_or_404(body["station_id"])
        start, end = float(body["start"]), float(body["end"])
        if not 5 <= end - start <= 600:
            raise HTTPException(400, "extrait de 5 s à 10 min")
        token = uuid.uuid4().hex[:16]
        title = (body.get("title") or st["name"])[:150]
        out = core.data / "clips" / f"{token}.m4a"
        if not core.recorder.clip(st["id"], start, end, out, title):
            raise HTTPException(409, "ce passage n'est plus (ou pas encore) dans le tampon")
        clips = db.get("clips", []) or []
        clips.append({"token": token, "title": title, "station": st["name"], "start": start, "end": end, "created": time.time()})
        # ménage : 30 jours, 200 extraits au plus
        keep = [c for c in clips if time.time() - c["created"] < 30 * 86400][-200:]
        for c in clips:
            if c not in keep:
                (core.data / "clips" / f"{c['token']}.m4a").unlink(missing_ok=True)
        db.set("clips", keep)
        base = core.settings().get("base_url") or str(request.base_url).rstrip("/")
        return {"token": token, "url": f"{base}/clip/{token}", "audio": f"{base}/clip/{token}.m4a", "title": title}

    @app.get("/clip/{token}.m4a", include_in_schema=False)
    def clip_audio(token: str):
        if not re.fullmatch(r"[0-9a-f]{16}", token):
            raise HTTPException(404)
        f = core.data / "clips" / f"{token}.m4a"
        if not f.exists():
            raise HTTPException(404, "extrait expiré")
        c = next((c for c in db.get("clips", []) or [] if c["token"] == token), {})
        return FileResponse(f, media_type="audio/mp4", filename=f"{c.get('title') or 'extrait'}.m4a"[:120])

    @app.get("/clip/{token}", include_in_schema=False)
    def clip_page(token: str):
        c = next((c for c in db.get("clips", []) or [] if c["token"] == token), None)
        if not c or not (core.data / "clips" / f"{token}.m4a").exists():
            raise HTTPException(404, "extrait expiré")
        when = time.strftime("%d/%m/%Y à %H:%M", time.localtime(c["start"]))
        html = (f"<!doctype html><html lang=fr><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                f"<title>{escape(c['title'])}</title><body style='font:16px system-ui;background:#0d0f16;color:#f3efe6;"
                f"display:grid;place-items:center;min-height:90vh;margin:0'><div style='max-width:520px;padding:24px'>"
                f"<p style='color:#f2b44c;letter-spacing:.1em;font-size:12px;text-transform:uppercase'>Extrait radio · Onderra</p>"
                f"<h1 style='font:600 26px Georgia,serif;margin:0 0 6px'>{escape(c['title'])}</h1>"
                f"<p style='color:#9a9aa8;margin:0 0 18px'>{escape(c['station'])} · {when} · {int(c['end'] - c['start'])} s</p>"
                f"<audio controls src='{token}.m4a' style='width:100%'></audio>"
                f"<p><a href='{token}.m4a' download style='color:#f2b44c'>Télécharger</a></p></div></body></html>")
        return Response(html, media_type="text/html")

    # ------------------------------------------------------------ réveil sur une enceinte (Music Assistant)
    @app.get("/api/alarms")
    def get_alarms():
        return db.get("alarms", []) or []

    @app.put("/api/alarms")
    def put_alarms(alarms: list[dict] = Body(...), request: Request = None):
        base = core.settings().get("base_url") or str(request.base_url).rstrip("/")
        clean = []
        for a in alarms:
            if not re.fullmatch(r"\d{2}:\d{2}", a.get("time") or "") or not a.get("entity_id") or not a.get("station_id"):
                raise HTTPException(400, "réveil incomplet : heure, radio et enceinte")
            clean.append({"id": a.get("id") or uuid.uuid4().hex[:8], "time": a["time"], "days": a.get("days") or "01234",
                          "station_id": a["station_id"], "entity_id": a["entity_id"], "enabled": bool(a.get("enabled", True)),
                          "volume": max(5, min(100, int(a.get("volume") or 30))), "fade": bool(a.get("fade", True)),
                          "base": base, "last": a.get("last")})
        db.set("alarms", clean)
        return clean

    def fire_alarm(a: dict) -> None:
        st = db.one("SELECT name FROM stations WHERE id=?", (a["station_id"],))
        core.tuners.want(a["station_id"], "alarm", time.time() + 3600)
        with core._act("alarm", f"Réveil : {st['name'] if st else a['station_id']} sur {a['entity_id']}") as act:
            start = 0.12 if a.get("fade") else a["volume"] / 100
            try:
                ha_call("POST", "/api/services/media_player/volume_set", {"entity_id": a["entity_id"], "volume_level": start})
            except HTTPException:
                pass
            url = f"{a['base']}/api/stations/{a['station_id']}/stream.ts"
            try:
                ha_call("POST", "/api/services/music_assistant/play_media",
                        {"entity_id": a["entity_id"], "media_id": url, "media_type": "radio", "enqueue": "replace"})
            except HTTPException:
                ha_call("POST", "/api/services/media_player/play_media",
                        {"entity_id": a["entity_id"], "media_content_id": url, "media_content_type": "music"})
            if a.get("fade"):  # le son monte doucement sur 3 minutes
                steps = 12
                for i in range(1, steps + 1):
                    if core._stop.wait(15):
                        return
                    lvl = start + (a["volume"] / 100 - start) * i / steps
                    try:
                        ha_call("POST", "/api/services/media_player/volume_set", {"entity_id": a["entity_id"], "volume_level": round(lvl, 2)})
                    except HTTPException:
                        break
            act.result = "lancé"

    def alarm_loop() -> None:
        while not core._stop.wait(20):
            try:
                lt = time.localtime()
                hhmm, wd, day = time.strftime("%H:%M", lt), str(lt.tm_wday), time.strftime("%Y%m%d", lt)
                alarms = db.get("alarms", []) or []
                changed = False
                for a in alarms:
                    if a.get("enabled") and a["time"] == hhmm and wd in a.get("days", "") and a.get("last") != day:
                        a["last"] = day
                        changed = True
                        threading.Thread(target=lambda a=a: _safe(fire_alarm, a), daemon=True).start()
                    # préchargement 2 min avant : le tampon est prêt quand l'enceinte démarre
                    h, m = map(int, a["time"].split(":"))
                    t0 = time.mktime(lt[:3] + (h, m, 0) + lt[6:])
                    if a.get("enabled") and wd in a.get("days", "") and 0 < t0 - time.time() < 150:
                        core.tuners.want(a["station_id"], "alarm", t0 + 600)
                if changed:
                    db.set("alarms", alarms)
            except Exception:  # pragma: no cover
                log.exception("réveil")

    def _safe(fn, *args):
        try:
            fn(*args)
        except Exception as e:  # pragma: no cover
            log.warning("réveil : %s", e)
            core.notify("Onderra : réveil raté", str(e)[:200])

    if background:
        threading.Thread(target=alarm_loop, name="alarms", daemon=True).start()

    @app.post("/api/stations/{sid}/logo/refresh")
    def refresh_logo(sid: str):
        st = station_or_404(sid)
        return {"logo": artwork.resolve_station_logo(db, st)}

    # ------------------------------------------------------------ flux continu (Music Assistant, VLC…)
    @app.get("/api/stations/{sid}/live-raw")
    def live_raw(sid: str):
        """Réponse brute de radiofrance.fr (pour vérifier la lecture des champs)."""
        st = station_or_404(sid)
        if st.get("guide_provider") != "radiofrance" or not st.get("guide_ref"):
            raise HTTPException(404, "pas une radio de Radio France")
        raw = rflive.fetch_raw(st["guide_ref"])
        return {"raw": raw, "parsed": rflive.parse(raw) if raw else None,
                "probe": None if raw else rflive.probe(st["guide_ref"])}

    @app.get("/api/stations/{sid}/tunein-raw")
    def tunein_raw(sid: str):
        """Réponse brute de TuneIn pour cette radio (vérification de la lecture)."""
        from . import tunein
        st = station_or_404(sid)
        gid = db.get(f"tunein:{sid}") or tunein.search(st["name"])
        if not gid:
            with tunein._client() as c:
                return {"id": None, "candidates": tunein.candidates(st["name"], c, False)[:15]}
        raw = tunein.schedule_raw(gid)
        from zoneinfo import ZoneInfo
        return {"id": gid, "parsed": tunein.parse_schedule(raw, ZoneInfo(core.settings().get("timezone") or "Europe/Paris"))[:10],
                "raw": raw}

    @app.get("/api/stations/{sid}/stream.ts")
    def stream(sid: str, at: float | None = None):
        """Flux audio continu depuis le tampon, à partir de l'heure « at » (ou du direct)."""
        station_or_404(sid)
        core.tuners.touch(sid)
        core.tuners.tick()

        def gen():
            start = at if at else time.time() - 20
            last_seq = None
            idle = 0.0
            while idle < 90:
                core.tuners.touch(sid)
                if last_seq is None:
                    segs = core.tuners.segments(sid, start=start)
                else:
                    segs = db.q("SELECT seq,file,start,duration,disc FROM segments WHERE station_id=? AND seq>? "
                                "ORDER BY seq", (sid, last_seq))
                if not segs:
                    time.sleep(1.0)
                    idle += 1.0
                    continue
                idle = 0.0
                for sg in segs:
                    try:
                        yield (core.tuners.root / sg["file"]).read_bytes()
                    except FileNotFoundError:
                        pass
                    last_seq = sg["seq"]
        from fastapi.responses import StreamingResponse
        return StreamingResponse(gen(), media_type="video/mp2t", headers={"Cache-Control": "no-cache"})

    @app.get("/stations.m3u")
    def m3u(request: Request):
        base = core.settings().get("base_url") or str(request.base_url).rstrip("/")
        lines = ["#EXTM3U"]
        for st in db.q("SELECT * FROM stations WHERE favorite=1 ORDER BY position, name"):
            logo = st.get("logo_custom") or st.get("logo_file") or st.get("logo") or st.get("favicon") or ""
            if logo.startswith("api/"):
                logo = f"{base}/{logo}"
            lines.append(f'#EXTINF:-1 tvg-logo="{logo}",{st["name"]}')
            lines.append(f"{base}/api/stations/{st['id']}/stream.ts")
        for r in myradio.load(db):
            lines.append(f'#EXTINF:-1,{r["name"]}')
            lines.append(f"{base}/api/myradio/{r['id']}/stream.mp3")
        return Response("\n".join(lines) + "\n", media_type="audio/x-mpegurl")

    # ------------------------------------------------------------ Plex (chaînes, programme, bibliothèque)
    plex_streams: set = set()

    def plex_base(request: Request) -> str:
        return str(request.base_url).rstrip("/")   # adresse par laquelle Plex ou Dispatcharr nous joint

    @app.get("/plex/playlist.m3u")
    def plex_playlist(request: Request):
        return Response(plex.playlist(db, plex_base(request)), media_type="audio/x-mpegurl")

    @app.get("/plex/guide.xml")
    def plex_guide(request: Request):
        return Response(plex.guide(db, plex_base(request)), media_type="application/xml")

    def plex_info(cid: str):
        """Fonction qui donne les textes de l'image du moment ; 404 si la chaîne n'existe pas."""
        if cid.startswith("my-"):
            r = myradio.get(db, cid[3:])
            if not r:
                raise HTTPException(404, "chaîne inconnue")
            return r, lambda title: {"name": r["name"], "title": title or r["name"]}
        station_or_404(cid)
        return None, lambda waiting: plex.station_info(enrich(station_or_404(cid)), time.time(), core.recorder.tz(), waiting)

    @app.get("/plex/image/{cid}.jpg")
    def plex_image(cid: str):
        _, info = plex_info(cid)
        return Response(plex.render(info(""), core.data), media_type="image/jpeg", headers={"Cache-Control": "no-cache"})

    @app.get("/plex/logo/{cid}.png")
    def plex_logo(cid: str):
        c = next((c for c in plex.channels(db) if c["id"] == cid), None)
        if not c:
            raise HTTPException(404, "chaîne inconnue")
        return Response(plex.logo_png(c, core.data), media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/plex/live/{cid}.ts")
    async def plex_live(cid: str):
        from fastapi.responses import StreamingResponse
        from starlette.concurrency import run_in_threadpool
        radio, info = await run_in_threadpool(plex_info, cid)
        if len(plex_streams) >= plex.MAX_STREAMS:
            raise HTTPException(503, "trop de chaînes lues en même temps")
        slot = object()
        plex_streams.add(slot)
        try:
            ch = await run_in_threadpool(plex.Channel, core, info, None if radio else cid, radio)
        except BaseException:
            plex_streams.discard(slot)
            raise

        async def gen():
            try:
                while chunk := await run_in_threadpool(ch.read):
                    yield chunk
            finally:
                plex_streams.discard(slot)
                ch.close()
        # « identity » : jamais compressé à la volée, ce qui retarderait la vidéo
        return StreamingResponse(gen(), media_type="video/mp2t", headers={"Cache-Control": "no-cache", "Content-Encoding": "identity"})

    @app.get("/api/plex")
    def plex_status():
        files = db.get(plex.MANIFEST, {}) or {}
        return {"channels": [{k: c[k] for k in ("id", "name", "number", "group")} for c in plex.channels(db)],
                "library": bool(core.settings().get("plex_library")), "files": len(files), "streams": len(plex_streams)}

    # ------------------------------------------------------------ Ma radio
    @app.get("/api/myradio")
    def myradio_list():
        return [{**r, "queue": myradio.resolve(db, r)} for r in myradio.load(db)]

    @app.put("/api/myradio")
    def myradio_put(radios: list[dict] = Body(...)):
        myradio.save(db, radios)
        return myradio_list()

    @app.get("/api/myradio/{rid}/stream.mp3")
    def myradio_stream(rid: str):
        r = myradio.get(db, rid)
        if not r:
            raise HTTPException(404)
        from fastapi.responses import StreamingResponse
        return StreamingResponse(myradio.stream(core, r), media_type="audio/mpeg", headers={"Cache-Control": "no-cache"})

    # ------------------------------------------------------------ Music Assistant (via Home Assistant)
    def ha_call(method: str, path: str, body: dict | None = None):
        s = core.settings()
        if not s.get("ha_url") or not s.get("ha_token"):
            raise HTTPException(400, "Home Assistant non configuré (Réglages › Music Assistant)")
        import httpx
        try:
            r = httpx.request(method, s["ha_url"].rstrip("/") + path, json=body, timeout=20,
                              headers={"Authorization": f"Bearer {s['ha_token']}"})
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Home Assistant injoignable : {e}")
        if r.status_code >= 400:
            raise HTTPException(502, f"Home Assistant : {r.status_code} {r.text[:200]}")
        return r.json() if r.content else None

    @app.get("/api/cast/players")
    def cast_players():
        states = ha_call("GET", "/api/states")
        players = []
        for e in states:
            if not e["entity_id"].startswith("media_player."):
                continue
            a = e.get("attributes", {})
            mass = "mass_player_type" in a or a.get("app_id") == "music_assistant"
            players.append({"entity_id": e["entity_id"], "name": a.get("friendly_name") or e["entity_id"],
                            "state": e["state"], "music_assistant": mass,
                            "playing": a.get("media_title") if e["state"] == "playing" else None})
        players.sort(key=lambda p: (not p["music_assistant"], p["state"] == "unavailable", p["name"].lower()))
        return players

    @app.post("/api/cast")
    def cast(body: dict = Body(...), request: Request = None):
        """Envoie une radio (avec retour en arrière), un enregistrement ou un épisode vers une enceinte."""
        ents = [e for e in (body.get("entity_ids") or [body.get("entity_id")]) if e]
        if not ents:
            raise HTTPException(400, "enceinte manquante")
        entity = ents[0]
        base = core.settings().get("base_url") or str(request.base_url).rstrip("/")
        kind = body.get("kind", "live")
        if kind == "live":
            sid = body["station_id"]
            station_or_404(sid)
            at = body.get("at")
            url = f"{base}/api/stations/{sid}/stream.ts" + (f"?at={float(at):.1f}" if at else "")
            media_type = "radio"
        elif kind == "rec":
            url = f"{base}/media/{db.get('feed_token')}/{int(body['rec_id'])}.m4a"
            media_type = "track"
        else:
            url = body["url"]
            media_type = "track"
        players = {p["entity_id"]: p for p in cast_players()}
        p = players.get(entity)
        if not p or any(e not in players for e in ents):
            raise HTTPException(404, "enceinte inconnue")
        others = ents[1:]
        ma_others = [e for e in others if players[e]["music_assistant"]]
        if p["music_assistant"] and ma_others:
            # Music Assistant joue le même son, calé, sur toutes les enceintes du groupe
            try:
                ha_call("POST", "/api/services/media_player/join", {"entity_id": entity, "group_members": ma_others})
            except HTTPException:
                pass  # enceintes de familles différentes : chacune jouera pour soi
        solo = [e for e in others if not (p["music_assistant"] and e in ma_others)]
        for e in solo:
            q = players[e]
            if q["music_assistant"]:
                ha_call("POST", "/api/services/music_assistant/play_media",
                        {"entity_id": e, "media_id": url, "media_type": media_type, "enqueue": "replace"})
            else:
                ha_call("POST", "/api/services/media_player/play_media",
                        {"entity_id": e, "media_content_id": url, "media_content_type": "music"})
        if p["music_assistant"]:
            ha_call("POST", "/api/services/music_assistant/play_media",
                    {"entity_id": entity, "media_id": url, "media_type": media_type, "enqueue": "replace"})
        else:
            ha_call("POST", "/api/services/media_player/play_media",
                    {"entity_id": entity, "media_content_id": url, "media_content_type": "music"})
        names = [players[e]["name"] for e in ents]
        return {"ok": True, "url": url, "player": " + ".join(names), "synced": bool(p["music_assistant"] and ma_others)}

    @app.post("/api/cast/control")
    def cast_control(body: dict = Body(...)):
        action = body.get("action")
        if action not in ("media_pause", "media_play", "media_stop", "volume_up", "volume_down"):
            raise HTTPException(400, "action inconnue")
        ha_call("POST", f"/api/services/media_player/{action}", {"entity_id": body["entity_id"]})
        return {"ok": True}

    # ------------------------------------------------------------ web app
    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/sw.js", include_in_schema=False)
    def sw():
        body = (STATIC / "sw.js").read_text().replace("__VERSION__", __version__)
        return Response(body, media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    @app.get("/healthz", include_in_schema=False)
    def health():
        return JSONResponse({"ok": True, "version": __version__})

    app.mount("/", StaticFiles(directory=STATIC), name="static")
    return app
