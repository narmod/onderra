import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from onderra.main import create_app  # noqa: E402
from onderra.recorder import occurrences  # noqa: E402
from onderra.sources import guess_radiofrance, parse_iso_duration, parse_spi  # noqa: E402

PORT = 8931


@pytest.fixture(scope="module")
def station():
    import fake_station
    srv = fake_station.serve(PORT)
    yield f"http://127.0.0.1:{PORT}/stream"
    srv.shutdown()


@pytest.fixture()
def client(tmp_path):
    app = create_app(tmp_path, background=False)
    with TestClient(app) as c:
        c.core = app.state.core
        yield c
        app.state.core.tuners.shutdown()


def wait_segments(core, sid, n, timeout=40):
    t0 = time.time()
    while time.time() - t0 < timeout:
        core.tuners.tick()
        if len(core.tuners.segments(sid)) >= n:
            return
        time.sleep(0.5)
    raise AssertionError("pas de segments")


def test_buffer_playlist_and_clip(client, station):
    st = client.post("/api/stations", json={"id": "custom-t", "name": "Test", "url": station}).json()
    assert st["favorite"] == 1
    assert client.get("/api/stations/custom-t/live.m3u8").status_code == 425
    client.post("/api/stations/custom-t/tune")
    wait_segments(client.core, "custom-t", 3)
    pl = client.get("/api/stations/custom-t/live.m3u8").text
    assert "#EXT-X-PROGRAM-DATE-TIME" in pl and "seg/1.ts" in pl
    b = client.get("/api/stations/custom-t/buffer").json()
    assert b["running"] and b["live"] > b["first"]
    at = b["first"] + 7
    pl = client.get(f"/api/stations/custom-t/live.m3u8?at={at}").text
    assert "#EXT-X-START:TIME-OFFSET=7" in pl
    seg = client.get("/api/stations/custom-t/seg/1.ts")
    assert seg.status_code == 200 and len(seg.content) > 1000
    # garder un extrait du tampon
    r = client.post("/api/recordings", json={"station_id": "custom-t", "start": b["first"] + 1,
                                              "end": b["first"] + 11, "title": "Extrait"}).json()
    assert r["status"] == "done", r
    audio = client.get(f"/api/recordings/{r['id']}/audio")
    assert audio.status_code == 200 and audio.content[4:8] == b"ftyp"
    tok = client.get("/api/state").json()["feed_token"]
    feed = client.get(f"/feed/{tok}/recordings.xml").text
    assert "<enclosure" in feed and "Extrait" in feed
    assert client.get("/feed/mauvais/recordings.xml").status_code == 404
    assert client.get(f"/media/{tok}/{r['id']}.m4a").status_code == 200


def test_cleanup_keeps_protected(client, station, monkeypatch):
    core = client.core
    client.post("/api/stations", json={"id": "custom-c", "name": "C", "url": station})
    client.post("/api/stations/custom-c/tune")
    wait_segments(core, "custom-c", 2)
    segs = core.tuners.segments("custom-c")
    # rétention à zéro : tout part, sauf ce qui couvre un enregistrement en cours
    core.save_settings({"demand_minutes": 0, "buffer_hours": 0})
    core.db.x("INSERT INTO recordings(station_id,title,start,end,status) VALUES(?,?,?,?, 'recording')",
              ("custom-c", "r", segs[0]["start"] + 0.5, time.time() + 60))
    core.tuners.cleanup(time.time() + 30)
    assert len(core.tuners.segments("custom-c")) >= len(segs)
    core.db.x("DELETE FROM recordings")
    core.tuners.cleanup(time.time() + 30)
    assert core.tuners.segments("custom-c") == []


def test_shows_schedule_and_guide(client, station):
    client.post("/api/stations", json={"id": "custom-s", "name": "S", "url": station})
    tz = ZoneInfo("Europe/Paris")
    import datetime as dt
    soon = dt.datetime.now(tz) + dt.timedelta(minutes=2)
    wd = str(soon.weekday())
    sh = client.post("/api/shows", json={"station_id": "custom-s", "title": "Matinale", "days": wd,
                                         "start": soon.strftime("%H:%M"), "duration": 30, "record": True}).json()
    recs = client.get("/api/recordings").json()
    assert any(r["show_id"] == sh["id"] and r["status"] == "scheduled" for r in recs)
    # préchargement : le récepteur est voulu avant le début
    assert client.core.tuners.wanted("custom-s")
    g = client.get("/api/guide").json()
    items = [i for s in g["stations"] for i in s["items"] if i["title"] == "Matinale"]
    assert items and items[0]["record"] == 1
    assert client.post("/api/shows", json={"station_id": "custom-s", "title": "x", "days": "9",
                                           "start": "7:00", "duration": 5}).status_code == 400
    client.patch(f"/api/shows/{sh['id']}", json={"record": 0})
    assert not [r for r in client.get("/api/recordings").json() if r["status"] == "scheduled"]


def test_occurrences_dst():
    tz = ZoneInfo("Europe/Paris")
    show = {"days": "6", "start": "02:30", "duration": 60}
    import datetime as dt
    a = dt.datetime(2027, 3, 27, tzinfo=tz).timestamp()
    occ = occurrences(show, a, a + 3 * 86400, tz)
    assert len(occ) == 1


def test_spi_and_helpers():
    xml = b"""<?xml version="1.0"?><epg xmlns="http://www.worlddab.org/schemas/spi/31"><schedule>
    <programme><mediumName>Matin</mediumName><longName>La matinale</longName>
    <location><time time="2026-12-19T07:00:00+01:00" duration="PT2H"/></location></programme>
    <programme><shortName>Nuit</shortName><location><time time="2026-12-19T23:00:00Z" duration="PT30M"/></location></programme>
    </schedule></epg>"""
    items = parse_spi(xml)
    assert [i["title"] for i in items] == ["La matinale", "Nuit"]
    assert items[0]["end"] - items[0]["start"] == 7200
    assert parse_iso_duration("PT1H30M") == 5400
    assert guess_radiofrance("France Inter") == "FRANCEINTER"
    assert guess_radiofrance("FIP") == "FIP"
    assert guess_radiofrance("FIP Jazz") is None
    assert guess_radiofrance("France Culture (Radio France)") == "FRANCECULTURE"


def test_static_and_settings(client):
    assert "Onderra" in client.get("/").text
    assert "onderra-" in client.get("/sw.js").text
    s = client.put("/api/settings", json={"buffer_hours": 6, "radiofrance_token": "abc", "inconnu": 1}).json()
    assert s["buffer_hours"] == 6 and s["radiofrance_token"] is True and "inconnu" not in s
    assert client.get("/api/state").json()["settings"]["radiofrance_token"] is True
