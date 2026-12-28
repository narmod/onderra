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


def test_artwork_page_images():
    import httpx
    from onderra import artwork
    html = ('<html><head><link rel="icon" href="/fav.ico">'
            '<link rel="apple-touch-icon" sizes="180x180" href="/apple.png">'
            '<meta property="og:image" content="https://cdn.example/og.jpg"></head></html>')
    c = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=html)))
    icon, og = artwork.page_images("https://radio.example/", c)
    assert icon == "https://radio.example/apple.png" and og == "https://cdn.example/og.jpg"
    assert artwork.domain("https://www.radiofrance.fr/fip") == "radiofrance.fr"


def test_cast_music_assistant(client, monkeypatch):
    import httpx
    client.post("/api/stations", json={"id": "custom-c", "name": "Cast", "url": "http://127.0.0.1:9/x"})
    assert client.post("/api/cast", json={"entity_id": "media_player.salon", "station_id": "custom-c"}).status_code == 400
    client.put("/api/settings", json={"ha_url": "http://ha.local:8123", "ha_token": "secret",
                                       "base_url": "http://nas:8790"})
    calls = []

    def fake(method, url, json=None, **kw):
        calls.append((method, url, json))
        if url.endswith("/api/states"):
            return httpx.Response(200, json=[
                {"entity_id": "media_player.salon", "state": "idle",
                 "attributes": {"friendly_name": "Salon", "mass_player_type": "player"}},
                {"entity_id": "media_player.tv", "state": "off", "attributes": {"friendly_name": "TV"}},
                {"entity_id": "light.x", "state": "on", "attributes": {}}])
        return httpx.Response(200, json=[])
    monkeypatch.setattr(httpx, "request", fake)
    players = client.get("/api/cast/players").json()
    assert [p["entity_id"] for p in players] == ["media_player.salon", "media_player.tv"]
    assert players[0]["music_assistant"]
    r = client.post("/api/cast", json={"entity_id": "media_player.salon", "station_id": "custom-c", "at": 1000.5}).json()
    assert r["url"] == "http://nas:8790/api/stations/custom-c/stream.ts?at=1000.5"
    method, url, body = calls[-1]
    assert url.endswith("/api/services/music_assistant/play_media") and body["media_type"] == "radio"
    s = client.get("/api/state").json()["settings"]
    assert s["ha_token"] is True
    m3u = client.get("/stations.m3u").text
    assert "custom-c/stream.ts" in m3u


def test_guide_multi_days_and_themes(client):
    from onderra.themes import theme_of
    assert theme_of("Le journal de 8h", None) == "Info"
    client.post("/api/stations", json={"id": "custom-g1", "name": "Jazz Radio", "url": "http://127.0.0.1:9/a", "tags": "jazz"})
    client.post("/api/stations", json={"id": "custom-g2", "name": "Autre", "url": "http://127.0.0.1:9/b"})
    client.post("/api/shows", json={"station_id": "custom-g1", "title": "Le grand concert", "days": "0123456",
                                    "start": "10:00", "duration": 60})
    g = client.get("/api/guide?day=2026-12-21&days=7&stations=custom-g1").json()
    assert g["days"] == 7 and [s["station"]["id"] for s in g["stations"]] == ["custom-g1"]
    items = g["stations"][0]["items"]
    assert len(items) == 7 and items[0]["theme"] == "Musique"
    assert g["stations"][0]["station"]["themes"] == ["Musique"]
    assert client.get("/api/guide?day=2026-12-01&days=31").json()["end"] - g["start"] > 0


def test_rflive_parse_and_lineup(client):
    from onderra import rflive
    t = time.time()
    raw = {"prev": [{"firstLine": {"title": "Le 7/9"}, "secondLine": {"title": "Les invités"},
                     "startTime": t - 7200, "endTime": t - 600, "producer": "Léa Salamé"}],
           "now": {"firstLine": {"title": "Le grand face-à-face", "path": "franceinter/podcasts/x"},
                   "secondLine": "Débat", "introduction": "Un débat sur l'actualité.",
                   "startTime": int((t - 600) * 1000), "endTime": t + 3000,
                   "visuals": {"card": {"src": "https://www.radiofrance.fr/pikapi/images/abc.jpg"}},
                   "personalities": [{"name": "Ali Baddou"}, {"name": "Natacha Polony"}]},
           "next": {"firstLine": {"title": "La terre au carré"}, "startTime": t + 3000, "endTime": t + 6600}}
    live = rflive.parse(raw)
    assert live["now"]["hosts"] == "Ali Baddou, Natacha Polony"
    assert live["now"]["image"].endswith("abc.jpg") and live["now"]["start"] < t
    assert live["now"]["url"] == "https://www.radiofrance.fr/franceinter/podcasts/x"
    client.post("/api/stations", json={"id": "custom-rf", "name": "France Inter", "url": "http://127.0.0.1:9/x"})
    rflive.store(client.core.db, "custom-rf", live)
    st = [s for s in client.get("/api/stations").json() if s["id"] == "custom-rf"][0]
    assert st["on_air"]["title"] == "Le grand face-à-face" and st["on_air"]["description"]
    assert st["prev_show"]["title"] == "Le 7/9" and st["prev_show"]["hosts"] == "Léa Salamé"
    assert st["next_show"]["title"] == "La terre au carré"
    song = rflive.parse({"now": {"firstLine": {"title": "Feeling Good"}, "song": {"title": "Feeling Good",
                                 "interpreters": ["Nina Simone"]}}})
    assert song["now"]["track"]["title"] == "Nina Simone – Feeling Good"


def test_webgrid_parser():
    import datetime as dt
    from zoneinfo import ZoneInfo
    from onderra import webgrids
    html = ("<h2>lundi 21 décembre</h2><li>05H00 - 07H00<a>Le Petit Matin</a><p>Frédéric Brindelle</p>"
            "<li>06H15 - 06H20 <a>Chronique</a></li></li><li>07H00 - 10H00<a>Le Grand Matin</a><p>Laurence Péraud</p></li>")
    items = webgrids.parse_day_slots(webgrids.text_lines(html), ZoneInfo("Europe/Paris"), dt.date(2026, 12, 19))
    assert [i["title"] for i in items] == ["Le Petit Matin", "Le Grand Matin"]
    assert items[0]["hosts"] == "Frédéric Brindelle"
    assert webgrids.guess("Sud Radio") == "sudradio"


def test_webgrid_split_times():
    import datetime as dt
    from zoneinfo import ZoneInfo
    from onderra import webgrids
    html = ('<h2>samedi 19 décembre</h2><div><span>07H00</span><div><span>07H00</span> - <span>10H00</span></div>'
            '<a href="/p">Le Grand Matin Week-end</a><div>Jean Dupont</div><div>Au programme : un sujet</div></div>'
            '<div><span>10H00</span><div><span>10H00</span><span>11H00</span></div><a>On parle Auto</a></div>')
    items = webgrids.parse_day_slots(webgrids.text_lines(html), ZoneInfo("Europe/Paris"), dt.date(2026, 12, 19))
    assert [(i["title"], i["hosts"]) for i in items] == [("Le Grand Matin Week-end", "Jean Dupont"), ("On parle Auto", None)]
    assert items[0]["end"] - items[0]["start"] == 3 * 3600


def test_webgrid_week_panels():
    import datetime as dt
    from zoneinfo import ZoneInfo
    from onderra import webgrids
    panel = ('<div role="tabpanel"><div>05h00 - 07h00</div><a><span>Europe 1 Bonjour</span><span>Alexandre Le Mer</span></a>'
             '<div>Les chroniques de l’émission</div><a><span>05h08 - 05h09</span><span>Le pari gagnant</span><span>T. L.</span></a>'
             '<div>07h00 - 09h00</div><a><span>Europe 1 Matin</span><span>Dimitri Pavlenko</span></a></div>')
    items = webgrids.parse_week_panels("<nav>Lundi Mardi</nav>" + panel * 7, ZoneInfo("Europe/Paris"), dt.date(2026, 12, 19))
    titles = [i["title"] for i in items]
    assert titles.count("Europe 1 Bonjour") == 8 and "Le pari gagnant" not in titles
    assert items[1]["hosts"] == "Dimitri Pavlenko"
    assert webgrids.guess("Europe 1") == "europe1"


def test_tunein_schedule_parse():
    from zoneinfo import ZoneInfo
    from onderra import tunein
    data = {"head": {"title": "RTL"}, "body": [{"element": "outline", "text": "Lundi", "children": [
        {"element": "outline", "type": "text", "text": "RTL Matin", "subtext": "Thomas Sotto",
         "start": "2026-12-21T06:00:00Z", "duration": "10800"},
        {"element": "outline", "type": "text", "text": "Les Grosses Têtes", "start": "2026-12-21T14:00:00Z",
         "end": "2026-12-21T16:00:00Z"}]}]}
    items = tunein.parse_schedule(data, ZoneInfo("Europe/Paris"))
    assert [i["title"] for i in items] == ["RTL Matin", "Les Grosses Têtes"]
    assert items[0]["end"] - items[0]["start"] == 10800 and items[0]["subtitle"] == "Thomas Sotto"


def test_radiofrance_site_page():
    import datetime as dt
    from zoneinfo import ZoneInfo
    from onderra import webgrids
    html = """<main><h1>Grille des programmes France Inter</h1><p>Samedi 19 décembre 2026</p><button>Jour précédent</button>
    <div><span>06h00</span><a>Le 6/9</a><p>Le 6/9 accompagne votre matinée</p><p>Samedi 19 décembre 2026</p><button>Écouter</button><span>Voir plus</span></div>
    <div><span>09h12</span><a>Le programme musical de France Inter</a><p>Le programme musical de France Inter</p><p>Samedi 19 décembre 2026</p></div>
    <div><span>23h12</span><a>Nuit</a><p>Samedi 19 décembre 2026</p></div>
    <div><span>00h05</span><a>Zoom Zoom Zen</a><p>Druides : une élite devenue mythe</p><p>Dimanche 20 décembre 2026</p></div></main>"""
    tz = ZoneInfo("Europe/Paris")
    items = webgrids.parse_radiofrance_page(webgrids.text_lines(html), tz, dt.date(2026, 12, 19))
    assert [i["title"] for i in items] == ["Le 6/9", "Le programme musical de France Inter", "Nuit", "Zoom Zoom Zen"]
    assert items[0]["subtitle"] == "Le 6/9 accompagne votre matinée" and items[1]["subtitle"] is None
    assert items[0]["end"] - items[0]["start"] == 3 * 3600 + 12 * 60
    assert dt.datetime.fromtimestamp(items[3]["start"], tz).day == 20


def test_scraper_modes():
    import datetime as dt

    from onderra import scraper
    tz = ZoneInfo("Europe/Paris")
    day = dt.date(2026, 12, 19)
    page = """<html><body><nav>Écouter</nav><ul>
      <li><span>06h00 - 09h00</span><h3>La matinale</h3><p>avec Jean Dupont</p></li>
      <li><span>9h00</span><h3>Le magazine</h3><span>Écouter</span></li>
      <li><span>23h30</span><h3>La nuit</h3></li>
      <li><span>1h00</span><h3>Rediffusion</h3></li></ul></body></html>"""
    items = scraper.finish(scraper.parse_text(page, tz, day))
    assert [i["title"] for i in items] == ["La matinale", "Le magazine", "La nuit", "Rediffusion"]
    first = dt.datetime.fromtimestamp(items[0]["start"], tz)
    assert (first.hour, items[0]["end"] - items[0]["start"]) == (6, 3 * 3600)
    assert items[0]["subtitle"] == "avec Jean Dupont"
    assert items[1]["end"] == items[2]["start"] or items[1]["end"] - items[1]["start"] == 3600
    assert dt.datetime.fromtimestamp(items[3]["start"], tz).date() == dt.date(2026, 12, 20)  # passe minuit

    css = scraper.parse_css(page, tz, day, {"item": "li", "start": "span", "title": "h3", "hosts": "p"}, "https://x.fr/")
    css = scraper.finish(css)
    assert css[0]["hosts"] == "avec Jean Dupont" and css[0]["end"] - css[0]["start"] == 3 * 3600
    assert len(css) == 4

    data = {"data": {"grid": [{"startTime": 1766120400, "endTime": 1766131200, "title": "A", "presenters": [{"name": "X"}, {"name": "Y"}]},
                              {"startTime": "2026-12-19T09:00:00+01:00", "title": "B"}]}}
    js = scraper.finish(scraper.parse_json(data, tz, day, {"items": "data.grid", "start": "startTime", "end": "endTime",
                                                             "title": "title", "hosts": "presenters"}))
    assert [i["title"] for i in js] == ["A", "B"] and js[0]["hosts"] == "X, Y"

    ld = '<script type="application/ld+json">{"@graph":[{"@type":"BroadcastEvent","name":"Journal","startDate":"2026-12-19T12:00:00+01:00","endDate":"2026-12-19T12:30:00+01:00"}]}</script>'
    got = scraper.parse_jsonld(ld, tz)
    assert got[0]["title"] == "Journal" and got[0]["end"] - got[0]["start"] == 1800

    urls = scraper.urls({"url": "https://x.fr/g?d={date:%d-%m-%Y}", "days": 3}, tz, day)
    assert [u for u, _ in urls] == ["https://x.fr/g?d=18-12-2026", "https://x.fr/g?d=19-12-2026", "https://x.fr/g?d=20-12-2026"]
    with pytest.raises(scraper.ScraperError):
        scraper.clean({"url": "ftp://x"})
    with pytest.raises(scraper.ScraperError):
        scraper.clean({"url": "https://x.fr", "mode": "css"})


def test_admin_password_and_guide_source(client, monkeypatch):
    from onderra import scraper
    st = client.post("/api/stations", json={"id": "rtl", "name": "RTL", "url": "http://127.0.0.1:1/x"}).json()
    assert client.get("/api/admin/status").json() == {"password": False, "ok": True}
    assert client.put("/api/settings", json={"skin": "neon"}).status_code == 200

    def fake_run(cfg, tz, today=None):
        t = time.time()
        return {"items": [{"start": t - 600, "end": t + 3000, "title": "Les Grosses Têtes"},
                          {"start": t + 3000, "end": t + 6600, "title": "On refait le monde"}], "pages": [{"url": cfg["url"], "count": 2}]}
    monkeypatch.setattr(scraper, "run", fake_run)
    r = client.post("/api/admin/scraper/test", json={"url": "https://www.rtl.fr/grille", "mode": "texte"}).json()
    assert r["count"] == 2 and r["items"][0]["title"] == "Les Grosses Têtes"
    g = client.put(f"/api/admin/stations/{st['id']}/guide",
                   json={"provider": "scraper", "scraper": {"url": "https://www.rtl.fr/grille", "mode": "texte"}}).json()
    assert g["provider"] == "scraper" and g["upcoming"] == 2 and g["status"]["count"] == 2
    assert client.put(f"/api/admin/stations/{st['id']}/guide", json={"provider": "scraper", "scraper": {"url": "x"}}).status_code == 400

    # mot de passe : réglages et administration protégés, écoute libre
    tok = client.put("/api/admin/password", json={"password": "secret1"}).json()["token"]
    assert client.get("/api/state").json()["admin_password"] is True
    assert client.put("/api/settings", json={"skin": "studio"}).status_code == 401
    assert client.get("/api/admin/guides").status_code == 401
    assert client.get("/api/stations").status_code == 200
    assert client.post("/api/admin/login", json={"password": "faux"}).status_code == 403
    tok2 = client.post("/api/admin/login", json={"password": "secret1"}).json()["token"]
    for t in (tok, tok2):
        assert client.put("/api/settings", json={"skin": "studio"}, headers={"X-Onderra-Admin": t}).status_code == 200
    h = {"X-Onderra-Admin": tok2}
    assert [s["name"] for s in client.get("/api/admin/guides", headers=h).json()["stations"]] == ["RTL"]
    assert client.put("/api/admin/password", json={"password": ""}, headers=h).json()["password"] is False
    assert client.put("/api/settings", json={"skin": "studio"}).status_code == 200


def test_mytuner_week():
    import datetime as dt

    from onderra import mytuner
    page = """<div class="programming"><table id="radio-programming-monday" class="radio-programming">
      <tr class="table-header"><th>Heure</th><th>Programme</th></tr>
      <tr><td class="has-border">07:00 - 09:00</td><td class="has-border">RTL Matin - Yves Calvi</td></tr>
      <tr><td class="has-border">23:00 - 00:00</td><td class="has-border">Les Nocturnes</td></tr></table>
      <table id="radio-programming-sunday" class="radio-programming"><tr><td>12:00 - 13:00</td><td>Le Grand Jury - X &amp; Y</td></tr></table></div>"""
    week = mytuner.parse_week(page)
    assert week[0][0] == (420, 540, "RTL Matin", "Yves Calvi") and week[0][1][1] == 24 * 60
    assert week[6][0][3] == "X & Y"
    tz = ZoneInfo("Europe/Paris")
    items = mytuner.expand(week, tz, dt.date(2026, 12, 20), days=2)  # dim. 20 : sam. 19, dim. 20, lun. 21
    assert [i["title"] for i in items] == ["Le Grand Jury", "RTL Matin", "Les Nocturnes"]
    assert dt.datetime.fromtimestamp(items[1]["start"], tz) == dt.datetime(2026, 12, 21, 7, 0, tzinfo=tz)
    assert mytuner.guess("RTL") and mytuner.guess("RTL2") != mytuner.guess("RTL")
    from onderra import multisource
    assert multisource.same_radio(mytuner.slug_name("radio-rtl-2-direct"), "RTL2")
    assert not multisource.same_radio(mytuner.slug_name("radio-rtl-direct"), "RTL2")


def test_dab_parse_and_services():
    from onderra import dab
    assert dab.parse("dab://6A/0xF201") == ("6A", "0xf201") and dab.parse("http://x") is None
    assert "5A" in dab.CHANNELS and "13F" in dab.CHANNELS and len(dab.CHANNELS) == 38
    data = {"ensemble": {"label": {"label": "Lyon étendu"}},
            "services": [{"sid": "0xF201", "label": {"label": "RTL     "}, "dls": {"label": "Les Grosses Têtes"},
                          "components": [{"transportmode": "audio", "ascty": "HE-AACv2"}]},
                         {"sid": "0xE0D1", "label": {"label": "Données"}, "components": [{"transportmode": "packetdata"}]}]}
    got = dab.services(data, "6A")
    assert got == [{"channel": "6A", "sid": "0xf201", "name": "RTL", "ensemble": "Lyon étendu",
                    "url": "dab://6A/0xf201", "dls": "Les Grosses Têtes"}]


def test_dab_one_multiplex_at_a_time(client, monkeypatch):
    from onderra import dab
    started = []
    monkeypatch.setattr(dab, "resolve", lambda url, base: (started.append(url), "http://127.0.0.1:1/none")[1])
    core = client.core
    for sid, url in (("a", "dab://6A/0xf201"), ("b", "dab://6A/0xf202"), ("c", "dab://9B/0xf301")):
        client.post("/api/stations", json={"id": sid, "name": sid, "url": url})
    t = time.time()
    core.tuners.want("a", "listen", t + 600)
    core.tuners.want("b", "listen", t + 300)
    core.tuners.want("c", "rec5", t + 900)   # un enregistrement passe devant
    core.tuners.tick()
    assert started == ["dab://9B/0xf301"]


def test_fm_helpers_and_arbitration(client, monkeypatch, tmp_path):
    from onderra import dab, sdr
    assert sdr.parse_fm("fm://97.3") == 97.3 and sdr.parse_fm("fm://150") is None
    assert sdr.resource("fm://97.3") == ("fm", 97.3) and sdr.resource("dab://6A/0xf201") == ("dab", "6A")
    csv = "2026-12-20, 17:00:00, 87500000, 88500000, 250000, 10, -30, -30, -10, -30\n"
    rows = sdr.parse_rtl_power(csv)
    assert sdr.find_peaks(rows) == [round(88.125 * 10) / 10]
    monkeypatch.setattr(sdr, "RDS_DIR", tmp_path)
    (tmp_path / "fm-97-3.jsonl").write_text('{"pi":"0xF201","ps":"RTL     "}\n{"radiotext":"Les Grosses Têtes  "}\n')
    assert sdr.rds("fm-97-3") == {"ps": "RTL", "rt": "Les Grosses Têtes"}
    # FM et DAB+ ne passent pas ensemble : l'enregistrement gagne
    started = []
    monkeypatch.setattr(dab, "resolve", lambda url, base: (started.append(url), "http://127.0.0.1:1/none")[1])
    monkeypatch.setattr(sdr, "fm_command", lambda sid, f, out: (started.append(f"fm {f}"), ["sleep", "30"])[1])
    core = client.core
    client.post("/api/stations", json={"id": "fm-97-3", "name": "RTL FM", "url": "fm://97.3"})
    client.post("/api/stations", json={"id": "d", "name": "Nova", "url": "dab://6A/0xf201"})
    t = time.time()
    core.tuners.want("d", "listen", t + 600)
    core.tuners.want("fm-97-3", "rec9", t + 300)
    core.tuners.tick()
    assert started == ["fm 97.3"]
    core.tuners.shutdown()


def test_dab_slide_endpoint(client):
    assert client.get("/api/stations/x/slide").status_code == 404
    client.core.slides["x"] = ("abc", b"\x89PNG" + b"0" * 300, "image/png")
    r = client.get("/api/stations/x/slide?h=abc")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"


def test_host_names():
    from onderra.artwork import host_names
    assert host_names("Yves Calvi & Amandine Bégot") == ["Yves Calvi", "Amandine Bégot"]
    assert host_names("Le Service Culture & Yves Calvi") == ["Yves Calvi"]
    assert host_names("Sidonie Bonnec et Thomas Hugues") == ["Sidonie Bonnec", "Thomas Hugues"]
    assert host_names(None) == []


def test_one_card_per_radio(client):
    from onderra import multisource
    assert multisource.same_radio("NOSTALGIE LYON", "Nostalgie HQ")
    assert multisource.same_radio("SUD RADIO", "Sud Radio") and not multisource.same_radio("France Inter", "France Info")
    a = client.post("/api/stations", json={"id": "rb-sud", "name": "Sud Radio", "url": "http://x/sud.mp3", "codec": "MP3", "bitrate": 128}).json()
    # la même radio trouvée par la clé rejoint la fiche internet
    b = client.post("/api/stations", json={"id": "dab-6A-f2", "name": "SUD RADIO", "url": "dab://6A/0xf2"}).json()
    assert b["id"] == "rb-sud" and b["merged"]
    assert [s["kind"] for s in b["sources"]] == ["web", "dab"] and b["url"] == "http://x/sud.mp3"
    assert len(client.get("/api/stations").json()) == 1
    # choisir l'antenne
    st = client.put("/api/stations/rb-sud/source", json={"url": "dab://6A/0xf2"}).json()
    assert st["url"] == "dab://6A/0xf2" and st["source_kind"] == "dab"
    assert client.put("/api/stations/rb-sud/source", json={"url": "http://autre"}).status_code == 400
    # doublon créé de force puis rassemblé
    client.post("/api/stations", json={"id": "fm-x", "name": "Sud Radio Lyon", "url": "fm://99.8", "separate": True})
    assert client.get("/api/stations-duplicates").json()[0][0]["id"] == "rb-sud"
    client.post("/api/shows", json={"station_id": "fm-x", "title": "Le matin", "days": "01234", "start": "07:00", "duration": 60})
    m = client.post("/api/stations/rb-sud/merge", json={"other": "fm-x"}).json()
    assert {s["url"] for s in m["sources"]} == {"http://x/sud.mp3", "dab://6A/0xf2", "fm://99.8"}
    assert client.get("/api/stations/fm-x/buffer").status_code == 404
    assert client.get("/api/stations-duplicates").json() == []
    r = client.delete("/api/stations/rb-sud/sources", params={"url": "dab://6A/0xf2"}).json()
    assert len(r["sources"]) == 2
    assert client.get("/api/stations/rb-sud").status_code in (200, 404, 405)


def test_source_choice_rules(client, monkeypatch):
    from onderra import dab, sdr
    started = []
    monkeypatch.setattr(dab, "resolve", lambda url, base: (started.append(url), "http://127.0.0.1:1/none")[1])
    monkeypatch.setattr(sdr, "fm_command", lambda sid, f, out: (started.append(f"fm {f}"), ["sleep", "30"])[1])
    core = client.core
    tm = core.tuners
    client.post("/api/stations", json={"id": "rtl", "name": "RTL", "url": "dab://6A/0xf1"})
    client.post("/api/stations/rtl/sources", json={"url": "http://127.0.0.1:1/rtl.mp3"})
    st = {s["id"]: s for s in core.db.q("SELECT * FROM stations")}
    now = time.time()
    # enregistrement : internet d'abord, même si l'antenne est la source choisie
    tm.want("rtl", "rec1", now + 600)
    assert tm.choose_sources(st, {"rtl"}, now)["rtl"].startswith("http")
    # le flux internet tombe : bascule sur l'antenne
    tm.tuners["rtl"] = type("T", (), {"url": "http://127.0.0.1:1/rtl.mp3", "fails": 3, "last_error": "404"})()
    assert tm.choose_sources(st, {"rtl"}, now)["rtl"] == "dab://6A/0xf1" and "rtl" in tm.fallback
    tm.tuners.clear(); tm.fallback.clear(); tm.wants.clear()
    # sport en direct écouté : l'antenne, même si internet est choisi
    client.put("/api/stations/rtl/source", json={"url": "http://127.0.0.1:1/rtl.mp3"})
    st = {s["id"]: s for s in core.db.q("SELECT * FROM stations")}
    core.db.x("INSERT INTO guide(station_id,start,end,title) VALUES('rtl',?,?,'Multiplex Ligue 1')", (now - 60, now + 3600))
    tm.want("rtl", "listen", now + 600)
    assert tm.choose_sources(st, {"rtl"}, now)["rtl"] == "dab://6A/0xf1"
    assert tm.status("rtl")["sport"] and tm.status("rtl")["has_air"]
    # clé déjà prise par un enregistrement FM : la radio sport reste sur internet
    client.post("/api/stations", json={"id": "fm-1", "name": "Chérie", "url": "fm://91.1"})
    tm.want("fm-1", "rec2", now + 600)
    tm.tick()
    assert tm.tuners["rtl"].url.startswith("http") and tm.tuners["fm-1"].url == "fm://91.1"
    tm.shutdown()


def test_key_guard_recording(client, monkeypatch):
    from onderra import dab, sdr
    monkeypatch.setattr(dab, "resolve", lambda url, base: "http://127.0.0.1:1/none")
    monkeypatch.setattr(sdr, "fm_command", lambda sid, f, out: ["sleep", "30"])
    core = client.core
    sdr.ENGINE.released_at = 0
    client.post("/api/stations", json={"id": "fm-a", "name": "Radio A", "url": "fm://91.1"})
    client.post("/api/stations", json={"id": "fm-b", "name": "Radio B", "url": "fm://99.9"})
    now = time.time()
    rid = core.db.x("INSERT INTO recordings(station_id,title,start,end,status,created) VALUES('fm-a','Le journal',?,?,'recording',?)",
                    (now - 60, now + 600, now))
    core.tuners.want("fm-a", f"rec{rid}", now + 700)
    core.tuners.tick()
    assert core.tuners.tuners["fm-a"].running()
    r = client.post("/api/stations/fm-b/tune")
    assert r.status_code == 409 and "Le journal" in r.json()["detail"]["message"]
    assert core.tuners.tuners["fm-a"].running()  # l'enregistrement n'a pas été coupé
    assert client.post("/api/fm/scan").status_code in (400, 409)
    assert client.post(f"/api/recordings/{rid}/stop").json()["stopped"]
    core.tuners.tick()
    assert "fm-a" not in core.tuners.tuners
    assert not sdr.ENGINE.ready()  # repos de la clé avant la nouvelle fréquence
    core.tuners.shutdown()


def test_guide_log_and_fallback(client, monkeypatch):
    from onderra import mytuner, sources, tunein
    monkeypatch.setattr(tunein, "ranked", lambda name, client=None: [])
    monkeypatch.setattr(mytuner, "discover", lambda name, log=None, db=None: "https://mytuner-radio.com/fr/radio/x-1/")
    monkeypatch.setattr(mytuner, "fetch", lambda url, tz: [{"start": time.time() + 60, "end": time.time() + 3600, "title": "Le Morning"}])
    client.post("/api/stations", json={"id": "x", "name": "Radio X", "url": "http://x/x.mp3"})
    st = client.core.db.one("SELECT * FROM stations WHERE id='x'")
    assert sources.refresh_guide_status(client.core.db, st, client.core.settings()) == 1
    st = client.core.db.one("SELECT * FROM stations WHERE id='x'")
    assert st["guide_provider"] == "mytuner"
    log = client.get("/api/admin/guide-log").json()
    assert [l["provider"] for l in log if l["sid"] == "x"][-2:] == ["tunein", "mytuner"]


def test_mytuner_logo_and_hidden_duplicate(client):
    from onderra import multisource, mytuner
    mytuner.LAST_PAGE["u"] = '<meta property="og:image" content="https://static.mytuner.mobi/rtl2.png">'
    assert mytuner.logo("u") == "https://static.mytuner.mobi/rtl2.png"
    client.post("/api/stations", json={"id": "c1", "name": "Radio Courtoisie", "url": "https://x/c.mp3"})
    client.post("/api/stations", json={"id": "c2", "name": "Radio Courtoisie", "url": "http://x/c.mp3", "favorite": False, "separate": True})
    assert [s["id"] for s in client.get("/api/stations-duplicates").json()[0]] == ["c1", "c2"]


def test_myradio(client):
    db = client.core.db
    client.post("/api/stations", json={"id": "s1", "name": "Radio Un", "url": "http://x/1.mp3"})
    now = time.time()
    sid = db.x("INSERT INTO shows(station_id,title,days,start,duration,record,created) VALUES('s1','Le Débat','0123456','08:00',60,1,?)", (now,))
    old = db.x("INSERT INTO recordings(station_id,show_id,title,start,end,status,file,created) VALUES('s1',?,'Le Débat',?,?,'done','a.m4a',?)", (sid, now - 90000, now - 86400, now))
    new = db.x("INSERT INTO recordings(station_id,show_id,title,start,end,status,file,created) VALUES('s1',?,'Le Débat',?,?,'done','b.m4a',?)", (sid, now - 3600, now, now))
    pid = db.x("INSERT INTO podcasts(feed_url,title) VALUES('http://f','Mon podcast')")
    db.x("INSERT INTO episodes(podcast_id,guid,title,published,audio_url) VALUES(?,'g1','Ép. 1',?,'http://a/1.mp3')", (pid, now - 10))
    r = client.put("/api/myradio", json=[{"name": "Matin", "items": [
        {"type": "show", "show_id": sid}, {"type": "podcast", "podcast_id": pid}, {"type": "live", "station_id": "s1", "minutes": 15},
        {"type": "bidon"}]}]).json()
    q = r[0]["queue"]
    assert [e["kind"] for e in q] == ["rec", "episode", "live"] and q[0]["key"] == f"rec:{new}"
    # la dernière émission déjà écoutée : on prend la précédente non écoutée
    client.put("/api/progress", json={"item": f"rec:{new}", "position": 3600, "duration": 3600, "done": 1})
    q = client.get("/api/myradio").json()[0]["queue"]
    assert q[0]["key"] == f"rec:{old}"
    assert "/api/myradio/" in client.get("/stations.m3u").text


def test_podcast_download(client, tmp_path):
    import functools
    import http.server
    import threading as th
    (tmp_path / "ep.mp3").write_bytes(b"ID3" + b"x" * 5000)
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    th.Thread(target=srv.serve_forever, daemon=True).start()
    db = client.core.db
    pid = db.x("INSERT INTO podcasts(feed_url,title) VALUES('http://f2','Pod')")
    for i in range(3):
        db.x("INSERT INTO episodes(podcast_id,guid,title,published,audio_url) VALUES(?,?,?,?,?)",
             (pid, f"g{i}", f"Ép {i}", time.time() - i * 1000, f"http://127.0.0.1:{srv.server_port}/ep.mp3"))
    client.core.poddl.download(pid, "g0")
    e = db.one("SELECT dl, local_file FROM episodes WHERE guid='g0'")
    assert e["dl"] == "done"
    r = client.get(f"/api/podcasts/{pid}/audio", params={"guid": "g0"})
    assert r.status_code == 200 and r.content.startswith(b"ID3")
    # la mise à jour du flux ne perd pas le fichier téléchargé
    db.many("INSERT INTO episodes(podcast_id,guid,title,published,audio_url,duration,description,image) VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(podcast_id,guid) DO UPDATE SET title=excluded.title", [(pid, "g0", "Ép 0 bis", 1, "u", None, None, None)])
    assert db.one("SELECT dl FROM episodes WHERE guid='g0'")["dl"] == "done"
    # garder seulement le dernier : les autres sont effacés
    client.patch(f"/api/podcasts/{pid}", json={"auto_dl": 1})
    q = client.put("/api/myradio", json=[{"name": "R", "items": [{"type": "podcast", "podcast_id": pid}]}]).json()[0]["queue"]
    assert q[0]["url"].startswith(f"api/podcasts/{pid}/audio")
    client.delete(f"/api/podcasts/{pid}/download", params={"guid": "g0"})
    assert db.one("SELECT dl FROM episodes WHERE guid='g0'")["dl"] is None
    srv.shutdown()


def test_rds_name(monkeypatch, tmp_path):
    from onderra import sdr
    assert sdr.unnamed("FM 97.3") and sdr.unnamed("97,3 MHz") and not sdr.unnamed("Chérie FM")
    monkeypatch.setattr(sdr, "RDS_DIR", tmp_path)
    (tmp_path / "fm-x.jsonl").write_text('{"ps":"NRJ     "}\n' * 2 + '{"ps":"HITS"}\n')
    assert "name" not in sdr.rds("fm-x")
    (tmp_path / "fm-x.jsonl").write_text('{"ps":"NRJ     "}\n' * 4 + '{"ps":"HITS"}\n')
    assert sdr.rds("fm-x")["name"] == "NRJ"


def test_directory_kinds(client):
    client.post("/api/stations", json={"id": "n", "name": "Nova", "url": "dab://6A/0xf2"})
    r = client.get("/api/directory", params={"kind": "dab"}).json()
    assert r and r[0]["kind"] == "dab" and r[0]["favorite"]
    assert client.get("/api/directory", params={"kind": "fm"}).json() == []
    assert client.get("/api/directory", params={"kind": "dab", "q": "zzz"}).json() == []


def test_scan_results_persist(client):
    from onderra import dab
    dab.scan_state["found"] = [{"channel": "6A", "sid": "0xf2", "name": "NOVA", "url": "dab://6A/0xf2", "ensemble": "Lyon"}]
    assert client.get("/api/directory", params={"kind": "dab"}).json()[0]["name"] == "NOVA"
    dab.scan_state["found"] = []  # redémarrage : la mémoire est vide, la base garde la liste
    assert client.get("/api/directory", params={"kind": "dab"}).json()[0]["name"] == "NOVA"
    dab.scan_state["found"] = []


def test_scan_all(client, monkeypatch):
    from onderra import dab, sdr
    client.post("/api/stations", json={"id": "sud", "name": "Sud Radio", "url": "http://x/sud.mp3"})
    def fake_dab(base, chans):
        dab.scan_state.update(found=[{"channel": "6A", "sid": "0xf2", "name": "SUD RADIO", "url": "dab://6A/0xf2", "ensemble": "Lyon"},
                                     {"channel": "6A", "sid": "0xf3", "name": "NOVA", "url": "dab://6A/0xf3", "ensemble": "Lyon"}])
    def fake_fm(stop):
        sdr.fm_scan_state.update(found=[{"freq": 97.3, "name": "", "url": "fm://97.3"}])
    monkeypatch.setattr(dab, "scan", fake_dab)
    monkeypatch.setattr(sdr, "fm_scan", fake_fm)
    monkeypatch.setattr("shutil.which", lambda n: "/bin/true")
    assert client.post("/api/radio/scan-all", json={}).status_code == 200
    for _ in range(50):
        st = client.get("/api/radio/scan-all").json()
        if not st["running"] and st["report"]:
            break
        time.sleep(0.1)
    r = st["report"]
    assert r["added"] == ["NOVA"] and r["linked"] == ["SUD RADIO → Sud Radio"] and r["unnamed"] == ["FM 97.3"]
    assert client.core.db.one("SELECT favorite FROM stations WHERE id='dab-6A-f3'")["favorite"] == 0
    dab.scan_state["found"] = []; sdr.fm_scan_state["found"] = []
    client.core.db.x("DELETE FROM kv WHERE k LIKE 'scan_found:%'")


def test_tune_during_scan(client, monkeypatch):
    from onderra import sdr
    client.post("/api/stations", json={"id": "fm-9", "name": "FM 106.1", "url": "fm://106.1"})
    sdr.ENGINE.scanning = True
    sdr.fm_scan_state.update(running=True, done=10, total=35, step="Deuxième lecture RDS")
    try:
        r = client.post("/api/stations/fm-9/tune")
        assert r.status_code == 409 and r.json()["detail"]["scan"] and "10/35" in r.json()["detail"]["message"]
        assert client.post("/api/radio/scan-stop").json()["ok"] and sdr.fm_scan_state["cancel"]
    finally:
        sdr.ENGINE.scanning = False
        sdr.fm_scan_state.update(running=False, cancel=False)
    from onderra import sources
    st = client.core.db.one("SELECT * FROM stations WHERE id='fm-9'")
    assert sources.refresh_guide_status(client.core.db, st, client.core.settings()) == 0


def test_priority_and_key_favorites(client):
    core = client.core
    tm = core.tuners
    client.post("/api/stations", json={"id": "rtl", "name": "RTL", "url": "http://127.0.0.1:1/rtl.mp3"})
    client.post("/api/stations/rtl/sources", json={"url": "dab://6A/0xf1"})
    st = {s["id"]: s for s in core.db.q("SELECT * FROM stations")}
    now = time.time()
    tm.want("rtl", "listen", now + 600)
    assert tm.choose_sources(st, {"rtl"}, now)["rtl"].startswith("http")
    # priorité d'écoute réglée dans l'Admin : DAB+ d'abord
    client.put("/api/settings", json={"source_priority": {"listen": ["dab", "web", "fm"]}})
    assert tm.choose_sources(st, {"rtl"}, now)["rtl"] == "dab://6A/0xf1"
    # source fixée dans la fiche, puis retour en automatique
    client.put("/api/stations/rtl/source", json={"url": "http://127.0.0.1:1/rtl.mp3"})
    assert client.get("/api/stations/rtl/sources").json()["auto"] is False
    st = {s["id"]: s for s in core.db.q("SELECT * FROM stations")}
    assert tm.choose_sources(st, {"rtl"}, now)["rtl"].startswith("http")
    client.put("/api/stations/rtl/source", json={"auto": True})
    assert client.get("/api/stations/rtl/sources").json()["auto"] is True
    tm.wants.clear()
    # une radio de la clé ajoutée sans étoile : liste générale, pas favoris ; jumelle favorite : source ajoutée
    r = client.post("/api/stations", json={"id": "fm-104-5", "name": "Chérie FM", "url": "fm://104.5", "favorite": False}).json()
    assert not r.get("merged") and core.db.one("SELECT favorite FROM stations WHERE id='fm-104-5'")["favorite"] == 0
    r = client.post("/api/stations", json={"id": "dab-6A-f1", "name": "RTL", "url": "dab://6A/0xf2", "favorite": False}).json()
    assert r.get("merged") and r["id"] == "rtl"
    # anciens favoris venus de la clé : listés puis retirés
    client.post("/api/stations", json={"id": "fm-99-8", "name": "FM 99.8", "url": "fm://99.8"})
    assert [x["id"] for x in client.get("/api/radio/key-favorites").json()] == ["fm-99-8"]
    assert client.post("/api/radio/key-favorites/unfavorite").json()["count"] == 1
    assert client.get("/api/radio/key-favorites").json() == []
    tm.shutdown()


def test_resets_and_undo(client):
    core = client.core
    client.post("/api/stations", json={"id": "rtl", "name": "RTL", "url": "http://127.0.0.1:1/rtl.mp3"})
    client.post("/api/stations/rtl/sources", json={"url": "fm://104.3"})
    client.post("/api/stations", json={"id": "fm-99-8", "name": "Nostalgie", "url": "fm://99.8"})
    client.post("/api/stations", json={"id": "dab-6A-f3", "name": "Fun Radio", "url": "dab://6A/0xf3"})
    core.db.set("scan_found:fm", [{"url": "fm://99.8", "name": "Nostalgie"}])
    client.put("/api/settings", json={"sport_on_air": False, "ha_url": "http://ha:8123"})
    # favoris par défaut = ceux qui ont un flux internet
    info = client.get("/api/admin/reset").json()
    assert [x["id"] for x in info["default_favorites"]] == ["rtl"] and not info["can_undo"]
    assert client.post("/api/admin/reset/favorites").json()["ok"]
    favs = {s["id"] for s in core.db.q("SELECT id FROM stations WHERE favorite=1")}
    assert favs == {"rtl"}
    # FM : radio FM seule retirée, source FM retirée de RTL, résultats effacés
    client.post("/api/admin/reset/fm")
    ids = {s["id"] for s in core.db.q("SELECT id FROM stations")}
    assert "fm-99-8" not in ids and "dab-6A-f3" in ids
    assert [s["kind"] for s in client.get("/api/stations/rtl/sources").json()["sources"]] == ["web"]
    assert core.db.get("scan_found:fm") is None
    # paramètres : remis par défaut, adresse HA gardée
    client.post("/api/admin/reset/settings")
    s = client.get("/api/state").json()["settings"]
    assert s["sport_on_air"] is True and s["ha_url"] == "http://ha:8123"
    # annuler la dernière (paramètres) puis l'avant-dernière (FM)
    assert client.post("/api/admin/reset/undo").json()["ok"]
    assert client.get("/api/state").json()["settings"]["sport_on_air"] is False
    client.post("/api/admin/reset/undo")
    assert core.db.one("SELECT 1 FROM stations WHERE id='fm-99-8'")
    log = client.get("/api/admin/reset").json()["log"]
    assert [l["kind"] for l in log][:2] == ["undo", "undo"] and len(log) == 5
    # refusé pendant un enregistrement
    core.db.x("INSERT INTO recordings(id,station_id,title,start,end,status) VALUES(901,'rtl','x',0,1,'recording')")
    assert client.post("/api/admin/reset/dab").status_code == 409
    core.tuners.shutdown()


def test_link_directory(client, monkeypatch):
    from onderra import linkdir, sources
    rows = {"Nostalgie": [{"name": "Nostalgie", "url": "https://n.example/nostalgie.mp3", "favicon": "https://n.example/logo.png",
                           "homepage": "https://nostalgie.fr", "tags": "oldies", "country": "FR", "codec": "MP3", "bitrate": 128}],
            "NRJ": [{"name": "NRJ", "url": "https://n.example/nrj.mp3", "country": "FR"},
                    {"name": "NRJ Lyon", "url": "https://n.example/nrjlyon.mp3", "country": "FR"},
                    {"name": "NRJ Hits", "url": "https://n.example/hits.mp3", "country": "FR"}],
            "Radio Classique": [{"name": "Radio Classique", "url": "https://n.example/rc.mp3", "country": "FR"},
                                {"name": "Radio Classique Lounge", "url": "https://n.example/rcl.mp3", "country": "FR"}]}
    monkeypatch.setattr(sources, "directory_search", lambda q, limit=40, **k: rows.get(q, []))
    assert linkdir.search_name("NOSTALGI") == "Nostalgie"
    core = client.core
    client.post("/api/stations", json={"id": "fm-99-8", "name": "NOSTALGI", "url": "fm://99.8", "favorite": False})
    client.post("/api/stations", json={"id": "fm-104-5", "name": "CLASSIQ", "url": "fm://104.5", "favorite": False})
    client.post("/api/stations", json={"id": "fm-100-1", "name": "XYZ", "url": "fm://100.1", "favorite": False})
    rep = linkdir.link_all(core.db)
    st = core.db.one("SELECT * FROM stations WHERE id='fm-99-8'")
    assert st["name"] == "Nostalgie" and st["favicon"] == "https://n.example/logo.png" and st["homepage"] == "https://nostalgie.fr"
    kinds = sorted(s["kind"] for s in client.get("/api/stations/fm-99-8/sources").json()["sources"])
    assert kinds == ["fm", "web"]
    # « Radio Classique » : un seul nom compact (classique) parmi les résultats identiques → sûr ; Lounge filtré
    assert any(x.startswith("CLASSIQ") for x in rep["linked"]) and rep["none"] == ["XYZ"]
    # choix manuel depuis la fiche
    r = client.get("/api/stations/fm-100-1/directory", params={"q": "NRJ"}).json()
    assert len(r["results"]) == 3
    res = client.post("/api/stations/fm-100-1/directory", json=r["results"][0]).json()
    assert res["source"] and res["station"]["name"] == "XYZ"
    assert client.get("/api/stations/fm-100-1/directory").json()["linked"]["name"] == "NRJ"


def test_images_right_station(client):
    from onderra import artwork
    # pas de pochette pour un nom de radio / d'émission, ni pour une réponse Deezer qui n'est pas le morceau
    assert artwork.track_art("RTL - Les Grosses Têtes", avoid=["RTL", "Les Grosses Têtes"]) == (None, None)
    d = {"title": "Bohemian Rhapsody (Remastered 2011)", "artist": {"name": "Queen"}}
    assert artwork._same_track(d, "Queen", "Bohemian Rhapsody")
    assert not artwork._same_track({"title": "Les Grosses Têtes", "artist": {"name": "Philippe Bouvard"}}, "RTL", "Les Grosses Têtes")
    # image commune à plusieurs émissions différentes d'une radio : retirée (logo à la place)
    core = client.core
    now = time.time()
    rows = [("rtl", now, now + 3600, "Matin", "https://x/generic.jpg"), ("rtl", now + 3600, now + 7200, "Midi", "https://x/generic.jpg"),
            ("rtl", now + 7200, now + 9000, "Soir", "https://x/soir.jpg")]
    for r in rows:
        core.db.x("INSERT INTO guide(station_id,start,end,title,image) VALUES(?,?,?,?,?)", r)
    artwork.clean_shared_images(core.db)
    imgs = {r["title"]: r["image"] for r in core.db.q("SELECT title,image FROM guide WHERE station_id='rtl'")}
    assert imgs == {"Matin": "", "Midi": "", "Soir": "https://x/soir.jpg"}
    # logo choisi à la main, servi depuis le serveur, puis retour au logo automatique
    client.post("/api/stations", json={"id": "rtl", "name": "RTL", "url": "http://127.0.0.1:1/rtl.mp3"})
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 300
    st = client.post("/api/stations/rtl/logo", content=png, headers={"Content-Type": "image/png"}).json()
    assert st["art"].startswith("api/images/own-rtl-")
    got = client.get("/" + st["art"])
    assert got.status_code == 200 and got.content == png
    assert client.post("/api/stations/rtl/logo", content=b"<svg onload=x>").status_code == 400
    assert client.get("/api/images/..%2Fonderra.db").status_code == 404
    assert client.delete("/api/stations/rtl/logo").json()["art"] in (None, "")
    core.tuners.shutdown()


def test_now_details(client, monkeypatch):
    from onderra import details
    assert details.guests_of("Invités : Marie Curie et Albert Camus. Avec Yves Calvi", ["Yves Calvi"]) == ["Marie Curie", "Albert Camus"]
    seen = []
    monkeypatch.setattr(details, "person", lambda db, n, c, ok=details.PERSON_OK: (seen.append(n), {"name": n, "extract": "x", "description": "journaliste"})[1])
    monkeypatch.setattr(details, "show", lambda db, t, s, c: None)
    core = client.core
    client.post("/api/stations", json={"id": "rtl", "name": "RTL", "url": "http://127.0.0.1:1/rtl.mp3"})
    now = time.time()
    core.db.x("INSERT INTO guide(station_id,start,end,title,hosts,description) VALUES('rtl',?,?,'RTL Matin','Yves Calvi',"
              "'Invité : Jean Dupont.')", (now - 60, now + 3600))
    core.db.x("INSERT INTO nowplaying(station_id,at,title) VALUES('rtl',?,'RTL - RTL Matin')", (now - 30,))
    d = client.get("/api/stations/rtl/details").json()
    assert d["show"]["title"] == "RTL Matin" and d["show"]["description"] == "Invité : Jean Dupont."
    assert [h["name"] for h in d["hosts"]] == ["Yves Calvi"] and [g["name"] for g in d["guests"]] == ["Jean Dupont"]
    assert d["track"] is None  # « RTL - RTL Matin » n'est pas un morceau
    core.tuners.shutdown()


def test_recording_survives_lost_buffer(client, station):
    core = client.core
    client.post("/api/stations", json={"id": "custom-r", "name": "R", "url": station})
    client.post("/api/stations/custom-r/tune")
    wait_segments(core, "custom-r", 4)
    segs = core.tuners.segments("custom-r")
    rid = core.db.x("INSERT INTO recordings(station_id,title,start,end,status,created) VALUES('custom-r','Grosses Têtes',?,?,'recording',?)",
                    (segs[0]["start"], segs[-1]["start"] + segs[-1]["duration"], time.time()))
    r = core.db.one("SELECT * FROM recordings WHERE id=?", (rid,))
    assert core.recorder.sync_parts(r) == len(segs)  # copiés dans /data au fil de l'eau
    # redémarrage : le tampon en mémoire est vidé (deux segments disparus)
    for sg in segs[:2]:
        (core.tuners.root / sg["file"]).unlink()
    out = core.recorder.export(rid)
    assert out["status"] == "done", out
    assert not core.recorder.parts_dir(rid).exists()
    # un enregistrement sans aucun morceau gardé : message clair, et « Réessayer » possible
    rid2 = core.db.x("INSERT INTO recordings(station_id,title,start,end,status,created) VALUES('custom-r','Vide',1,2,'failed',?)", (time.time(),))
    got = client.post(f"/api/recordings/{rid2}/retry").json()
    assert got["status"] == "failed" and "redémarré" in got["error"]
    core.tuners.shutdown()


def test_recording_tries_next_source(client):
    core = client.core
    tm = core.tuners
    client.post("/api/stations", json={"id": "rtl", "name": "RTL", "url": "http://127.0.0.1:1/a.mp3"})
    client.post("/api/stations/rtl/sources", json={"url": "http://127.0.0.1:1/b.mp3"})
    client.post("/api/stations/rtl/sources", json={"url": "fm://104.3"})
    st = {s["id"]: s for s in core.db.q("SELECT * FROM stations")}
    now = time.time()
    tm.want("rtl", "rec1", now + 600)
    assert tm.choose_sources(st, {"rtl"}, now)["rtl"].endswith("a.mp3")
    T = lambda url: type("T", (), {"url": url, "fails": 3, "last_error": "404"})()
    tm.tuners["rtl"] = T("http://127.0.0.1:1/a.mp3")
    assert tm.choose_sources(st, {"rtl"}, now)["rtl"].endswith("b.mp3")  # autre flux internet d'abord
    tm.tuners["rtl"] = T("http://127.0.0.1:1/b.mp3")
    assert tm.choose_sources(st, {"rtl"}, now)["rtl"] == "fm://104.3"  # puis l'antenne
    tm.tuners.clear()
    # après un redémarrage, un enregistrement « en cours » est repris (la radio est de nouveau voulue)
    core.db.x("INSERT INTO recordings(station_id,title,start,end,status,created) VALUES('rtl','GT',?,?,'recording',?)", (now - 600, now + 600, now))
    tm.wants.clear()
    core.recorder.tick(now)
    assert any(k.startswith("rec") for k in tm.wants.get("rtl", {}))
    tm.shutdown()


def test_blocked_source_is_explained(client, monkeypatch):
    import socket
    from onderra import sources, tuner as tmod
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, p, *a, **k: [(0, 0, 0, "", ("0.0.0.0", 0))])
    msg = tmod.explain_error("https://audio.bfmtv.com/rmc.mp3", "Connection to tcp://audio.bfmtv.com:443 failed: Connection refused")
    assert "bloquée par le DNS" in msg and "audio.bfmtv.com" in msg
    assert tmod.explain_error("fm://99.8", "x") == "x"
    core = client.core
    client.post("/api/stations", json={"id": "rmc", "name": "RMC", "url": "https://audio.bfmtv.com/rmc.mp3"})
    now = time.time()
    core.db.x("INSERT INTO recordings(station_id,title,start,end,status,created) VALUES('rmc','GG',?,?,'scheduled',?)", (now + 3600, now + 7200, now))
    monkeypatch.setattr(sources, "probe", lambda u, timeout=8: "adresse bloquée par le DNS du réseau (audio.bfmtv.com → 0.0.0.0)")
    core.check_sources(now)
    rec = [r for r in client.get("/api/recordings").json() if r["station_id"] == "rmc"][0]
    assert "bloquée" in rec["warning"]
    # pendant l'enregistrement : la raison est gardée et reprise dans l'échec
    rid = rec["id"]
    core.db.x("UPDATE recordings SET start=?, end=?, status='recording' WHERE id=?", (now - 120, now - 60, rid))
    tm = core.tuners
    tm.tuners["rmc"] = type("T", (), {"url": "https://audio.bfmtv.com/rmc.mp3", "fails": 4, "last_error": msg,
                                      "running": lambda self: False})()
    core.recorder.note_via(core.db.one("SELECT * FROM recordings WHERE id=?", (rid,)))
    tm.tuners.clear()
    out = core.recorder.export(rid)
    assert out["status"] == "failed" and "bloquée par le DNS" in out["error"]
    tm.shutdown()


def test_sync_sources(client):
    from onderra import multisource
    core = client.core
    db = core.db
    client.post("/api/stations", json={"id": "rtl", "name": "RTL", "url": "http://127.0.0.1:1/rtl.mp3"})
    client.post("/api/stations", json={"id": "fm-104-3", "name": "RTL", "url": "fm://104.3", "favorite": False, "separate": True})
    client.post("/api/stations", json={"id": "fip", "name": "FIP", "url": "http://127.0.0.1:1/fip.mp3", "favorite": False})
    found = [{"url": "fm://104.3", "name": "RTL", "kind": "fm"}, {"url": "dab://6A/0xf1", "name": "FIP", "kind": "dab"}]
    rep = multisource.sync(db, found, {"fm", "dab"})
    # la fiche FM « RTL » rejoint la fiche RTL ; FIP reçoit sa source DAB+ ; favoris inchangés
    assert not db.one("SELECT 1 FROM stations WHERE id='fm-104-3'")
    kinds = sorted(x["kind"] for x in multisource.sources_of(db.one("SELECT * FROM stations WHERE id='rtl'")))
    assert kinds == ["fm", "web"] and rep["merged"]
    fip = db.one("SELECT * FROM stations WHERE id='fip'")
    assert fip["favorite"] == 0 and "dab://6A/0xf1" in [x["url"] for x in multisource.sources_of(fip)]
    # FIP plus captée en DAB+ à la recherche suivante : sa source DAB+ disparaît ; une source à la main reste
    client.post("/api/stations/rtl/sources", json={"url": "fm://99.9"})
    rep = multisource.sync(db, [{"url": "fm://104.3", "name": "RTL", "kind": "fm"}], {"fm", "dab"})
    assert [x["url"] for x in multisource.sources_of(db.one("SELECT * FROM stations WHERE id='fip'"))] == ["http://127.0.0.1:1/fip.mp3"]
    rtl = [x["url"] for x in multisource.sources_of(db.one("SELECT * FROM stations WHERE id='rtl'"))]
    assert "fm://99.9" in rtl and "fm://104.3" in rtl
    # bande jamais scannée : rien n'est retiré
    multisource.sync(db, [], set())
    assert "fm://104.3" in [x["url"] for x in multisource.sources_of(db.one("SELECT * FROM stations WHERE id='rtl'"))]
    core.tuners.shutdown()


def test_reliability_batch(client, monkeypatch):
    import httpx
    from onderra import details, multisource, rflive
    core, db = client.core, client.core.db
    # 1) notification HA quand un enregistrement rate
    sent = []
    monkeypatch.setattr(httpx, "post", lambda url, json=None, headers=None, timeout=None: (sent.append((url, json)), type("R", (), {"status_code": 200})())[1])
    client.put("/api/settings", json={"ha_url": "http://ha:8123", "ha_token": "t", "ha_notify": "notify.mobile_app_x"})
    client.post("/api/stations", json={"id": "rmc", "name": "RMC", "url": "http://127.0.0.1:1/rmc.mp3"})
    rid = db.x("INSERT INTO recordings(station_id,title,start,end,status,created) VALUES('rmc','GG',1,2,'recording',?)", (time.time(),))
    core.recorder.export(rid)
    assert sent and sent[-1][0] == "http://ha:8123/api/services/notify/mobile_app_x" and "GG" in sent[-1][1]["message"]
    assert client.post("/api/notify/test").json()["ok"]
    # 2) sauvegarde de nuit
    name = core.nightly_backup()
    assert name and (core.data / "sauvegardes" / name).exists() and core.nightly_backup() is None
    # 3) tampon sur disque par défaut
    assert core.buffer_dir == core.data / "buffer"
    # 7) même flux en http et https : une seule fiche
    client.post("/api/stations", json={"id": "rc1", "name": "Radio Courtoisie", "url": "http://x.example/courtoisie.mp3"})
    client.post("/api/stations", json={"id": "rc2", "name": "Radio Courtoisie HD", "url": "https://x.example/courtoisie.mp3", "favorite": False, "separate": True})
    multisource.sync(db, [], set())
    assert len([1 for x in db.q("SELECT id FROM stations WHERE id IN ('rc1','rc2')")]) == 1
    # 8) stations FM sans nom : listées puis retirées
    client.post("/api/stations", json={"id": "fm-97-3", "name": "FM 97.3", "url": "fm://97.3", "favorite": False})
    assert [u["id"] for u in client.get("/api/radio/unnamed").json()] == ["fm-97-3"]
    assert client.post("/api/radio/unnamed/remove").json()["count"] == 1
    # 6) animateur absent de la grille : repris d'un autre jour de la même émission
    now = time.time()
    db.x("INSERT INTO guide(station_id,start,end,title,hosts) VALUES('rmc',?,?,'Les Grandes Gueules','Alain Marschall, Olivier Truchot')", (now - 86400, now - 80000))
    db.x("INSERT INTO guide(station_id,start,end,title) VALUES('rmc',?,?,'Les Grandes Gueules')", (now - 60, now + 3600))
    monkeypatch.setattr(details, "person", lambda db, n, c, ok=None: {"name": n})
    monkeypatch.setattr(details, "show", lambda db, t, s, c: None)
    d = client.get("/api/stations/rmc/details").json()
    assert [h["name"] for h in d["hosts"]] == ["Alain Marschall", "Olivier Truchot"]
    # 5) format livemeta de Radio France
    raw = {"steps": {"a": {"titleConcept": "Le 7/10", "title": "L'invité", "anime": "Nicolas Demorand", "start": 1797000000, "end": 1797003600}},
           "levels": [{"items": ["a"], "position": 0}]}
    assert rflive.parse(rflive.from_livemeta(raw))["now"]["hosts"] == "Nicolas Demorand"
    core.tuners.shutdown()


def test_activity_panel(client):
    core, db = client.core, client.core.db
    client.post("/api/stations", json={"id": "rtl", "name": "RTL", "url": "http://127.0.0.1:1/rtl.mp3"})
    now = time.time()
    db.x("INSERT INTO recordings(station_id,title,start,end,status,created) VALUES('rtl','Les Grosses Têtes',?,?,'recording',?)", (now - 600, now + 600, now))
    with core._act("guide", "Lecture de la grille : RTL") as a:
        assert any(x["label"].startswith("Lecture") for x in client.get("/api/activity").json()["running"])
        a.result = "42 émissions"
    act = client.get("/api/activity").json()
    rec = [x for x in act["running"] if x["kind"] == "rec"][0]
    assert "Grosses Têtes" in rec["label"] and 40 <= rec["progress"] <= 60
    assert act["recent"][0]["result"] == "42 émissions"
    core.tuners.shutdown()


def test_options_search_progress_alarms(client):
    st = client.post("/api/stations", json={"name": "Radio Essai", "url": "http://127.0.0.1:1/x", "id": "custom-essai"}).json()
    sid = st["id"]
    # options par radio : masquée, qualité, marges
    r = client.patch(f"/api/stations/{sid}", json={"hidden": 1, "kbps": 128, "margin_before": 2, "margin_after": 99}).json()
    assert r["hidden"] == 1 and r["kbps"] == 128 and r["margin_before"] == 2 and r["margin_after"] == 60
    assert sid not in [s["id"] for s in client.get("/api/stations").json()]
    assert sid in [s["id"] for s in client.get("/api/stations?hidden=true").json()]
    client.patch(f"/api/stations/{sid}", json={"margin_after": 5})
    t = time.time() + 3600
    rec = client.post("/api/recordings", json={"station_id": sid, "start": t, "end": t + 600, "title": "Le Journal"}).json()
    assert rec["start"] == pytest.approx(t - 120) and rec["end"] == pytest.approx(t + 900)
    exact = client.post("/api/recordings", json={"station_id": sid, "start": t, "end": t + 600, "exact": True}).json()
    assert exact["start"] == pytest.approx(t)
    # émission enregistrée à chaque fois : marges appliquées, une seule fois par diffusion
    sh = client.post("/api/shows", json={"station_id": sid, "title": "Matinale", "days": "0123456", "start": "07:00", "duration": 60, "record": 1, "keep": 3}).json()
    client.core.recorder.tick()
    client.core.recorder.tick()
    rs = [x for x in client.get("/api/recordings").json() if x.get("show_id") == sh["id"]]
    assert rs and all(round(x["end"] - x["start"]) == 3600 + 120 + 300 for x in rs)
    assert len({round(x["start"]) for x in rs}) == len(rs)
    # recherche globale, sans accents ni majuscules
    res = client.get("/api/search?q=essai").json()
    assert [s["id"] for s in res["stations"]] == [sid]
    assert [x["title"] for x in client.get("/api/search?q=journal").json()["recordings"]] == ["Le Journal"]
    # reprise entre appareils
    client.put("/api/progress", json={"item": "ep:1:abc", "position": 125, "duration": 3000, "meta": {"kind": "episode", "url": "http://x/a.mp3", "title": "Épisode"}})
    assert client.get("/api/progress?item=ep:1:abc").json()["position"] == 125
    rec_ = client.get("/api/progress/recent").json()
    assert rec_[0]["meta"]["title"] == "Épisode"
    # réveils
    assert client.put("/api/alarms", json=[{"time": "7h", "station_id": sid, "entity_id": "media_player.x"}]).status_code == 400
    a = client.put("/api/alarms", json=[{"time": "07:00", "days": "01234", "station_id": sid, "entity_id": "media_player.salon", "volume": 300}]).json()
    assert a[0]["volume"] == 100 and a[0]["id"] and client.get("/api/alarms").json()[0]["time"] == "07:00"


def test_share_clip(client, station):
    st = client.post("/api/stations", json={"name": "Clip FM", "url": station, "id": "custom-clip"}).json()
    client.core.tuners.touch(st["id"])
    wait_segments(client.core, st["id"], 3)
    segs = client.core.tuners.segments(st["id"])
    a = segs[0]["start"]
    assert client.post("/api/clips", json={"station_id": st["id"], "start": a, "end": a + 2}).status_code == 400
    r = client.post("/api/clips", json={"station_id": st["id"], "start": a + 1, "end": a + 9, "title": "Extrait"})
    assert r.status_code == 200, r.text
    tok = r.json()["token"]
    assert client.get(f"/clip/{tok}.m4a").status_code == 200
    assert "Extrait" in client.get(f"/clip/{tok}").text
    assert client.get("/clip/0000000000000000").status_code == 404


def _ad_recording(path):
    """Enregistrement synthétique : parole, jingle, pubs, jingle, parole… (deux pages de pub)."""
    import subprocess
    import numpy as np
    rng = np.random.default_rng(1)
    sr = 16000

    def talk(sec):
        t = np.arange(int(sec * sr)) / sr
        f = 200 + 150 * np.sin(2 * np.pi * 0.3 * t + rng.uniform(0, 6))
        return 0.2 * np.sin(2 * np.pi * np.cumsum(f) / sr) * (0.5 + 0.5 * np.sin(2 * np.pi * 3 * t)) + 0.05 * rng.standard_normal(len(t))

    def ads(sec):
        t = np.arange(int(sec * sr)) / sr
        return 0.12 * np.sign(np.sin(2 * np.pi * (300 + 200 * rng.random()) * t)) + 0.05 * rng.standard_normal(len(t))

    t = np.arange(sr // 2) / sr
    jingle = np.concatenate([0.3 * np.sin(2 * np.pi * n * t) for n in (523, 659, 784, 1046, 784, 659)])
    parts = [talk(120), jingle, ads(60), jingle, talk(150), jingle, ads(45), jingle, talk(60)]
    x = np.concatenate(parts)
    bounds = np.cumsum([0] + [len(p) for p in parts]) / sr
    raw = path.with_suffix(".raw")
    (x * 32767).astype(np.int16).tofile(raw)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "s16le", "-ar", str(sr), "-ac", "1", "-i", str(raw),
                    "-c:a", "aac", "-b:a", "64k", str(path)], check=True)
    return bounds


def test_ad_cut_learn_and_restore(client):
    import json as _json
    from onderra import adcut
    core = client.core
    client.post("/api/stations", json={"name": "Radio Pub", "url": "http://127.0.0.1:1/x", "id": "custom-pub"})
    f = core.recorder.dir / "pub.m4a"
    bounds = _ad_recording(f)
    t0 = time.time() - 1000
    rid = core.db.x("INSERT INTO recordings(station_id,title,start,end,status,file,size,created) VALUES(?,?,?,?,?,?,?,?)",
                    ("custom-pub", "Émission", t0, t0 + bounds[-1], "done", "pub.m4a", f.stat().st_size, time.time()))
    # marque la 1re page de pub (approximativement), dans le lecteur
    r = client.post(f"/api/recordings/{rid}/ads/learn", json={"start": bounds[2] + 1, "end": bounds[4] - 1})
    assert r.status_code == 200 and r.json()["learned"] == 2
    for _ in range(100):
        d = client.get(f"/api/recordings/{rid}/ads").json()
        if d["state"] != "en cours":
            break
        time.sleep(0.3)
    assert d["state"].startswith("done"), d
    on = [c for c in d["cuts"] if c["on"]]
    assert len(on) == 2, on  # la page marquée + l'autre, retrouvée grâce aux jingles
    assert abs(on[1]["start"] - bounds[6]) < 4 and abs(on[1]["end"] - bounds[8]) < 4
    rec = core.db.one("SELECT * FROM recordings WHERE id=?", (rid,))
    assert rec["file"].endswith("-sanspub.m4a") and rec["file_orig"] == "pub.m4a"
    listed = [x for x in client.get("/api/recordings").json() if x["id"] == rid][0]
    assert listed["ads_summary"]["count"] == 2
    assert client.get(f"/api/recordings/{rid}/audio?orig=1").status_code == 200
    # remettre toutes les coupures : retour à l'original
    cuts = [{**c, "on": False} for c in d["cuts"]]
    client.put(f"/api/recordings/{rid}/ads", json={"cuts": cuts})
    for _ in range(100):
        rec = core.db.one("SELECT * FROM recordings WHERE id=?", (rid,))
        if rec["ads_state"] != "en cours":
            break
        time.sleep(0.3)
    assert rec["file"] == "pub.m4a" and rec["file_orig"] is None
    assert all(not c["on"] for c in _json.loads(rec["ads"]))
    # passage vers l'original
    assert adcut.to_original(130, [{"start": 100, "end": 160, "on": True}]) == 190


def test_icy_ad_markers():
    from onderra import adcut
    from onderra.tuner import META_RE, LEVEL_RE
    line = "[http @ 0x55] [verbose] Metadata update for durationMilliseconds: 30000"
    m = META_RE.search(line)
    assert m and m.group(1) == "durationMilliseconds" and m.group(2) == "30000"
    assert LEVEL_RE.match(line).group(1) == "verbose"
    assert LEVEL_RE.sub("", "[mp3 @ 0x1] [warning] invalid file") == "invalid file"
    s = 1000.0
    ev = [{"at": s + 10, "k": "StreamTitle", "v": "RMC"},
          {"at": s + 100, "k": "StreamTitle", "v": "Spot"}, {"at": s + 100.2, "k": "adw_ad", "v": "true"},
          {"at": s + 100.3, "k": "durationMilliseconds", "v": "30000"},
          {"at": s + 130, "k": "StreamTitle", "v": "Spot 2"}, {"at": s + 130.1, "k": "durationMilliseconds", "v": "20000"},
          {"at": s + 150, "k": "StreamTitle", "v": "Les Grandes Gueules"},
          {"at": s + 300, "k": "StreamTitle", "v": "Publicité"}]
    br = adcut.icy_breaks(ev, s, s + 500)
    assert br[0]["start"] == 100 and br[0]["end"] == 150 and br[0]["source"] == "régie"
    assert br[1]["start"] == 300


def test_tunein_prefers_parent_station(monkeypatch):
    from onderra import tunein
    res = [{"id": "s187916", "text": "RIRE ET CHANSONS SKETCHES"}, {"id": "s186170", "text": "Rire et Chansons Canulars"},
           {"id": "s14877", "text": "RIRE & CHANSONS"}]
    monkeypatch.setattr(tunein, "candidates", lambda q, c, types=True: res)
    assert tunein.ranked("Rire et Chansons")[0] == "s14877"
    assert tunein.search("RIRE ET CHANSONS") == "s14877"


# ---------------------------------------------------------------- Plex
def _probe(path):
    import json
    import subprocess
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def test_plex_playlist_and_guide(client):
    import xml.etree.ElementTree as ET
    db = client.core.db
    for i, n in (("a", "Radio A"), ("b", "Rire & \"Chansons\""), ("c", "Cachée")):
        client.post("/api/stations", json={"id": i, "name": n, "url": f"http://x/{i}.mp3"})
    db.x("UPDATE stations SET hidden=1 WHERE id='c'")
    client.put("/api/myradio", json=[{"name": "Matin", "items": []}])
    now = time.time()
    db.x("INSERT INTO guide(station_id,start,end,title,hosts) VALUES('a',?,?,'Le <Débat>\x01','Léa')", (now - 600, now + 1800))
    db.x("INSERT INTO guide(station_id,start,end,title) VALUES('a',?,?,'Chevauche')", (now + 1200, now + 5000))
    pl = client.get("/plex/playlist.m3u").text
    assert pl.count("#EXTINF") == 3 and "Cachée" not in pl
    assert "http://testserver/plex/live/a.ts" in pl and 'tvg-chno="201"' in pl
    # le numéro d'une chaîne reste le même quand l'ordre des favoris change
    before = {c["id"]: c["number"] for c in client.get("/api/plex").json()["channels"]}
    client.post("/api/stations/order", json=["b", "a"])
    assert {c["id"]: c["number"] for c in client.get("/api/plex").json()["channels"]} == before
    root = ET.fromstring(client.get("/plex/guide.xml").content)
    ids = {c.get("id") for c in root.iter("channel")}
    assert all(f'tvg-id="{i}"' in pl for i in ids) and len(ids) == 3
    for cid in ids:       # programme sans trou ni chevauchement
        ps = [p for p in root.iter("programme") if p.get("channel") == cid]
        assert len(ps) > 80 and all(x.get("stop") == y.get("start") for x, y in zip(ps, ps[1:]))
    assert {"Le <Débat>", "Chevauche"} <= {p.findtext("title") for p in root.iter("programme")}
    assert client.get("/plex/image/a.jpg").content[:2] == b"\xff\xd8"
    assert client.get("/plex/live/inconnue.ts").status_code == 404


def test_plex_live_picture_and_sound(client, station, tmp_path):
    """Départ à froid : l'image et le silence partent tout de suite, puis le son de la radio, sans trou d'horodatage."""
    import subprocess
    import threading
    from onderra import plex
    core = client.core
    client.post("/api/stations", json={"id": "custom-p", "name": "Test", "url": station})
    core.tuners.start()
    ch = plex.Channel(core, lambda w: {"name": "Test", "title": "Essai", "track": w}, "custom-p")
    out, t0, first = tmp_path / "live.ts", time.time(), None
    timer = threading.Timer(30, ch.close)
    timer.start()
    with open(out, "wb") as fh:
        while chunk := ch.read():
            first = first or time.time() - t0
            fh.write(chunk)
    timer.join()
    assert first < 5 and not ch.dir.exists()
    kinds = {s["codec_type"]: s for s in _probe(out)["streams"]}
    assert kinds["video"]["codec_name"] == "h264" and kinds["video"]["height"] == 720 and kinds["audio"]["codec_name"] == "aac"
    pts = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(out)],
                         capture_output=True, text=True).stdout.replace(",", "").split()
    pts = [float(x) for x in pts]
    assert pts[-1] - pts[0] > 20 and max(b - a for a, b in zip(pts, pts[1:])) < 0.05
    vol = subprocess.run(["ffmpeg", "-hide_banner", "-sseof", "-4", "-i", str(out), "-vn", "-af", "volumedetect", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    assert float(vol.split("mean_volume:")[1].split()[0]) > -40      # la radio, pas le silence


def test_plex_library(client):
    import subprocess
    from onderra import plex
    core, db = client.core, client.core.db
    client.post("/api/stations", json={"id": "s1", "name": "Radio/Un", "url": "http://x/1.mp3"})
    rec = core.data / "recordings"
    rec.mkdir(exist_ok=True)
    pod = core.poddl.root / "1"
    pod.mkdir(parents=True)
    for f in (rec / "a.m4a", pod / "e.mp3"):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc", "-t", "1", str(f)], check=True)
    now = time.time()
    rid = db.x("INSERT INTO recordings(station_id,title,start,end,status,file,created) VALUES('s1','Le Débat : suite',?,?,'done','a.m4a',?)", (now - 60, now, now))
    pid = db.x("INSERT INTO podcasts(feed_url,title) VALUES('http://f','Mon podcast')")
    db.x("INSERT INTO episodes(podcast_id,guid,title,published,audio_url,local_file,dl) VALUES(?,'g1','Ép. 1',?,'http://a/1.mp3','1/e.mp3','done')", (pid, now))
    assert plex.sync_library(core)["files"] == 0            # rien tant que le réglage est coupé
    client.put("/api/settings", json={"plex_library": True})
    assert plex.sync_library(core) == {"files": 2, "added": 2, "removed": 0}
    assert plex.sync_library(core)["added"] == 0
    root = core.data / "plex"
    m4a = next(root.rglob("*.m4a"))
    assert m4a.relative_to(root).parts[:2] == ("Radio Un", "Le Débat suite")
    tags = _probe(m4a)["format"]["tags"]
    assert tags["album"] == "Le Débat : suite" and tags["album_artist"] == "Radio/Un"
    core.recorder.delete(rid)
    (root / "a-moi.txt").write_text("x")
    assert plex.sync_library(core)["removed"] == 1 and not m4a.parent.exists()
    client.put("/api/settings", json={"plex_library": False})
    plex.sync_library(core)
    assert [f.name for f in root.rglob("*") if f.is_file()] == ["a-moi.txt"]


def test_listeners_and_remote_stop(client, station):
    st = client.post("/api/stations", json={"name": "Ecoute FM", "url": station, "id": "custom-ear"}).json()
    client.core.tuners.touch(st["id"])
    wait_segments(client.core, st["id"], 1)
    b = {"client": "phone1", "name": "iPhone · Safari", "station_id": st["id"], "kind": "live", "title": "Ecoute FM", "playing": True}
    assert client.post("/api/listen/beat", json=b).json()["stop"] is False
    client.post("/api/listen/beat", json={**b, "client": "pc1", "name": "PC Windows · Chrome"})
    d = client.get("/api/listen").json()
    assert {x["client"] for x in d["listeners"]} == {"phone1", "pc1"}
    radio = next(r for r in d["radios"] if r["station_id"] == st["id"])
    assert "écoute" in radio["why"] and radio["closable"]
    # couper le téléphone depuis le PC : son prochain signal lui dit de s'arrêter
    assert client.post("/api/listen/phone1/stop", json={"by": "PC Windows · Chrome"}).json()["ok"]
    r = client.post("/api/listen/beat", json=b).json()
    assert r["stop"] is True and r["by"] == "PC Windows · Chrome"
    # le PC écoute encore : la radio reste ouverte ; une fois fermée, plus de besoin « écoute »
    assert client.core.tuners.wants[st["id"]].get("listen")
    client.post(f"/api/listen/radios/{st['id']}/close")
    assert "listen" not in client.core.tuners.wants.get(st["id"], {})
    assert client.post("/api/listen/beat", json={**b, "client": "pc1"}).json()["stop"] is True
    # un enregistrement en cours protège la radio
    client.core.tuners.want(st["id"], "rec99", time.time() + 600)
    client.core.tuners.touch(st["id"])
    client.core.tuners.tick()
    radio = next(r for r in client.get("/api/listen").json()["radios"] if r["station_id"] == st["id"])
    assert "enregistrement" in radio["why"] and not radio["closable"]


def test_hls_source_starts_fast():
    """Sur une liste HLS, « reconnect_at_eof » relit la liste en boucle : RTL restait muette 80 s au démarrage."""
    from pathlib import Path as P
    from onderra.tuner import ffmpeg_command
    assert "-reconnect_at_eof" not in ffmpeg_command("https://x/live/master.m3u8?a=1", P("/tmp"), 1, 96, meta=True)
    assert "-reconnect_at_eof" in ffmpeg_command("https://x/live.mp3", P("/tmp"), 1, 96, meta=True)


def test_plex_logos(client):
    """Logo SVG converti sans être déformé, adresse disparue remplacée par le logo de secours, sinon initiales."""
    import io
    from PIL import Image
    db, img = client.core.db, client.core.data / "images"
    img.mkdir(exist_ok=True)
    (img / "a.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 60 30"><rect width="60" height="30" fill="red"/></svg>')
    client.post("/api/stations", json={"id": "a", "name": "A", "url": "http://x/a.mp3"})
    client.post("/api/stations", json={"id": "b", "name": "B", "url": "http://x/b.mp3"})
    db.x("UPDATE stations SET logo_custom='api/images/disparu.png', logo_file='api/images/a.svg' WHERE id='a'")
    db.x("UPDATE stations SET logo_custom=NULL, logo_file=NULL, logo=NULL, favicon=NULL WHERE id='b'")
    a = Image.open(io.BytesIO(client.get("/plex/logo/a.png").content)).convert("RGB")
    assert a.size == (512, 512) and a.getpixel((256, 256))[1] < 60          # le logo rouge
    assert a.getpixel((256, 60)) == (255, 255, 255)                          # deux fois plus large que haut
    b = Image.open(io.BytesIO(client.get("/plex/logo/b.png").content)).convert("RGB")
    assert b.getpixel((5, 5)) == (196, 72, 48)
    assert "/plex/logo/a.png" in client.get("/plex/playlist.m3u").text


def test_podcast_episodes_same_day_integrale_first(client):
    import datetime as dt
    from zoneinfo import ZoneInfo
    db = client.core.db
    tz = ZoneInfo("Europe/Paris")
    start = dt.datetime(2026, 12, 21, 15, 30, tzinfo=tz).timestamp()
    db.x("INSERT INTO stations(id,name,url) VALUES('rtl','RTL','http://x')")
    db.x("INSERT INTO recordings(station_id,title,start,end,status) VALUES('rtl','Les Grosses Têtes',?,?,'done')", (start, start + 9000))
    r = db.one("SELECT * FROM recordings ORDER BY id DESC LIMIT 1")
    db.x("INSERT INTO podcasts(feed_url,title) VALUES('http://f','Les Grosses Têtes')")
    pid = db.one("SELECT id FROM podcasts")["id"]
    for g, t, pub, d in [("a", "LIVRE DU JOUR - un auteur", start + 9500, 1200), ("b", "L'INTÉGRALE - Émission du lundi 21 décembre", start + 10000, 7800),
                         ("c", "L'INTÉGRALE - Le Best of du dimanche 27 décembre", start + 20000, 6000), ("d", "Les immanquables", start + 9800, 3000)]:
        db.x("INSERT INTO episodes(podcast_id,guid,title,published,duration) VALUES(?,?,?,?,?)", (pid, g, t, pub, d))
    groups = client.core.podcast_episodes(r)
    assert [e["title"] for e in groups[0]] == ["L'INTÉGRALE - Émission du lundi 21 décembre"]
    assert all("27 décembre" not in e["title"] for g in groups for e in g)


def test_recurring_recording_follows_grid(client):
    import datetime as dt
    from zoneinfo import ZoneInfo
    db, rec = client.core.db, client.core.recorder
    tz = ZoneInfo("Europe/Paris")
    db.x("INSERT INTO stations(id,name,url) VALUES('rtl2x','RTL','http://x')")
    sid = db.x("INSERT INTO shows(station_id,title,days,start,duration,record,created) VALUES('rtl2x','Les Grosses Têtes','0123456','15:30',150,1,0)")
    base = dt.datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=1)
    at = lambda h, m: (base + dt.timedelta(hours=h, minutes=m)).timestamp()  # noqa: E731
    now = at(8, 0)
    # demain, la grille dit 16h-18h
    for s, e, t in [(at(14, 0), at(16, 0), "Laissez-vous tenter"), (at(16, 0), at(18, 0), "Les Grosses Têtes"), (at(18, 0), at(20, 0), "On refait le match")]:
        db.x("INSERT INTO guide(station_id,start,end,title) VALUES('rtl2x',?,?,?)", (s, e, t))
    rec.tick(now)
    r = db.one("SELECT * FROM recordings WHERE show_id=? AND start>?", (sid, at(0, 0)))
    assert r["start"] == at(16, 0) and r["end"] == at(18, 0)
    # la grille change : 17h-19h → l'enregistrement suit
    db.x("UPDATE guide SET start=?, end=? WHERE station_id='rtl2x' AND title='Les Grosses Têtes'", (at(17, 0), at(19, 0)))
    rec.tick(now)
    r = db.one("SELECT * FROM recordings WHERE id=?", (r["id"],))
    assert r["start"] == at(17, 0) and r["end"] == at(19, 0)
    # l'émission disparaît de la grille de ce jour : plus d'enregistrement
    db.x("UPDATE guide SET title='Spéciale fêtes' WHERE station_id='rtl2x' AND title='Les Grosses Têtes'")
    rec.tick(now)
    assert not db.one("SELECT 1 FROM recordings WHERE id=?", (r["id"],))


def test_together_group(client):
    it = {"kind": "live", "station_id": "x", "title": "X"}
    g = client.post("/api/together", json={"client": "a", "name": "iPhone", "item": it, "pos": 1000, "playing": True, "new": True}).json()["group"]
    assert [m["name"] for m in g["members"]] == ["iPhone"]
    g = client.post("/api/together/join", json={"client": "b", "name": "PC"}).json()["group"]
    assert {m["client"] for m in g["members"]} == {"a", "b"}
    r = client.get("/api/together?client=b").json()
    assert r["group"]["item"]["station_id"] == "x" and r["group"]["playing"] and r["now"] >= r["group"]["t"]
    client.post("/api/together/join", json={"client": "b", "leave": True})
    client.post("/api/together/join", json={"client": "a", "leave": True})
    assert client.get("/api/together").json()["group"] is None
