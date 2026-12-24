#!/usr/bin/env python3
"""Mesure la circulation à Boulogne-Billancourt avec les bus (API PRIM, Île-de-France Mobilités, Licence Mobilités).

Principe : une photo par minute des bus en route. Quand un arrêt disparaît de la liste d'un bus, le bus vient d'y passer :
on garde sa dernière heure prévue (précision d'environ une minute). Le temps entre deux arrêts donne le temps de trajet.

Environ un appel par minute de 6h30 à 22h30, sous le quota gratuit de 1 000 appels par jour.
  python3 bus/collecteur_bus.py --minutes 90
Écrit bus/passages/AAAA-MM-JJ.csv (date de Paris) : heure;ligne;course;arret_id;arret
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys
import time
from zoneinfo import ZoneInfo

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ICI)
import sonde_bus as sonde  # noqa: E402

PARIS = ZoneInfo("Europe/Paris")
INTERVALLE = 62  # secondes entre deux photos : 16 h par jour = 930 appels, sous le quota de 1 000
RETARD_MAX, AVANCE_MAX = 240, 75  # secondes entre l'heure prévue et la dernière photo où l'arrêt était encore annoncé


def photo(courses, arrets):
    """{(course, arrêt): (heure prévue, ligne)} pour les arrêts suivis. Garde la première heure si l'arrêt est annoncé deux fois."""
    vue = {}
    for c in courses:
        course = sonde.ref(c.get("DatedVehicleJourneyRef"))
        ligne = sonde.ref(c.get("PublishedLineName"))
        for a in c["EstimatedCalls"]["EstimatedCall"]:
            arret = sonde.ref(a.get("StopPointRef")).rstrip(":").split(":")[-1]
            prevu = a.get("ExpectedDepartureTime") or a.get("ExpectedArrivalTime")
            if arret in arrets and course and prevu:
                h = dt.datetime.fromisoformat(prevu.replace("Z", "+00:00"))
                if (course, arret) not in vue or h < vue[course, arret][0]:
                    vue[course, arret] = (h, ligne)
    return vue


def passages(avant, heure_avant, apres):
    """Arrêts annoncés dans la photo d'avant et plus dans celle d'après, dont l'heure prévue colle avec un passage."""
    res = []
    for (course, arret), (h, ligne) in avant.items():
        if (course, arret) not in apres and -RETARD_MAX <= (h - heure_avant).total_seconds() <= AVANCE_MAX:
            res.append((h, ligne, course, arret))
    return sorted(res)


def dans_plage(plage):
    if not plage:
        return True
    debut, fin = plage.split("-")
    return debut <= dt.datetime.now(PARIS).strftime("%H:%M") < fin


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--minutes", type=int, default=60)
    p.add_argument("--plage", default="", help="heures de Paris où mesurer, ex. 06:30-22:30 (défaut : toujours)")
    a = p.parse_args()
    cle = os.environ.get("PRIM_API_KEY", "").strip()
    if not cle:
        sys.exit("Ajoutez le secret GitHub PRIM_API_KEY (jeton du portail PRIM).")
    with open(os.path.join(ICI, "axes_bus.json"), encoding="utf-8") as f:
        arrets = json.load(f)["arrets"]
    # tous les arrêts de Boulogne : les arrêts intermédiaires serviront à affiner le calcul, sans appel de plus
    with open(os.path.join(ICI, "arrets_boulogne.json"), encoding="utf-8") as f:
        arrets = {**{i: a["nom"] for i, a in json.load(f).items()}, **arrets}
    os.makedirs(os.path.join(ICI, "passages"), exist_ok=True)
    if a.plage:  # lancé un peu trop tôt le matin : on attend l'ouverture (au plus 90 min)
        h, m = map(int, a.plage.split("-")[0].split(":"))
        ici = dt.datetime.now(PARIS)
        attente = (ici.replace(hour=h, minute=m, second=0, microsecond=0) - ici).total_seconds()
        if 0 < attente <= 5400:
            time.sleep(attente + 1)
    fin = time.monotonic() + a.minutes * 60
    avant, heure_avant, total, rates = None, None, 0, 0
    while time.monotonic() < fin and dans_plage(a.plage):
        debut = time.monotonic()
        try:
            maintenant = dt.datetime.now(dt.timezone.utc)
            vue = photo(sonde.courses_boulogne(sonde.appel(cle), arrets), arrets)
        except (OSError, ValueError, KeyError, SystemExit) as e:  # coupure passagère : on garde la photo d'avant
            rates += 1
            print(f"photo ratée : {e}")
            if rates > 10:
                sys.exit("Trop de photos ratées.")
            time.sleep(30)
            continue
        if avant is not None:
            for h, ligne, course, arret in passages(avant, heure_avant, vue):
                h = h.astimezone(PARIS)
                chemin = os.path.join(ICI, "passages", h.strftime("%Y-%m-%d") + ".csv")
                neuf = not os.path.exists(chemin)
                with open(chemin, "a", newline="", encoding="utf-8") as f:
                    w = csv.writer(f, delimiter=";")
                    if neuf:
                        w.writerow(["heure", "ligne", "course", "arret_id", "arret"])
                    w.writerow([h.strftime("%H:%M:%S"), ligne, course.split("::")[-1], arret, arrets[arret]])
                total += 1
        avant, heure_avant = vue, maintenant
        time.sleep(max(0, INTERVALLE - (time.monotonic() - debut)))
    print(f"{total} passages de bus enregistrés, {rates} photos ratées")


if __name__ == "__main__":
    main()
