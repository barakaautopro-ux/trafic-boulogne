#!/usr/bin/env python3
"""Transforme les passages de bus en temps de trajet par axe et par heure, pour l'app et pour le bot. Aucun appel à l'API.
Lit bus/passages/AAAA-MM-JJ.csv, écrit site/data/archive/, site/data/dernier.json et site/data/bot/."""
import collections
import csv
import datetime as dt
import json
import os
import statistics
import sys
from zoneinfo import ZoneInfo

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ICI, ".."))
from collecteur_trafic import ecrire, exporter_bot, niveau  # noqa: E402

PARIS = ZoneInfo("Europe/Paris")
DATA = os.path.join(ICI, "..", "site", "data")


def secondes(txt):
    h, m, s = txt.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


def trajets(lignes, axes):
    """[(axe, seconde de départ, durée)] : un trajet par bus vu au départ puis à l'arrivée d'un axe."""
    courses = collections.defaultdict(list)
    for r in lignes:
        courses[r["course"]].append((secondes(r["heure"]), r["arret_id"]))
    res = []
    for passages in courses.values():
        passages.sort()
        for x in axes:
            for t, a in passages:
                if a not in x["departs"]:
                    continue
                fin = next((u for u, b in passages if u > t and b in x["arrivees"]), None)
                # plus de 45 km/h ou plus de 6 fois le temps calme : erreur de suivi, pas du trafic
                if fin and x["longueur_m"] / 12.5 <= fin - t <= 6 * x["duree_a_vide_s"]:
                    res.append((x["id"], t, fin - t))
                break
    return res


def mesure(axe, durees):
    d, vide = statistics.median(durees), axe["duree_a_vide_s"]
    ratio = max(d / vide, 1)
    return {"ratio": round(ratio, 3), "duree_s": round(d), "duree_a_vide_s": round(min(vide, d)), "niveau": niveau(ratio),
            "vitesse_kmh": round(axe["longueur_m"] / d * 3.6, 1), "n": len(durees)}


def grouper(liste, axes):
    par_axe = collections.defaultdict(list)
    for ident, _, d in liste:
        par_axe[ident].append(d)
    return {x["id"]: mesure(x, par_axe[x["id"]]) for x in axes if par_axe[x["id"]]}


def main():
    with open(os.path.join(ICI, "axes_bus.json"), encoding="utf-8") as f:
        axes = json.load(f)["axes"]
    dossier, arch = os.path.join(ICI, "passages"), os.path.join(DATA, "archive")
    os.makedirs(arch, exist_ok=True)
    jours, dernier = [], None
    for nom in sorted(os.listdir(dossier)) if os.path.isdir(dossier) else []:
        date = nom[:-4]
        with open(os.path.join(dossier, nom), encoding="utf-8") as f:
            lignes = list(csv.DictReader(f, delimiter=";"))
        tous = trajets(lignes, axes)
        heures = collections.defaultdict(list)
        for t in tous:
            heures[t[1] // 3600].append(t)
        if not heures:
            continue
        ecrire({"date": date, "releves": {f"{h:02d}:00": grouper(l, axes) for h, l in sorted(heures.items())}}, os.path.join(arch, date + ".json"))
        jours.append(date)
        # direct : bus arrivés pendant la dernière heure mesurée
        fin = max(t + d for _, t, d in tous)
        minuit = dt.datetime.fromisoformat(date).replace(tzinfo=PARIS)
        dernier = {"heure": (minuit + dt.timedelta(seconds=fin)).isoformat(timespec="minutes"),
                   "mesures": grouper([t for t in tous if t[1] + t[2] > fin - 3600], axes)}
        print(f"{date} : {len(tous)} trajets de bus, {len(heures)} heures, {len({t[0] for t in tous})} axes sur {len(axes)}")
    if jours:
        ecrire({"jours": jours, "dernier": dernier["heure"],
                "troncons": {x["id"]: {k: x[k] for k in ("nom", "sens", "quartier", "type", "origine", "destination")} for x in axes}},
               os.path.join(arch, "index.json"))
        ecrire(dernier, os.path.join(DATA, "dernier.json"))
    exporter_bot(DATA)


if __name__ == "__main__":
    main()
