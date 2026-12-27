"""Thèmes simples des émissions et des radios (mots-clés, sans service externe)."""
import re

THEMES = ["Info", "Sport", "Magazine", "Humour", "Musique", "Culture", "Société", "Sciences", "Jeunesse"]

# radios : étiquettes radio-browser et noms connus
_STATION = {
    "Info": r"\b(news|info|information|talk|actualit|franceinfo|rfi|bfm|rtl|europe ?1|sud radio)\b",
    "Musique": r"\b(music|musique|pop|rock|jazz|classi|electro|dance|hits?|fip|nova|nrj|fun|nostalgie|chérie|cherie|skyrock|mouv|tsf|oui fm|rfm|virgin|top|chill|lounge|soul|funk|reggae|metal|blues)\b",
    "Culture": r"\b(culture|literature|littérature|arts?|france culture)\b",
    "Sport": r"\b(sports?|football|rmc)\b",
    "Humour": r"\b(comedy|humou?r|rire)\b",
    "Jeunesse": r"\b(kids?|enfants?|jeunesse|children)\b",
    "Société": r"\b(france inter|public|community|associati)\b",
}
# émissions : titres et descriptions
_SHOW = {
    "Info": r"\b(journal|infos?|matinale|flash|édition|edition|actualit|rédaction|redaction|politique|interview|invité|invite|débat|debat|décryptage|revue de presse|7/9|6/9|18/20|13h|19h)\b",
    "Musique": r"\b(musique|music|concert|live|playlist|mix|jazz|classique|chanson|album|hits?|dj|tube|session|songs?|rock|pop|électro|electro)\b",
    "Magazine": r"\b(magazines?|mag|reportages?|enquêtes?|enquetes?|documentaires?|grand format|le club|émission spéciale|emission speciale|week-end|weekend|dossier)\b",
    "Culture": r"\b(livres?|littérature|cinéma|cinema|théâtre|theatre|arts?|musée|histoire|philosophie|philo|masque|plume|lecture|fiction|feuilleton|patrimoine)\b",
    "Sport": r"\b(sports?|foot|football|rugby|tennis|ligue|match|multiplex|cyclisme|tour de france|jo |olympi)\b",
    "Humour": r"\b(humou?r|rire|blagues?|chronique drôle|grosses têtes|grosses tetes|billet|sketch)\b",
    "Sciences": r"\b(sciences?|santé|sante|médecine|medecine|nature|planète|planete|climat|écologie|ecologie|tech|numérique|numerique|espace)\b",
    "Jeunesse": r"\b(enfants?|jeunesse|kids?|contes?|ados?)\b",
    "Société": r"\b(société|societe|témoignages?|temoignages?|consommation|vie quotidienne|famille|psycho|libre antenne|religion|spiritualité|travail|emploi|économie|economie|argent)\b",
}
_ST = {k: re.compile(v, re.I) for k, v in _STATION.items()}
_SH = {k: re.compile(v, re.I) for k, v in _SHOW.items()}


def station_themes(tags: str | None, name: str | None) -> list[str]:
    text = f"{tags or ''} {name or ''}"
    return [k for k in THEMES if k in _ST and _ST[k].search(text)]


def theme_of(title: str | None, subtitle: str | None, station: list[str] | None = None) -> str | None:
    text = f"{title or ''} {subtitle or ''}"
    for k in THEMES:
        if _SH[k].search(title or ""):
            return k
    for k in THEMES:
        if _SH[k].search(text):
            return k
    if station:
        return station[0]
    return None
