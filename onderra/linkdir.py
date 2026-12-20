"""Relier une radio de la clé (FM/DAB+) à l'annuaire internet : logo, site, genre, grille, flux de secours.

Le nom diffusé par la clé est souvent court (8 caractères RDS : « NOSTALGI », « CLASSIQ ») :
on le développe avec une petite table, puis on cherche dans l'annuaire (radio-browser).
Rattachement automatique seulement quand il est sûr (une seule radio de ce nom) ; sinon la fiche
propose « Associer à… » et c'est l'utilisateur qui choisit.
"""
from __future__ import annotations

import threading
import time

from . import multisource, mytuner, sdr, sources, webgrids

# noms RDS/DAB raccourcis → nom complet (compact() du nom court → nom à chercher)
ALIASES = {
    "nostalgi": "Nostalgie", "classiq": "Radio Classique", "rclassiq": "Radio Classique", "gene": "Generations",
    "info": "France Info", "finfo": "France Info", "franceinf": "France Info", "finter": "France Inter",
    "fculture": "France Culture", "fmusique": "France Musique", "fbleu": "France Bleu",
    "lyon1ere": "Lyon 1ere", "scoop": "Radio Scoop", "tonic": "Tonic Radio", "europe2": "Europe 2",
    "virgin": "Europe 2", "cherie": "Cherie FM", "cheriefm": "Cherie FM", "skyrock": "Skyrock", "bfm": "BFM Business",
    "bfmbusin": "BFM Business", "rmcinfo": "RMC", "rtl2": "RTL2", "funradio": "Fun Radio", "fun": "Fun Radio",
    "mouv": "Mouv", "fip": "FIP", "rire": "Rire et Chansons", "rirechan": "Rire et Chansons", "rires": "Rire et Chansons",
    "jazzrad": "Jazz Radio", "jazz": "Jazz Radio", "rcf": "RCF", "radionov": "Radio Nova", "nova": "Radio Nova",
    "melody": "Melody", "sudradio": "Sud Radio", "courtois": "Radio Courtoisie", "mfm": "M Radio", "mradio": "M Radio",
    "ouifm": "OUI FM", "latina": "Latina", "voltage": "Voltage", "swigg": "Swigg", "kiss": "Kiss FM",
    "radiofg": "Radio FG", "fg": "Radio FG", "rfi": "RFI", "rfm": "RFM", "nrj": "NRJ", "rtl": "RTL", "rmc": "RMC",
    "europe1": "Europe 1", "e1": "Europe 1", "chante": "Chante France", "chantefr": "Chante France",
    "fuego": "Fuego", "rcfisere": "RCF",
}


def search_name(name: str) -> str:
    """Nom à chercher dans l'annuaire (développe les noms courts de la clé)."""
    return ALIASES.get(multisource.compact(name), name)


def candidates(name: str, limit: int = 40) -> list[dict]:
    """Radios de l'annuaire qui portent ce nom (les plus écoutées d'abord), un flux par radio."""
    q = search_name(name)
    rows = sources.directory_search(q, limit=limit)
    fr = [r for r in rows if (r.get("country") or "FR").upper() == "FR"] or rows
    return [r for r in fr if multisource.same_radio(r["name"], q)]


def sure(cands: list[dict]) -> dict | None:
    """Le rattachement est sûr si toutes les réponses désignent la même radio (même nom compact)."""
    if not cands:
        return None
    names = {multisource.compact(c["name"]) for c in cands}
    return cands[0] if len(names) == 1 else None


def apply(db, st: dict, r: dict, rename: bool = True) -> dict:
    """Recopie les infos de l'annuaire sur la fiche ; ajoute le flux internet (secours) s'il n'est à personne."""
    out = {"source": False, "twin": None, "renamed": None}
    owner = multisource.all_urls(db).get(r["url"])
    if owner and owner != st["id"]:
        o = db.one("SELECT id,name FROM stations WHERE id=?", (owner,))
        out["twin"] = o  # ce flux est déjà une autre fiche : à rassembler (Admin › Doublons)
    elif not owner:
        out["source"] = multisource.add_source(db, st["id"], {"url": r["url"], "codec": r.get("codec"),
                                                              "bitrate": r.get("bitrate"), "origin": "annuaire"})
    fields = {}
    for k in ("homepage", "favicon"):
        if r.get(k) and not st.get(k):
            fields[k] = r[k]
    tags = ",".join(t for t in [st.get("tags") or ""] + [r.get("tags") or ""] if t).strip(",")
    if tags and tags != (st.get("tags") or ""):
        fields["tags"] = tags[:200]
    name = st["name"]
    if rename and (sdr.unnamed(name) or multisource.compact(name) in ALIASES) and r["name"] and \
            multisource.compact(r["name"]) != multisource.compact(name):
        fields["name"] = r["name"]
        out["renamed"] = r["name"]
        name = r["name"]
    if not st.get("guide_provider"):
        rf = sources.guess_radiofrance(name)
        web = None if rf else webgrids.guess(name)
        myt = None if rf or web else mytuner.guess(name)
        if rf or web or myt:
            fields["guide_provider"] = "radiofrance" if rf else "web" if web else "mytuner"
            fields["guide_ref"] = rf or web or myt
    if fields:
        db.x(f"UPDATE stations SET {', '.join(k + '=?' for k in fields)} WHERE id=?", (*fields.values(), st["id"]))
    links = db.get("directory_links", {}) or {}
    links[st["id"]] = {"name": r["name"], "url": r["url"], "at": time.time()}
    db.set("directory_links", links)
    return out


def key_stations(db) -> list[dict]:
    """Fiches de la clé sans flux internet (à relier)."""
    out = []
    for st in db.q("SELECT * FROM stations ORDER BY name"):
        srcs = multisource.sources_of(st)
        if srcs and all(s["kind"] in ("fm", "dab") for s in srcs):
            out.append(st)
    return out


state: dict = {"running": False, "done": 0, "total": 0, "report": None}


def link_all(db, after=None) -> dict:
    """Relie toutes les radios de la clé dont le rattachement est sûr ; liste les autres (choix manuel)."""
    todo = [st for st in key_stations(db) if not sdr.unnamed(st["name"])]
    state.update(running=True, done=0, total=len(todo))
    rep = {"linked": [], "doubt": [], "none": [], "twins": [], "at": time.time()}
    try:
        for st in todo:
            try:
                c = candidates(st["name"])
            except Exception:
                c = None
            state["done"] += 1
            if c is None:
                rep["none"].append(st["name"])
                continue
            best = sure(c)
            if best:
                res = apply(db, st, best)
                rep["linked"].append(f"{st['name']} → {best['name']}")
                if res["twin"]:
                    rep["twins"].append(f"{st['name']} / {res['twin']['name']}")
                if after:
                    after(st["id"])
            elif c:
                rep["doubt"].append(st["name"])
            else:
                rep["none"].append(st["name"])
            time.sleep(0.3)  # politesse envers l'annuaire
    finally:
        state.update(running=False, report=rep)
        db.set("directory_link_report", rep)
    return rep


def link_all_bg(db, after=None) -> bool:
    if state["running"]:
        return False
    threading.Thread(target=link_all, args=(db, after), daemon=True).start()
    return True
