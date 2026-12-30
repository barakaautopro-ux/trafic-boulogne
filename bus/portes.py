#!/usr/bin/env python3
"""Nombre de voitures par heure aux portes de Boulogne, compté par la Ville de Paris (sans clé, licence ODbL), sur 13 mois.
Écrit site/data/portes/ pour l'app et site/data/bot/portes/ pour le bot. Le premier lancement lit 13 mois, les suivants seulement les derniers jours.
Pour relire plus loin en arrière : python3 bus/portes.py 2026-12-20"""
import collections
import datetime as dt
import os
import statistics
import sys

import contexte
from contexte import DATA, MOIS, PARIS, appeler, ecrire, lire

API = "https://opendata.paris.fr/api/explore/v2.1/catalog/datasets/comptages-routiers-permanents/exports/json"
SORTIE, BOT = os.path.join(DATA, "portes"), os.path.join(DATA, "bot", "portes")
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
UN_JOUR = dt.timedelta(days=1)
MAXI = 3000  # voitures par heure. Au-delà, c'est un compteur déréglé (4 cas vers 6 000 en 13 mois, les vraies pointes restent sous 2 200)
# Sens déduit du tracé et des carrefours de départ et d'arrivée. Écartés car sans nombre de voitures (tout ou plus de la moitié
# des 13 mois) : 4595 porte Molitor, 4605 porte d'Auteuil, 4690 et 4692 rue Henry-de-La-Vaulx, 1027 pont du Garigliano.
CAPTEURS = {
    "4681": ("Avenue Édouard-Vaillant, porte de Saint-Cloud", "vers Paris", 48.83663, 2.25492),
    "4678": ("Avenue Édouard-Vaillant, porte de Saint-Cloud", "vers Boulogne", 48.83763, 2.25406),
    "4674": ("Avenue de la Porte-de-Saint-Cloud", "vers Paris", 48.83846, 2.25325),
    "4687": ("Avenue de la Porte-de-Saint-Cloud", "vers Boulogne", 48.83863, 2.25430),
    "4597": ("Porte Molitor", "vers Paris", 48.84525, 2.25651),
    "4607": ("Avenue de la Porte-d'Auteuil", "vers Paris", 48.84789, 2.25514),
    "4658": ("Quai Saint-Exupéry", "vers Paris", 48.83559, 2.26296),
    "1069": ("Quai d'Issy, près du pont du Garigliano", "vers Paris", 48.83842, 2.26936),
    "1067": ("Quai d'Issy, près du pont du Garigliano", "vers Boulogne", 48.83973, 2.27020),
    "1074": ("Quai d'Issy, avant la sortie du périphérique", "vers Boulogne", 48.83612, 2.26702),
    # Les deux bouts du pont sont dans Paris : ni « vers Paris », ni « vers Boulogne ».
    "1028": ("Pont du Garigliano", "du 15e vers le 16e", 48.83947, 2.26816),
}


def en_clair(d):
    return f"{JOURS[d.weekday()]} {'1er' if d.day == 1 else d.day} {MOIS[d.month - 1]} {d.year}"


def il_y_a_13_mois(d):
    a, m = divmod(d.year * 12 + d.month - 1 - 13, 12)
    return dt.date(a, m + 1, min(d.day, 28))


def telecharger(debut, fin):
    """{capteur: {jour: {heure: [(q, k)]}}} du jour debut au jour fin compris, par tranches d'un mois.
    t_1h est la FIN de l'heure, en temps universel : on enlève une heure puis on passe à l'heure de Paris."""
    recu, vide = collections.defaultdict(lambda: collections.defaultdict(lambda: collections.defaultdict(list))), None
    while debut <= fin:
        suite = min(debut + 31 * UN_JOUR, fin + UN_JOUR)
        a, b = (dt.datetime(d.year, d.month, d.day, tzinfo=PARIS).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") for d in (debut, suite))
        ids = ",".join(f'"{i}"' for i in CAPTEURS)
        try:
            lignes = appeler(API, lambda r: isinstance(r, list) and r, where=f'iu_ac in ({ids}) and t_1h>"{a}" and t_1h<="{b}"', select="iu_ac,t_1h,q,k")
        except OSError as e:
            if "réponse vide" not in str(e) or not recu:
                raise
            lignes, vide = [], debut  # normal à la fin : Paris n'a pas encore publié
        if lignes and vide:
            raise OSError(f"rien reçu pour le mois commençant le {vide}")  # un trou au milieu est une panne
        for r in lignes:
            h = dt.datetime.fromisoformat(r["t_1h"]).astimezone(dt.timezone.utc) - dt.timedelta(hours=1)
            h = h.astimezone(PARIS)
            recu[r["iu_ac"]][h.date().isoformat()][h.hour].append((r["q"] if (r["q"] or 0) <= MAXI else None, r["k"]))
        print(f"{debut} → {suite - UN_JOUR} : {len(lignes)} mesures")
        debut = suite
    return recu


def moyenne(valeurs, chiffres):
    """Moyenne arrondie (deux mesures pour la même heure au passage à l'heure d'hiver), ou None."""
    v = [x for x in valeurs if x is not None]
    v = round(statistics.fmean(v), chiffres) if v else None
    return int(v) if v is not None and v == int(v) else v


def fusionner(jours, recu):
    """Ajoute les nouvelles mesures. Une valeur connue n'est jamais effacée par un vide."""
    for j, heures in recu.items():
        avant = jours.get(j, {"q": [None] * 24, "k": [None] * 24})
        neuf = {"q": [moyenne([q for q, _ in heures.get(h, [])], 0) for h in range(24)], "k": [moyenne([k for _, k in heures.get(h, [])], 1) for h in range(24)]}
        neuf = {c: [avant[c][h] if v is None else v for h, v in enumerate(neuf[c])] for c in neuf}
        if any(v is not None for v in neuf["q"]):
            jours[j] = neuf


def calculer_habituel(jours, dernier, periodes):
    """{jour de semaine: 24 médianes} sur 12 semaines, sans jours fériés ni vacances. Il faut au moins trois jours."""
    listes = {str(s): [[] for _ in range(24)] for s in range(7)}
    for n in range(84):
        d = dernier - n * UN_JOUR
        if d.isoformat() in jours and d not in contexte.feries(d.year) and not contexte.en_vacances(d, periodes):
            for h, q in enumerate(jours[d.isoformat()]["q"]):
                if q is not None:
                    listes[str(d.weekday())][h].append(q)
    return {s: [round(statistics.median(v)) if len(v) >= 3 else None for v in heures] for s, heures in listes.items()}


def resume(d, donnees, dernier):
    """Un jour, en phrases, pour le bot."""
    capteurs = []
    for i, (nom, sens, _, _) in CAPTEURS.items():
        jour = donnees[i]["jours"].get(d.isoformat())
        if not jour:
            continue
        q, k, mesures = jour["q"], jour["k"], []
        for h in range(24):
            if q[h] is not None:
                hab = donnees[i]["habituel"][str(d.weekday())][h]
                mesures.append(f"{h:02d}:00 : {q[h]} voitures" + (f", habituel {hab}" if hab is not None else "")
                               + (f", saturation {round(k[h])} %" if k[h] is not None else ""))
        pointe = max((h for h in range(24) if q[h] is not None), key=lambda h: q[h])
        capteurs.append({"lieu": nom, "sens": sens, "voitures_jour": sum(v for v in q if v is not None), "heures_mesurees": len(mesures),
                         "heure_de_pointe": f"{pointe:02d}:00", "mesures": mesures})
    if capteurs:
        message = ("Voitures comptées par la Ville de Paris, heure de Paris. 07:00 veut dire de 7h à 8h. Habituel : même jour de la semaine, hors vacances et jours fériés. "
                   "Saturation : moins de 15 % fluide, 15 à 30 % chargé, 30 à 50 % saturé, 50 % et plus bloqué. Licence ODbL.")
    elif d > dernier:
        message = f"La Ville de Paris n'a pas encore publié les comptages du {en_clair(d)}. Dernier jour disponible : {en_clair(dernier)}."
    else:
        message = f"La Ville de Paris n'a pas publié de comptages pour le {en_clair(d)}. Dernier jour disponible : {en_clair(dernier)}."
    return {"date": d.isoformat(), "jour": JOURS[d.weekday()], "disponible": bool(capteurs), "message": message, "capteurs": capteurs}


def main():
    auj = dt.datetime.now(PARIS).date()
    limite = il_y_a_13_mois(auj)
    donnees = {i: {"id": i, "jours": lire(os.path.join(SORTIE, i + ".json")).get("jours", {})} for i in CAPTEURS}
    connus = [max(d["jours"], default="") for d in donnees.values()]
    # Un nouveau capteur dans la liste relance la lecture des 13 mois.
    debut = max(limite, dt.date.fromisoformat(max(connus)) - 3 * UN_JOUR) if all(connus) else limite
    if len(sys.argv) > 1:
        debut = max(limite, dt.date.fromisoformat(sys.argv[1]))
    recu = telecharger(debut, auj)
    for i, d in donnees.items():
        fusionner(d["jours"], recu.get(i, {}))
        d["jours"] = {j: v for j, v in sorted(d["jours"].items()) if j >= limite.isoformat()}
    tous = sorted({j for d in donnees.values() for j in d["jours"]})
    dernier = dt.date.fromisoformat(tous[-1])
    try:
        periodes = lire(contexte.SORTIE).get("vacances_zone_c") or contexte.vacances()
    except Exception as e:
        periodes = []
        print(f"Vacances inconnues ({e}) : l'habituel compte tous les jours.")
    for i, d in donnees.items():
        d["habituel"] = calculer_habituel(d["jours"], dernier, periodes)
        ecrire(d, os.path.join(SORTIE, i + ".json"))
    ecrire({"source": "Ville de Paris, comptages routiers permanents, licence ODbL", "lien": "https://opendata.paris.fr/explore/dataset/comptages-routiers-permanents/",
            "premier": tous[0], "dernier": tous[-1], "capteurs": [{"id": i, "nom": c[0], "sens": c[1], "lat": c[2], "lng": c[3]} for i, c in CAPTEURS.items()]},
           os.path.join(SORTIE, "index.json"))
    hier = auj - UN_JOUR
    garder = [hier - n * UN_JOUR for n in range(31)]
    for d in garder:
        ecrire(resume(d, donnees, dernier), os.path.join(BOT, d.isoformat() + ".json"))
    ecrire(resume(hier, donnees, dernier), os.path.join(BOT, "hier.json"))
    for nom in os.listdir(BOT):  # le bot n'a besoin que des 31 derniers jours
        if nom[:4].isdigit() and nom[:10] < garder[-1].isoformat():
            os.remove(os.path.join(BOT, nom))
    print(f"OK → portes de Boulogne : {len(CAPTEURS)} capteurs, du {tous[0]} au {tous[-1]}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # ne bloque jamais le robot, les fichiers restent comme avant
        print(f"Portes non mises à jour : {e}")
