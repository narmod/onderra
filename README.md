# Onderra

La radio sans pub, avec retour en arrière, enregistrements et podcasts. Onderra est une web app installable (iPhone, Android, ordinateur) servie par un petit serveur à la maison (NAS, mini-PC, Raspberry Pi).

## Ce que fait Onderra

- **Toutes les radios** : annuaire libre [radio-browser](https://www.radio-browser.info) (plus de 50 000 stations) et flux ajoutés à la main. **Explorer** filtre par réception (Toutes, Internet, DAB+, FM : radios captées par la clé et sources antenne de vos radios) et, en Internet, par fournisseur du flux (Radio France, Infomaniak, StreamTheWorld…) ; en « Toutes », une ligne par radio avec un badge par mode de réception.
- **Retour en arrière dans le direct** : le serveur reçoit la station et la découpe en segments AAC de 6 s (HLS). On peut revenir en arrière, reprendre une émission depuis son début et revenir au direct. Les favoris peuvent avoir un tampon permanent (3 h par défaut).
- **Préchargement** : pour vos émissions préférées, le tampon démarre quelques minutes avant. L'émission est donc prête quand vous ouvrez l'app.
- **Enregistrements** : programmés, chaque semaine, ou extraits du tampon (« garder les 30 dernières minutes »). Ils sont exportés en AAC .m4a, environ 29 Mo par heure à 64 kbit/s.
- **Podcast privé** : vos enregistrements forment un flux RSS à ajouter dans Apple Podcasts ou dans toute autre app de podcasts.
- **Podcasts** : recherche fusionnée dans Apple Podcasts, l'annuaire libre fyyd et Podcast Index (clé gratuite facultative, Réglages) ; le flux des podcasts qu'Apple liste sans adresse (Radio France…) est retrouvé automatiquement. **Découvrir** : classements Apple Podcasts France par catégorie. Abonnements, reprise de lecture, **téléchargement des épisodes sur le serveur** (un par un, ou « garder les N derniers » par podcast), bouton 📻 pour ajouter un podcast à Ma radio (les épisodes téléchargés y sont joués depuis le serveur).
- **Grilles des programmes** : Radio France lue sur sa page « grille des programmes » (sans clé ; l'API officielle reste possible avec une clé gratuite), sites de Sud Radio et Europe 1, grille de la semaine myTuner (RTL automatiquement, toute autre radio en collant l'adresse de sa page dans Admin), annuaire TuneIn, fichiers RadioDNS SPI, et votre grille perso.
- **Maintenant** : frise horaire de toutes vos radios favorites autour de l'heure actuelle (une ligne par radio, trait rouge = maintenant, flèches ±3 h) ; on touche une émission pour l'écouter, la reprendre au début ou l'enregistrer (une fois ou à chaque diffusion).
- **Au programme** : émission précédente, en cours et suivante, avec présentateurs, résumé et visuel. Pour Radio France (Inter, Info, Culture, Musique, FIP, Mouv), lues sans clé sur radiofrance.fr chaque minute (`/api/stations/<id>/live-raw` montre la réponse brute) ; pour les autres, grille RadioDNS ou grille perso. Titre diffusé : FIP via radiofrance.fr, sinon métadonnées ICY.
- **6 skins du lecteur** : Studio, Bakélite, Cassette, Vinyle, Néon et Papier.
- **Logos et visuels** : logos officiels des radios (Wikidata/Wikimedia Commons, sinon icône du site), image de l'émission quand la grille en fournit une, pochette ou photo de l'artiste pour la musique (recherche Deezer).
- **Page de chaque radio** : toute sa grille jour par jour ; on touche une émission pour l'écouter depuis le début, l'enregistrer une fois, ou l'enregistrer à chaque diffusion (chaque semaine, du lundi au vendredi, le week-end, tous les jours, ou rythme sur mesure). Grilles : Radio France (site, sans clé), RadioDNS, sites de Sud Radio et Europe 1, sinon TuneIn (automatique, toutes radios) et grille perso.
- **Administration** (#/admin, lien dans les réglages) : pour chaque radio, la source de sa grille, le nombre d'émissions trouvées et la dernière erreur ; boutons Relire et Régler. **Lecteur sur mesure** pour le site de n'importe quelle radio : adresse de la page (avec {date:%d-%m-%Y}, {week} ou {ts}), méthode automatique (JSON-LD puis texte), texte (heures puis titres), sélecteurs CSS (bloc, début, fin, titre, animateurs, image… avec @attribut) ou JSON (chemin de la liste et des champs), bouton « Tester sans enregistrer ». Le test ne renvoie que les créneaux trouvés.
- **Grille chargée dès l'ajout d'une radio**, avec repli automatique : si TuneIn n'a rien, Onderra cherche la radio sur myTuner (recherche du site et « stations connexes »), garde la source qui marche et relit toutes les 30 min les radios encore sans grille. **Journal des grilles** (Admin) : chaque lecture (source, nombre d'émissions, erreur), liste des radios encore sans grille ; `GET /api/admin/guide-log`.
- **Mot de passe administrateur facultatif** : protège l'administration et les réglages (haché PBKDF2, sessions de 30 jours) ; l'écoute et les enregistrements restent libres.
- **Clé radio DAB+ et FM** (facultative) : une clé RTL-SDR (V4 comprise) branchée sur la machine et passée au conteneur (`devices: /dev/bus/usb`, pilote TV `dvb_usb_rtl28xxu` désactivé). Onderra lance lui-même welle-cli (DAB+) ou rtl_fm + redsea (FM avec nom et RadioText RDS). Administration › Clé radio : « Chercher en DAB+ » (canaux 5A à 13F), « Chercher en FM » (87,5 à 108 MHz), puis Ajouter ou « Tout ajouter ». Adresses `dab://<canal>/<id>` et `fm://<MHz>`. La clé ne fait qu'une chose à la fois (un bouquet DAB+ ou une station FM) : un enregistrement passe avant l'écoute. Un welle-cli externe reste possible (réglage `dab_url`, voir `deploy/dab-tuner.yml`).
- **Une seule fiche par radio, plusieurs sources** : une radio peut avoir plusieurs flux internet, du DAB+ et de la FM. Ajouter un flux ou une radio de la clé dont le nom correspond à une radio déjà présente (sans tenir compte de « radio », de la ville du bouquet ni de la qualité) l'ajoute comme **source** de la fiche existante, sans créer de doublon. Fiche de la radio (⋯) : choisir la source écoutée, « Chercher d'autres sources » (annuaire et clé radio), ajouter une adresse, retirer une source, rassembler un doublon. Administration › **Doublons à rassembler** : sources, émissions, enregistrements et grille réunis dans une seule fiche.
- **Choix automatique de la source** : les **enregistrements** passent par internet quand la radio en a un (la clé reste libre et la réception ne compte pas) ; si un flux tombe (3 échecs de suite), bascule de 10 min sur l'autre type de source (internet ↔ antenne), seulement si la clé est libre ou déjà sur le bon bouquet. Une radio qui perd la clé au profit d'une autre passe sur son flux internet au lieu de s'arrêter. **Sport en direct** (match, multiplex, Ligue 1, rugby, F1… repérés dans la grille) : l'écoute passe par l'antenne, avec moins de retard qu'internet (réglage « Sport en direct par l'antenne »). Badges **⚽ DIRECT · DAB+/FM** (ou « internet (secours) »), **📡 DAB+/FM** et « secours » sur le lecteur, les cartes des radios et les enregistrements.
- **Enregistrements robustes** : chaque segment reçu est copié au fil de l'eau dans /data/recordings/parts (le tampon en mémoire peut disparaître à un redémarrage sans rien perdre de ce qui était déjà reçu) ; après un redémarrage l'enregistrement reprend tout seul ; un flux en panne est mis de côté 10 min et la source suivante prend le relais (autre flux internet, puis DAB+/FM) ; fichier fait avec les morceaux gardés (minutes manquantes indiquées) ; bouton « Réessayer » sur un enregistrement en échec.
- **Images fiables** : pochettes Deezer seulement si la réponse est bien le morceau (jamais pour le nom de la radio ou de l'émission), photo d'animateur seulement si Wikidata lui donne un métier des médias, image commune à plusieurs émissions retirée (logo à la place) ; logos copiés sur le serveur (data/images), logo choisi à la main dans la fiche ⋯ ; images du diaporama DAB+ gardées sur disque ; même image partout (listes, Explorer, enregistrements, M3U).
- **En savoir plus** (lecteur, en direct) : résumé et page de l'émission, présentateurs, invités (repérés dans le résumé), artiste du morceau, depuis la grille, la page de l'émission et Wikipédia (fiches vérifiées, cache 7 jours).
- **Annuaire ↔ clé** : les radios FM/DAB+ sans flux internet sont reliées à l'annuaire (radio-browser) après « Tout scanner » / « Tout ajouter », ou par Admin › Relier à l'annuaire : logo, site, genre, grille et flux internet de secours ; noms courts développés (NOSTALGI → Nostalgie, CLASSIQ → Radio Classique…) ; rattachement automatique seulement s'il est sûr, sinon fiche ⋯ › « Associer à l'annuaire… ». « Arrêter la recherche » coupe tout de suite rtl_fm/redsea.
- **Réinitialiser** (Administration) : paramètres par défaut (jetons, adresses HA, habillage et mot de passe gardés), favoris par défaut (au départ : les favoris qui ont un flux internet ; bouton pour garder les favoris actuels comme défaut), remettre la FM ou le DAB+ à zéro (radios de la bande retirées, source retirée des fiches mixtes, résultats de recherche effacés ; fiches avec enregistrements gardées). Copie de la base dans /data/sauvegardes avant chaque remise à zéro (10 dernières), « Annuler la dernière », journal ; refusé pendant un enregistrement ou une recherche.
- **Priorité des flux** (Administration) : ordre internet / DAB+ / FM pour l'écoute, l'enregistrement et le sport en direct ; s'applique aux radios en source « Automatique » (fiche ⋯ › Sources) ; une source choisie à la main reste fixe. Bouton pour retirer des favoris les radios FM/DAB+ venues de la clé sans flux internet, émission suivie ni enregistrement.
- **Tout scanner** (Administration › Clé radio) : recherche DAB+ puis FM (10 à 15 min), puis ajout des radios trouvées ; une radio déjà connue (même nom, sans « radio », ville du bouquet ni qualité) reçoit seulement la nouvelle source DAB+/FM ; les FM sans nom RDS sont laissées de côté ; les nouvelles radios vont dans la liste générale (Explorer › DAB+ / FM), jamais dans les favoris ; une radio déjà favorite reçoit seulement la nouvelle source ; bilan affiché et gardé (ajoutées, rattachées, doublons à vérifier dans Admin › Doublons). Refusé pendant un enregistrement sur la clé.
- **Garde-fous de la clé radio** : un seul programme à la fois sur la clé, arrêté proprement (SIGTERM, attente) puis 1,5 s de repos avant tout autre usage (FM ↔ DAB+, changement de fréquence) ; changer de canal DAB+ ne relance pas welle-cli. Un enregistrement n'est jamais coupé pour écouter une autre fréquence : la radio passe sur son flux internet si elle en a un, sinon Onderra explique ce qui occupe la clé (émission, radio, fréquence, heure de fin) et propose « Arrêter l'enregistrement et écouter » (ce qui est déjà enregistré est gardé, `POST /api/recordings/<id>/stop`). Les recherches DAB+/FM sont refusées pendant un enregistrement sur la clé. Une station FM ajoutée sans nom (« FM 97.3 ») prend automatiquement le nom RDS dès qu'il est reçu au moins 3 fois (écoute ou nouvelle recherche) ; un nom saisi à la main n'est jamais remplacé. Recherche FM : balayage de 10 s, seuil abaissé, les 60 stations les plus fortes, nom RDS lu 8 s puis 15 s pour celles restées sans nom, doublons (même code PI sur deux fréquences voisines) retirés.
- **Ma radio** (Mes émissions › Ma radio) : des radios à vous qui enchaînent, dans l'ordre choisi et sans tenir compte de l'heure d'origine, la dernière émission enregistrée d'une émission préférée, le dernier épisode d'un podcast, un enregistrement précis ou le direct d'une radio pendant N minutes. Ce qui est déjà écouté est sauté (réglable), la lecture reprend où elle s'était arrêtée, court fondu à chaque enchaînement. « Remplir automatiquement » ajoute toutes vos émissions enregistrées et vos podcasts. Chaque radio est aussi un flux MP3 continu (`/api/myradio/<id>/stream.mp3`, listé dans `/stations.m3u`) pour Music Assistant, VLC ou les enceintes.
- **Semaine** : vrai calendrier d'une radio à la fois (onglets), heures à gauche, émissions à leur taille, trait de l'heure actuelle, vos émissions repérées ; défilement horizontal sur téléphone. **Mois** : vos émissions de chaque jour et les logos des radios dont la grille est connue ; un jour touché ouvre sa grille.
- **Grilles filtrables** : vues Maintenant, Jour, Semaine et Mois ; choix d'une ou plusieurs radios favorites ; thèmes (Info, Musique, Culture, Société, Sport, Humour, Sciences, Jeunesse, devinés par mots-clés) ; En ce moment, À venir, Mes émissions, Réécoutables ; recherche ; tri par radio ou par heure.
- **Zapping** : quand vous changez de radio, la précédente reste en tampon (10 min par défaut, réglable). En y revenant, la lecture reprend là où vous l'aviez quittée, pour sauter la pub de l'autre côté. Bouton ⇄ dans le mini-lecteur pour revenir à la radio précédente.
- **Écouter sur… (Music Assistant)** : envoie la radio, à l'instant choisi dans le tampon, un enregistrement ou un épisode vers une enceinte de Home Assistant / Music Assistant. Réglages : adresse de HA, jeton d'accès longue durée, et « adresse de l'app vue des enceintes » (ex. `http://192.168.3.91:8790`).
- **Flux continu et liste M3U** : `/api/stations/<id>/stream.ts?at=<heure unix>` lit le tampon comme une radio classique ; `/stations.m3u` liste vos favoris pour n'importe quel lecteur (VLC, Music Assistant…).

## Installation (Docker)

```yaml
services:
  onderra:
    image: ghcr.io/narmod/onderra:latest
    restart: unless-stopped
    ports: ["8790:8790"]
    environment: [TZ=Europe/Paris, BUFFER_DIR=/buffer]
    tmpfs: ["/buffer:size=1024m"]   # tampon en mémoire vive
    volumes: ["./data:/data"]
```

Le tampon peut vivre en mémoire vive (`BUFFER_DIR` + `tmpfs`) : il occupe environ 45 Mo par heure et par station à 96 kbit/s, et les disques ne reçoivent que les enregistrements terminés. Au redémarrage du conteneur, le tampon repart de zéro.

Ensuite, ouvrez `http://<serveur>:8790`. Sur iPhone, dans Safari : Partager, puis « Sur l'écran d'accueil ».

## Développement

```bash
pip install -r requirements.txt pytest
python tools/fake_station.py 8901 &      # fausse radio locale
DATA_DIR=./data uvicorn onderra.main:create_app --factory --port 8790
pytest -q
```

## Feuille de route

- Coupure automatique des publicités, en s'appuyant sur le tampon : métadonnées, silences et jingles.
- Découverte automatique des grilles RadioDNS.
- Profils multi-utilisateurs.

Licence : AGPL-3.0. hls.js est sous licence Apache-2.0 (`onderra/static/vendor`).
