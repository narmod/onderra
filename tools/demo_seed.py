"""Données de démonstration pour les captures (fausse radio locale, grilles fictives).

    python tools/demo_seed.py http://127.0.0.1:8790 http://127.0.0.1:8901/stream /tmp/data
"""
import json
import sqlite3
import sys
import time
import urllib.request

base, stream, data = sys.argv[1], sys.argv[2], sys.argv[3]


def call(method, path, body=None):
    req = urllib.request.Request(base + "/api/" + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())


stations = [("demo-inter", "France Inter"), ("demo-fip", "FIP"), ("demo-culture", "France Culture"),
            ("demo-nova", "Radio Nova"), ("demo-tsf", "TSF Jazz"), ("demo-meuh", "Radio Meuh")]
for sid, name in stations:
    call("POST", "stations", {"id": sid, "name": name, "url": f"{stream}?{sid}", "separate": True})
call("PATCH", "stations/demo-inter", {"always_buffer": 1})
for sid, _ in stations[:3]:
    call("POST", f"stations/{sid}/tune")

now = time.time()
day0 = now - (now % 3600) - 3 * 3600
grids = {
    "demo-inter": [("Le 7/9", "Les invités de la matinale", 7, 2), ("Le grand face-à-face", "Débat du samedi", 12, 1),
                   ("La terre au carré", "Science et environnement", 13.5, 1.5), ("Le masque et la plume", "Critique cinéma et livres", 20, 1)],
    "demo-fip": [("Club Jazzafip", "", 19, 2), ("Fip Tape", "Mix d'invités", 22, 1)],
    "demo-culture": [("Les Matins", "Grand entretien", 7, 2), ("Affaires sensibles", "Récit documentaire", 15, 1)],
}
db = sqlite3.connect(f"{data}/onderra.db")
import datetime as dt
midnight = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
for sid, items in grids.items():
    # remplir la journée : émission courante + suites
    h = now - 40 * 60
    cur = [("En direct de la maison ronde", "Magazine", (h - midnight) / 3600, 1.5)]
    for title, sub, start, length in items + cur:
        s = midnight + start * 3600
        db.execute("INSERT OR REPLACE INTO guide(station_id,start,end,title,subtitle,source) VALUES(?,?,?,?,?,?)", (sid, s, s + length * 3600, title, sub, "demo"))
db.execute("INSERT OR REPLACE INTO nowplaying(station_id,at,title) VALUES(?,?,?)", ("demo-fip", now - 60, "Nina Simone – Feeling Good"))
db.execute("INSERT OR REPLACE INTO nowplaying(station_id,at,title) VALUES(?,?,?)", ("demo-tsf", now - 60, "Chet Baker – Almost Blue"))
db.execute("INSERT INTO podcasts(id,feed_url,title,author,image) VALUES(1,'https://exemple/rss','Les Pieds sur terre','France Culture',NULL)")
for i, t in enumerate(["Voisins de palier", "Le dernier bal", "La maison du bout du monde"]):
    db.execute("INSERT INTO episodes(podcast_id,guid,title,published,audio_url,duration,description,image) VALUES(1,?,?,?,?,?,?,NULL)", (f"g{i}", t, now - i * 86400, "https://exemple/a.mp3", 1680, ""))
db.execute("INSERT INTO progress(item,position,duration,done,updated,meta) VALUES('ep:1:g1', 600, 1680, 0, ?, ?)", (now, json.dumps({'kind': 'episode', 'url': 'https://exemple/a.mp3', 'title': 'Histoires de voisins', 'sub': 'Les Pieds sur terre'})))
db.commit()
wd = str(dt.datetime.now().weekday())
call("POST", "shows", {"station_id": "demo-tsf", "title": "Jazz à la maison", "days": "56", "start": "18:00", "duration": 60, "record": True})
call("POST", "shows", {"station_id": "demo-inter", "title": "Le masque et la plume", "days": "6", "start": "20:00", "duration": 60, "record": True, "keep": 20})
print("ok")
