#!/usr/bin/env python3
"""Ce qui explique le trafic d'un jour : pluie, température, jours fériés, vacances scolaires (zone C) et travaux.
Écrit site/data/contexte.json. Sources gratuites et sans clé. Si une source ne répond pas, on garde ce qu'on avait."""
import datetime as dt
import json
import os
import re
import time
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "site", "data")
SORTIE = os.path.join(DATA, "contexte.json")
DEBUT = dt.date(2026, 12, 24)  # premier jour des relevés de bus
ODS = "/api/explore/v2.1/catalog/datasets/"
CD92 = "chantiers-du-cd92-t-a-l-etude-et-en-travaux-sur-la-voirie-vbb"
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
# Saisons : (premier mois, dernier mois). L'hiver est compté jusqu'à mars.
SAISONS = {"printemps": (3, 6), "été": (6, 9), "automne": (9, 12), "hiver": (1, 3)}
TRAVAUX = {"voirie": "Rénovation de la rue", "assainissement": "Travaux sur les égouts", "aménagements cyclables": "Création de pistes cyclables",
           "aménagement de voirie": "Réaménagement de la rue", "aménagement de voirie léger": "Nouveau revêtement de la chaussée",
           "eau potable": "Travaux sur les conduites d'eau", "ouvrage d'art": "Travaux sur un pont ou un mur", "berges": "Travaux sur les berges"}
EFFETS = {"route fermée à la circulation": "Rue fermée aux voitures", "difficultés de circulation": "Circulation difficile"}


def appeler(url, valide=bool, **params):
    """Lit du JSON. Quatre essais, car ces services rendent parfois une réponse vide ou coupée."""
    if params:
        url += "?" + urllib.parse.urlencode(params)
    for essai in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=90) as r:
                rep = json.load(r)
            if valide(rep):
                return rep
            erreur = "réponse vide"
        except (OSError, ValueError) as e:  # réseau, délai dépassé, JSON coupé
            erreur = e
        if essai < 3:
            time.sleep(3 * (essai + 1))
    raise OSError(f"pas de réponse de {urllib.parse.urlsplit(url).netloc} ({erreur})")


def lire(chemin):
    try:
        with open(chemin, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def ecrire(contenu, chemin):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin + ".tmp", "w", encoding="utf-8") as f:
        json.dump(contenu, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(chemin + ".tmp", chemin)


def feries(annee):
    """{date: nom} des onze jours fériés. Pâques vient du calcul de Meeus."""
    a, (b, c) = annee % 19, divmod(annee, 100)
    d, e = divmod(b, 4)
    h = (19 * a + b - d - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    mois, jour = divmod(h + m - 7 * ((a + 11 * h + 22 * m) // 451) + 114, 31)
    paques = dt.date(annee, mois, jour + 1)
    fixes = {(1, 1): "Jour de l'an", (5, 1): "Fête du Travail", (5, 8): "Victoire de 1945", (7, 14): "Fête nationale", (8, 15): "Assomption",
             (11, 1): "Toussaint", (11, 11): "Armistice de 1918", (12, 25): "Noël"}
    mobiles = {1: "Lundi de Pâques", 39: "Ascension", 50: "Lundi de Pentecôte"}
    return {**{paques + dt.timedelta(days=n): nom for n, nom in mobiles.items()}, **{dt.date(annee, *md): nom for md, nom in fixes.items()}}


def vacances():
    """Périodes de vacances de la zone C. « fin » est le jour de la reprise : ce jour-là, il y a école."""
    depuis = dt.date.today() - dt.timedelta(days=400)
    rep = appeler("https://data.education.gouv.fr" + ODS + "fr-en-calendrier-scolaire/records", lambda r: r.get("results"), limit=100, order_by="start_date",
                  where=f'location="Paris" and zones="Zone C" and end_date>="{depuis}" and (population="-" or population="Élèves")')
    periodes = []
    for r in rep["results"]:
        debut, fin = (dt.datetime.fromisoformat(r[c]).astimezone(PARIS).date() for c in ("start_date", "end_date"))
        fin = max(fin, debut + dt.timedelta(days=1))
        periodes.append({"nom": r["description"], "debut": debut.isoformat(), "fin": fin.isoformat()})
    return periodes


def en_vacances(jour, periodes):
    return next((p["nom"] for p in periodes if p["debut"] <= jour.isoformat() < p["fin"]), None)


def meteo():
    """{jour: pluie et températures}. Open-Meteo donne à 8h la pluie tombée de 7h à 8h : on la range donc à 7h.
    Pour aujourd'hui, les heures à venir sont une prévision, corrigée au passage suivant."""
    h = appeler("https://api.open-meteo.com/v1/forecast", lambda r: r.get("hourly", {}).get("time"), latitude=48.835, longitude=2.24,
                hourly="precipitation,temperature_2m", timezone="Europe/Paris", past_days=14, forecast_days=1)["hourly"]
    pluie, temp = dict(zip(h["time"], h["precipitation"])), dict(zip(h["time"], h["temperature_2m"]))
    jours = {}
    for j in sorted({t[:10] for t in temp}):
        p = {x: pluie.get(f"{j}T{x + 1:02d}:00") for x in range(7, 22)}
        t = [v for c, v in temp.items() if c[:10] == j and v is not None]
        if t and None not in p.values():
            jours[j] = {"pluie_mm": round(sum(p.values()), 1), "pluie_heures": [x for x, v in p.items() if v >= 0.2], "temp_min": min(t), "temp_max": max(t)}
    return jours


def nom_rue(txt):
    """RUE DE L'ANCIENNE MAIRIE → Rue de l'Ancienne Mairie"""
    txt = re.sub(r"[^\W\d_]+", lambda m: m[0].capitalize(), re.sub(r"^RD ?\d+\w* *- *", "", txt.strip()).lower())
    txt = re.sub(r"\b(De|Du|Des|La|Le|Les|Et|À|Au|Aux|Sur|Sous|En)\b", lambda m: m[0].lower(), txt)
    txt = re.sub(r"\b([DL])(?=['’])|(?<=\()\w", lambda m: m[0].lower(), txt)
    return txt[:1].upper() + txt[1:]


def detail(types, description, portion):
    """Une phrase courte : ce qu'on fait, et entre quelles rues."""
    types = types if isinstance(types, list) else [types or ""]
    quoi = " et ".join(dict.fromkeys(TRAVAUX[t.lower()] for t in types if t.lower() in TRAVAUX)) or re.split(r" ?[:(.]", description or "")[0].strip()[:90] or "Travaux"
    portion = re.sub(r"(\w)- (\w)", r"\1-\2", re.sub(r" *\((RD|A) ?\d+\w*\)", "", portion or "")).strip(" .")
    return quoi[:1].upper() + quoi[1:] + (", " + portion if portion else "")


def periode(txt):
    """« entre avril 2026 et septembre 2027 » → (2026-04-01, 2027-09-30). (None, None) si on ne comprend pas."""
    annees = re.findall(r"20\d\d", txt or "")
    if not annees:
        return None, None
    bornes, annee = [], int(annees[-1])
    for mot, an in reversed(re.findall(rf"({'|'.join(MOIS + list(SAISONS))})(?: (20\d\d))?", txt.lower())):
        annee = int(an or annee)
        m1, m2 = SAISONS.get(mot) or (MOIS.index(mot) + 1,) * 2
        bornes.insert(0, (annee, m1, m2))
    bornes = bornes or [(int(annees[0]), 1, 1), (annee, 12, 12)]
    (a1, m1, _), (a2, _, m2) = bornes[0], bornes[-1]
    return dt.date(a1, m1, 1).isoformat(), (dt.date(a2 + m2 // 12, m2 % 12 + 1, 1) - dt.timedelta(days=1)).isoformat()


def travaux_ville():
    rep = appeler("https://data.seineouest.fr" + ODS + "travaux-avis-riverains/records", lambda r: r.get("results"), limit=100)
    for r in rep["results"]:
        if (r.get("commune") or "").upper() == "BOULOGNE-BILLANCOURT":
            effet = (r.get("impact") or "").strip()
            yield r, nom_rue(r.get("localisation") or "Boulogne"), detail(r.get("type_travaux"), r.get("description"), r.get("comp_loc")), \
                EFFETS.get(effet.lower(), effet) or None, r.get("date_debut"), r.get("date_fin"), r.get("url_doc")


def travaux_departement():
    site = "https://boulognebillancourt-seineouest.opendatasoft.com"
    rep = appeler(f"{site}{ODS}{CD92}/records", lambda r: r.get("results"), limit=100)
    for r in rep["results"]:
        if r.get("avancement") == "Travaux en cours":
            # Cette source ne dit pas l'effet sur les voitures.
            yield r, nom_rue(r.get("voie") or "Boulogne"), detail(r.get("type_travaux"), r.get("description_travaux"), r.get("delimitation")), \
                None, *periode(r.get("date_travaux")), r.get("lien") or f"{site}/explore/dataset/{CD92}/"


def main():
    maintenant = dt.datetime.now(PARIS)
    auj, ancien = maintenant.date(), lire(SORTIE)

    def essayer(nom, source, sinon):
        try:
            return source()
        except Exception as e:  # chaque source peut tomber seule
            print(f"{nom} : {e}. On garde l'ancienne valeur.")
            return sinon

    temps = essayer("Météo", meteo, {})
    periodes = essayer("Vacances", vacances, ancien.get("vacances_zone_c", []))
    jours = dict(ancien.get("jours", {}))
    for n in range((auj - DEBUT).days + 1):
        j = DEBUT + dt.timedelta(days=n)
        avant = jours.get(j.isoformat(), {})
        vide = {"pluie_mm": None, "pluie_heures": [], "temp_min": None, "temp_max": None}
        jours[j.isoformat()] = {**vide, **avant, **temps.get(j.isoformat(), {}), "ferie": feries(j.year).get(j),
                                "vacances": en_vacances(j, periodes) if periodes else avant.get("vacances")}
    travaux = []
    for source, fonction in (("Grand Paris Seine Ouest", travaux_ville), ("Département des Hauts-de-Seine", travaux_departement)):
        def lister():
            return [{"lieu": lieu, "detail": det, "effet": effet, "debut": debut, "fin": fin, "lat": (r.get("geo_point_2d") or {}).get("lat"),
                     "lng": (r.get("geo_point_2d") or {}).get("lon"), "source": source, "lien": lien} for r, lieu, det, effet, debut, fin, lien in fonction()]
        travaux += essayer("Travaux, " + source, lister, [t for t in ancien.get("travaux", []) if t["source"] == source])
    travaux = [t for t in travaux if not t["fin"] or t["fin"] >= auj.isoformat()]  # les chantiers finis sont retirés
    ecrire({"maj": maintenant.isoformat(timespec="seconds"), "jours": dict(sorted(jours.items())), "travaux": travaux, "vacances_zone_c": periodes}, SORTIE)
    print(f"OK → contexte de {len(jours)} jours, {len(travaux)} chantiers")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # ne bloque jamais le robot
        print(f"Contexte non mis à jour : {e}")
