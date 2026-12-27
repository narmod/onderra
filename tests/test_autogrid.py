"""Module autogrid : grilles lues sur des pages aux structures variées, sans réglage."""
import datetime as dt
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from onderra import autogrid  # noqa: E402

TZ = ZoneInfo("Europe/Paris")
TODAY = dt.date(2026, 12, 27)  # dimanche


def hours(items):
    return [dt.datetime.fromtimestamp(i["start"], TZ).strftime("%a %H:%M") for i in items]


def test_nrj_time_datetime():
    blocks = []
    for d, day in (("Lundi", "2026-12-28"), ("Mardi", "2026-12-29")):
        cards = "".join(f"""<section class="c-timeline-emission"><header><time datetime="{day}T{h:02d}:00:00">{h}h</time>
          <time datetime="{day}T{h + 3:02d}:00:00">{h + 3}h</time></header><img src="/img/{h}.jpg" alt="">
          <h3 class="c-timeline-emission__heading">Émission {h} {d}</h3><p class="c-timeline-emission__description">Sur Rire &amp; Chansons</p></section>"""
                        for h in (6, 9, 12, 15, 18))
        blocks.append(f'<div id="{d}" class="tab-content">{cards}</div>')
    page = "<html><body><main>" + "".join(blocks) + "</main></body></html>"
    items, info = autogrid.analyse(page, "https://www.rireetchansons.fr/grille-emissions", TZ, TODAY)
    assert len(items) == 10
    assert items[0]["title"] == "Émission 6 Lundi"
    assert dt.datetime.fromtimestamp(items[0]["start"], TZ) == dt.datetime(2026, 12, 28, 6, 0, tzinfo=TZ)
    assert items[0]["end"] - items[0]["start"] == 3 * 3600
    assert items[0]["image"] == "https://www.rireetchansons.fr/img/6.jpg"


def test_nova_data_attributes():
    arts = "".join(f"""<article class="wg-program" data-wg-day="{d}" data-start="{a}" data-end="{b}">
      <span class="wg-time">{a} - {b}</span><img class="wg-cover" src="https://n.fr/{t}.jpg" alt="{t}"><div class="wg-copy"><h3>{t}</h3><p>Avec Jean Test</p></div></article>"""
                   for d in (1, 2) for a, b, t in (("00:00", "04:00", "Nuit"), ("04:00", "07:00", "Réveil"), ("07:00", "10:00", "Matin"), ("10:00", "00:00", "Journée")))
    items, _ = autogrid.analyse(f"<html><body>{arts}</body></html>", "https://www.nova.fr/la-grille-nova", TZ, TODAY)
    assert len(items) == 8
    assert hours(items)[:3] == ["Mon 00:00", "Mon 04:00", "Mon 07:00"]
    assert items[3]["end"] - items[3]["start"] == 14 * 3600 or items[3]["end"] == items[4]["start"]


def test_rtl_cards_with_nested_chroniques_and_date_url():
    def card(h, t, chron=""):
        return f"""<div class="programme-card"><span class="programme-card__time">{h}</span><h2 class="programme-card__title">{t}</h2>
          <p class="programme-card__hosts">avec Marie Dupont</p><p class="programme-card__description">Résumé de {t}.</p>
          <a href="/programmes/{t.lower().replace(' ', '-')}">Voir</a>{chron}</div>"""
    chron = "".join(f'<div class="programme-card__chronique"><span class="programme-card__chronique-time">{h}</span><b class="programme-card__chronique-title">Chronique {h}</b></div>'
                    for h in ("06h15", "06h45", "07h20", "07h50", "08h10"))
    page = "<body>" + card("04h00", "Les Matins de nuit") + card("06h00", "RTL Matin", chron) + card("09h30", "Ça peut vous arriver") \
        + card("11h00", "Les Auditeurs ont la parole") + card("16h00", "Les Grosses Têtes") + card("18h00", "RTL Soir") + "</body>"
    url = "https://www.rtl.fr/grille/27-12-2026"
    items, info = autogrid.analyse(page, url, TZ, TODAY)
    titles = [i["title"] for i in items]
    assert titles == ["Les Matins de nuit", "RTL Matin", "Ça peut vous arriver", "Les Auditeurs ont la parole", "Les Grosses Têtes", "RTL Soir"]
    assert items[1]["hosts"] == "Marie Dupont"
    assert items[1]["description"] == "Résumé de RTL Matin."
    assert items[1]["url"] == "https://www.rtl.fr/programmes/rtl-matin"
    assert hours(items)[0] == "Sun 04:00"
    assert autogrid.date_template(url, TODAY) == "https://www.rtl.fr/grille/{%d-%m-%Y}"


def test_europe1_week_panels_and_ranges():
    panels = ""
    for d in ("lundi", "mardi", "mercredi"):
        items = "".join(f"""<div class="item-programme"><div class="horaires-item-programme">{a} - {b}</div>
          <div class="cover-item-programme"><img src="/i/{t}.jpg"></div><a href="/emissions/{t}"><div class="title-item-programme">{t} {d}</div></a>
          <div class="author-item-programme">Jacques Test</div></div>""" for a, b, t in (("06h00", "09h00", "matin"), ("09h00", "11h00", "debat"), ("11h00", "13h00", "midi"), ("13h00", "16h00", "aprem")))
        panels += f'<section id="panel-{d}" class="week-programme">{items}</section>'
    items, _ = autogrid.analyse(f"<body>{panels}</body>", "https://www.europe1.fr/grille-des-programmes", TZ, TODAY)
    assert len(items) == 12
    assert items[0]["title"] == "matin lundi" and items[0]["hosts"] == "Jacques Test"
    assert hours(items)[4] == "Tue 06:00"
    assert items[0]["end"] - items[0]["start"] == 3 * 3600


def test_sudradio_start_end_spans_rollover():
    rows = "".join(f"""<div class="sud_planning_program"><div class="sud_planning_program_time"><span class="program-start">{a}</span><span class="program-end">{b}</span></div>
      <h3 class="sud_planning_program_name"><a href="/emission/{t}">{t}</a></h3></div>"""
                   for a, b, t in (("05H00", "07H00", "Aube"), ("07H00", "10H00", "Matin"), ("10H00", "12H00", "Midi"), ("20H00", "23H00", "Soir"), ("23H00", "01H00", "Nuit"), ("01H00", "05H00", "Fin")))
    items, _ = autogrid.analyse(f"<body>{rows}</body>", "https://www.sudradio.fr/programmes", TZ, TODAY)
    assert [i["title"] for i in items] == ["Aube", "Matin", "Midi", "Soir", "Nuit", "Fin"]
    assert hours(items)[-1] == "Mon 01:00"
    assert items[4]["end"] - items[4]["start"] == 2 * 3600


def test_columns_with_day_headings():
    cols = ""
    for i, d in enumerate(("Lundi 28", "Mardi 29")):
        arts = "".join(f'<article class="grille_hours_content"><div class="grille_date">{h}:00</div><div class="grille_picture"><img src="/p.jpg" alt="Show {h}"></div></article>'
                       for h in (0, 6, 9, 12, 15))
        cols += f'<section class="grille_column"><h2>{d}</h2>{arts}</section>'
    items, _ = autogrid.analyse(f"<body>{cols}</body>", "https://rmc.bfmtv.com/grille-radio/", TZ, TODAY)
    assert len(items) == 10
    assert items[0]["title"] == "Show 0"
    assert hours(items)[5] == "Tue 00:00"


def test_no_grid_on_ordinary_page():
    page = "<body><article><h1>Actu</h1><p>Publié à 10h30</p></article><footer>© 2026</footer></body>"
    items, _ = autogrid.analyse(page, "https://exemple.fr/", TZ, TODAY)
    assert items == []


def test_show_page_meta():
    page = """<head><meta property="og:title" content="On refait le sport avec Isabelle Langé">
      <meta property="og:description" content="Chaque dimanche, le service des sports revient sur l'actualité du week-end, avec ses invités.">
      <meta property="og:image" content="https://img/x.jpg"></head>"""
    got = autogrid.show_page(page)
    assert got["hosts"] == "Isabelle Langé"
    assert got["description"].startswith("Chaque dimanche")


def test_ad_streams_detected_and_cleaned():
    from onderra import multisource as m
    from onderra.tuner import TunerManager
    rmc = "https://audio.bfmtv.com/rmcradio_128.mp3?aw_0_1st.playerId=x&aggregator=tunein"
    assert m.ad_score(rmc) == 2
    assert m.clean_url(rmc) == "https://audio.bfmtv.com/rmcradio_128.mp3"
    assert m.clean_url("https://x.fr/s.mp3?origine=tuneinradio&bitrate=128") == "https://x.fr/s.mp3?bitrate=128"
    assert m.ad_score("https://icecast.radiofrance.fr/fip-hifi.aac") == 0
    srcs = [{"url": rmc, "kind": "web"}, {"url": "https://direct.example.fr/live.mp3", "kind": "web"}, {"url": "dab://6A/0x1", "kind": "dab"}]
    assert TunerManager.pick(srcs, ["web", "dab", "fm"], rmc, True) == "https://direct.example.fr/live.mp3"
    assert TunerManager.pick(srcs, ["web", "dab", "fm"], rmc, False) == rmc


def test_real_nrj_header_paragraph_not_title():
    secs = ""
    for d in ("2026-12-28", "2026-12-29"):
        for a, b, t in (("06", "10", "Le Best of de PHILIPPE ET SANDY"), ("10", "13", "Nostalgie Midi"), ("13", "16", "L'après-midi"), ("16", "20", "Le Retour")):
            secs += f"""<section class="c-timeline-emission"><header class="c-timeline-emission__header"><p class="a-heading-1"><time datetime="{d}T{a}:00:00">{int(a)}h00</time> / <time datetime="{d}T{b}:00:00">{int(b)}h00</time></p>
              <figure class="thumbnail c-timeline-emission__thumbnail"><picture></picture></figure></header><div class="c-timeline-emission__body"><h3 class="a-heading-3 c-timeline-emission__heading">{t}</h3>
              <p class="c-timeline-emission__description">Best of matinale<br>Infos toutes les 30 minutes</p><ul class="c-timeline-emission__nav"><li>x</li></ul></div></section>"""
    items, info = autogrid.analyse(f'<body><div id="Lundi" class="tab-content">{secs}</div></body>', "https://www.nostalgie.fr/grille-emissions", TZ, TODAY)
    assert [i["title"] for i in items[:2]] == ["Le Best of de PHILIPPE ET SANDY", "Nostalgie Midi"]
    assert len(items) == 8


def test_real_nova_hidden_buttons():
    arts = ""
    for day in (1, 2):
        for a, b, t in (("00:00", "04:00", "Nova la nuit"), ("04:00", "24:00", "Nova le jour")):
            arts += f"""<article class="wg-program" data-wg-day="{day}" data-start="{a}" data-end="{b}"><div class="wg-time"><span>{a}</span><span>{b}</span></div>
              <div class="wg-card"><img class="wg-cover" src="/x.webp"><div class="wg-copy"><div class="wg-card-heading"><span class="wg-live" hidden>En direct</span><h2><a class="wg-main-link" href="/emissions/x">{t}</a></h2></div>
              <p class="wg-presenter">Le mix de la nuit</p><p class="wg-desc">Un espace de liberté.</p><div class="wg-actions"><button class="wg-listen" hidden><span>Écouter le direct</span></button>
              <div class="wg-progress-wrap" hidden><div class="wg-progress-times"><span>0h00</span><span>4h00</span></div></div></div></div></div></article>"""
    items, _ = autogrid.analyse(f"<body>{arts}</body>", "https://www.nova.fr/la-grille-nova", TZ, TODAY)
    assert [i["title"] for i in items] == ["Nova la nuit", "Nova le jour"] * 2
    assert hours(items)[0] == "Mon 00:00" and items[1]["end"] - items[1]["start"] == 20 * 3600


def test_real_rmc_single_list_days_by_rollover():
    arts = ""
    for _ in range(2):
        for h, t in (("0:00", "L'Eglise d'aujourd'hui"), ("0:15", "Programmes de nuit"), ("7:00", "7/9 Anaïs Matin"), ("9:00", "Les Grandes Gueules du Sport"), ("12:00", "Super Moscato Show"), ("16:00", "Rothen s'enflamme")):
            arts += f"""<article class="grille_hours_content"><div class="grille_date">{h}</div><div class="grille_picture"><img alt="{t}"></div><div class="grille_content"><h3 class="grille_title">{t}</h3></div><div class="grille_tags_zone"><a href="https://rmc.bfmtv.com/x/">x</a></div></article>"""
    page = f'<body><section class="grille_column"><ul class="grille_days"><li>dimanche</li><li>lundi</li></ul><div class="grille_programmes">{arts}</div></section></body>'
    items, _ = autogrid.analyse(page, "https://rmc.bfmtv.com/grille-radio/", TZ, TODAY)
    assert len(items) == 12
    assert hours(items)[0] == "Sun 00:00" and hours(items)[6] == "Mon 00:00"
    assert items[2]["title"] == "7/9 Anaïs Matin"


def test_real_rtl_prefers_programmes_over_chroniques():
    def card(rng, t, n):
        ch = "".join(f'<div class="flex-grow-1 min-width-0 programme-card__chronique-body"><time class="programme-card__chronique-time">{h}</time><p class="programme-card__chronique-title">Chronique {k}</p><p class="programme-card__chronique-hosts">X</p></div>'
                     for k, h in enumerate(n))
        return f"""<div class="programme-card"><h2 class="programme-card__time">{rng}</h2><h3 class="programme-card__title">{t}</h3><p class="programme-card__hosts">avec Untel</p>
          <p class="programme-card__description">Résumé</p><details class="programme-card__chroniques"><summary>Chroniques</summary>{ch}</details></div>"""
    page = "<body>" + card("04h30 - 06h00", "RTL Petit Matin Week-end", ["04h45", "05h00", "05h15", "05h20", "05h30", "05h45"]) \
        + card("06h00 - 09h30", "RTL Matin Week-end", ["06h00", "06h09", "06h30", "07h00", "07h30", "08h00", "08h30", "09h00"]) \
        + card("09h30 - 12h00", "Stop ou encore", ["10h00", "11h00"]) + card("12h00 - 13h00", "Le journal", []) \
        + card("13h00 - 16h00", "On refait le sport", ["14h00"]) + card("16h00 - 18h00", "Les Grosses Têtes", []) + card("18h00 - 20h00", "RTL Soir Week-end", []) + "</body>"
    items, info = autogrid.analyse(page, "https://www.rtl.fr/grille/27-12-2026", TZ, TODAY)
    assert [i["title"] for i in items][:3] == ["RTL Petit Matin Week-end", "RTL Matin Week-end", "Stop ou encore"], info
    assert len(items) == 7


def test_durations_are_not_start_times():
    page = "<body>" + "".join(f'<div class="ep"><h3>Épisode {i}</h3><time class="duration" datetime="PT1H30M">1h30</time></div>' for i in range(6)) + "</body>"
    items, _ = autogrid.analyse(page, "https://www.rtl.fr/programmes/on-refait-le-sport", TZ, TODAY)
    assert items == []


def test_nrj_header_is_not_a_subblock_and_night_after_evening():
    secs = ""
    for a, b, t, d in (("2026-12-28T10:15", "2026-12-28T12:00", "Sébastien Boché", "10h30 L'Appel trop con avec Martin"),
                       ("2026-12-28T12:00", "2026-12-28T14:00", "100% Nouvelle Génération", "-"),
                       ("2026-12-28T14:00", "2026-12-28T20:00", "L'après-midi", "Best of de 6h à 10h"),
                       ("2026-12-28T20:00", "2026-12-28T00:00", "La soirée", "x"),
                       ("2026-12-28T00:00", "2026-12-28T02:00", "La nuit", "y")):
        secs += f"""<section class="c-timeline-emission"><header class="c-timeline-emission__header"><p class="a-heading-1"><time datetime="{a}:00">x</time> / <time datetime="{b}:00">y</time></p>
          <figure class="thumbnail"><picture><img alt="Julien Loeki - 2026 - Grille"></picture></figure></header><div class="c-timeline-emission__body"><h3 class="a-heading-3 c-timeline-emission__heading">{t}</h3>
          <p class="c-timeline-emission__description">{d}</p><ul class="c-timeline-emission__nav"><li><a href="/podcasts/x"> Écouter les Podcasts </a></li></ul></div></section>"""
    items, info = autogrid.analyse(f'<body><div id="Lundi">{secs}</div></body>', "https://www.rireetchansons.fr/grille-emissions", TZ, TODAY)
    titles = [i["title"] for i in items]
    assert "Sébastien Boché" in titles and "100% Nouvelle Génération" in titles and "La soirée" in titles, (titles, info)
    soir = next(i for i in items if i["title"] == "La soirée")
    assert soir["end"] - soir["start"] == 4 * 3600


def test_bem_modifiers_same_block():
    cards = "".join(f'<div class="programme-card programme-card--{st}"><h2 class="programme-card__time">{a} - {b}</h2><h3 class="programme-card__title">Show {a}</h3></div>'
                    for st, a, b in (("past", "04h30", "06h00"), ("past", "06h00", "09h30"), ("live", "09h30", "12h00"), ("next", "12h00", "13h00"), ("next", "13h00", "16h00")))
    items, _ = autogrid.analyse(f"<body>{cards}</body>", "https://www.rtl.fr/grille/27-12-2026", TZ, TODAY)
    assert len(items) == 5
