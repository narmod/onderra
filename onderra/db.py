"""SQLite : un seul fichier dans /data, accès protégé par un verrou."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS stations (
  id TEXT PRIMARY KEY,            -- uuid radio-browser ou 'custom-…'
  name TEXT NOT NULL,
  url TEXT NOT NULL,
  homepage TEXT, favicon TEXT, country TEXT, tags TEXT, codec TEXT, bitrate INTEGER,
  favorite INTEGER DEFAULT 0,
  position INTEGER DEFAULT 0,
  always_buffer INTEGER DEFAULT 0, -- tampon permanent (retour en arrière dès l'ouverture)
  guide_provider TEXT,             -- 'radiofrance' | 'spi' | NULL
  guide_ref TEXT,                  -- code station Radio France ou URL SPI
  last_played REAL,
  created REAL
);
CREATE TABLE IF NOT EXISTS segments (
  station_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  file TEXT NOT NULL,
  start REAL NOT NULL,            -- heure murale (epoch) du début
  duration REAL NOT NULL,
  disc INTEGER DEFAULT 0,         -- 1 = rupture avant ce segment (reconnexion)
  PRIMARY KEY (station_id, seq)
);
CREATE INDEX IF NOT EXISTS seg_time ON segments(station_id, start);
CREATE TABLE IF NOT EXISTS shows (       -- grille perso + émissions préférées
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  station_id TEXT NOT NULL,
  title TEXT NOT NULL,
  days TEXT NOT NULL,              -- '0123456' (lundi = 0)
  start TEXT NOT NULL,             -- 'HH:MM'
  duration INTEGER NOT NULL,       -- minutes
  favorite INTEGER DEFAULT 1,      -- préchargement du tampon
  record INTEGER DEFAULT 0,        -- enregistrement automatique
  keep INTEGER DEFAULT 10,         -- nombre d'épisodes gardés
  created REAL
);
CREATE TABLE IF NOT EXISTS recordings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  station_id TEXT NOT NULL,
  show_id INTEGER,
  title TEXT NOT NULL,
  start REAL NOT NULL,
  end REAL NOT NULL,
  status TEXT DEFAULT 'scheduled', -- scheduled | recording | exporting | done | failed
  file TEXT, size INTEGER, error TEXT,
  created REAL,
  UNIQUE (show_id, start)
);
CREATE TABLE IF NOT EXISTS guide (
  station_id TEXT NOT NULL,
  start REAL NOT NULL,
  end REAL NOT NULL,
  title TEXT NOT NULL,
  subtitle TEXT, url TEXT, image TEXT,
  source TEXT,
  PRIMARY KEY (station_id, start)
);
CREATE TABLE IF NOT EXISTS nowplaying (
  station_id TEXT NOT NULL,
  at REAL NOT NULL,
  title TEXT NOT NULL,
  PRIMARY KEY (station_id, at)
);
CREATE TABLE IF NOT EXISTS podcasts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  feed_url TEXT UNIQUE NOT NULL,
  title TEXT, author TEXT, image TEXT, description TEXT,
  updated REAL, error TEXT
);
CREATE TABLE IF NOT EXISTS episodes (
  podcast_id INTEGER NOT NULL,
  guid TEXT NOT NULL,
  title TEXT, published REAL, audio_url TEXT, duration REAL, description TEXT, image TEXT,
  PRIMARY KEY (podcast_id, guid)
);
CREATE TABLE IF NOT EXISTS stream_meta (  -- métadonnées ICY reçues pendant l'écoute (titres, marqueurs de pub)
  station_id TEXT NOT NULL, at REAL NOT NULL, k TEXT NOT NULL, v TEXT
);
CREATE INDEX IF NOT EXISTS stream_meta_t ON stream_meta(station_id, at);
CREATE TABLE IF NOT EXISTS ad_jingles (    -- empreintes sonores des jingles de pub, apprises sur une page marquée
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  station_id TEXT NOT NULL, kind TEXT NOT NULL,  -- start | end
  file TEXT NOT NULL, offset REAL NOT NULL,      -- position de la limite de la pub dans l'empreinte (s)
  rec_id INTEGER, hits INTEGER DEFAULT 0, created REAL
);
CREATE TABLE IF NOT EXISTS progress (   -- reprise de lecture
  item TEXT PRIMARY KEY,                -- 'ep:<podcast>:<guid>' | 'rec:<id>'
  position REAL, duration REAL, done INTEGER DEFAULT 0, updated REAL
);
"""


# colonnes ajoutées après la 0.1.0
MIGRATIONS = [
    ("stations", "logo", "TEXT"),          # logo officiel trouvé (Wikidata, site de la radio)
    ("stations", "logo_checked", "REAL"),  # date de la dernière recherche
    ("nowplaying", "image", "TEXT"),       # pochette du morceau
    ("nowplaying", "artist_image", "TEXT"),
    ("guide", "description", "TEXT"),      # résumé de l'émission
    ("guide", "hosts", "TEXT"),            # présentateurs / producteurs
    ("stations", "sources", "TEXT"),
    ("recordings", "via", "TEXT"),
    ("stations", "source_mode", "TEXT"),
    ("stations", "logo_custom", "TEXT"),          # logo choisi à la main (data/images)
    ("stations", "logo_file", "TEXT"),            # copie locale du logo trouvé (data/images)          # NULL = automatique (priorité des flux), « fixed » = source de la fiche
    ("podcasts", "auto_dl", "INTEGER DEFAULT 0"),   # garder les N derniers épisodes téléchargés
    ("episodes", "local_file", "TEXT"),            # épisode téléchargé (data/podcasts/…)
    ("episodes", "dl", "TEXT"),
    ("stations", "hidden", "INTEGER DEFAULT 0"),          # masquée des listes (Écouter, Grilles, zapping)
    ("stations", "kbps", "INTEGER"),                       # qualité du tampon propre à la radio (NULL = réglage général)
    ("stations", "margin_before", "INTEGER DEFAULT 0"),   # minutes ajoutées avant chaque enregistrement
    ("stations", "margin_after", "INTEGER DEFAULT 0"),    # minutes ajoutées après
    ("progress", "meta", "TEXT"),
    ("recordings", "ads", "TEXT"),           # coupures de pub (JSON : start, end, source, on)
    ("recordings", "file_orig", "TEXT"),     # original avant coupe-pub (gardé quelques jours)
    ("recordings", "ads_state", "TEXT"),     # NULL | done : … | error : …                          # titre, image, adresse : reprise sur un autre appareil                    # queued | downloading | done | error: …        # sources réellement utilisées : web, dab, fm, sport       # toutes les sources de la radio (JSON), url = celle en service
]


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            for table, col, decl in MIGRATIONS:
                cols = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
                if col not in cols:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

    def q(self, sql: str, args: tuple | list = ()) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple | list = ()) -> dict[str, Any] | None:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def x(self, sql: str, args: tuple | list = ()) -> int:
        with self.lock:
            cur = self.conn.execute(sql, args)
            return cur.lastrowid or cur.rowcount

    def many(self, sql: str, rows: list) -> None:
        with self.lock:
            self.conn.execute("BEGIN")
            try:
                self.conn.executemany(sql, rows)
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    # réglages clé/valeur (JSON)
    def get(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT v FROM kv WHERE k=?", (key,))
        return json.loads(row["v"]) if row else default

    def set(self, key: str, value: Any) -> None:
        self.x("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
               (key, json.dumps(value)))
