#!/usr/bin/env python3
"""Transforme les passages de bus en temps de trajet par axe et par heure, pour l'app et pour le bot. Aucun appel à l'API.
Lit bus/passages/AAAA-MM-JJ.csv, écrit site/data/archive/, site/data/dernier.json et site/data/bot/."""
import collections
import csv
import datetime as dt
import json
import math
import os
import re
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


RANG = re.compile(r"^(\d{8})\.(\d+)\.([AR])\.")  # numéro de course de la RATP, ex. 20261224.12.A.C01152:LOC


def plausible(axe, duree):
    """Plus de 45 km/h ou plus de 6 fois le temps calme : erreur de suivi, pas du trafic."""
    return axe["longueur_m"] / 12.5 <= duree <= 6 * axe["duree_a_vide_s"]


def ecart(axe, durees):
    """Distance entre des durées et le temps attendu sur l'axe (0 = identique)."""
    d = statistics.median(durees)
    return abs(math.log(d / (1.15 * axe["duree_a_vide_s"]))) if d > 0 else 9


def par_rang(axe, departs, arrivees):
    """Le numéro RATP est un rang (le n-ième bus à cet arrêt), pas un bus. Quand des bus commencent ou finissent
    en route, les rangs de deux arrêts sont décalés. On cherche ce décalage sur la journée, puis autour de chaque bus."""
    paires = {}
    for k in range(-8, 9):
        d = {(jour, n): arrivees[jour, n + k] - t for (jour, n), t in departs.items() if (jour, n + k) in arrivees}
        if len(d) >= min(3, len(departs)):
            paires[k] = d
    if not paires:
        return []
    jour_entier = {k: ecart(axe, d.values()) for k, d in paires.items()}
    habituel = min(jour_entier, key=jour_entier.get)
    res = []
    for (jour, n), t in departs.items():
        notes = {}
        for k, d in paires.items():
            voisins = [d[jour, m] for m in range(n - 3, n + 4) if (jour, m) in d]
            if (jour, n) in d and voisins:
                notes[k] = ecart(axe, voisins) + (0.3 if k != habituel else 0)
        if notes:
            duree = paires[min(notes, key=notes.get)][jour, n]
            if plausible(axe, duree):
                res.append((axe["id"], t, duree))
    return res


def trajets(lignes, axes):
    """[(axe, seconde de départ, durée)] : un trajet par bus vu au départ puis à l'arrivée d'un axe."""
    courses, rangs = collections.defaultdict(list), collections.defaultdict(dict)
    for r in lignes:
        m = RANG.match(r["course"])
        if m:
            rangs[r["ligne"], m[3], r["arret_id"]][m[1], int(m[2])] = secondes(r["heure"])
        else:
            courses[r["course"]].append((secondes(r["heure"]), r["arret_id"]))
    res = []
    for x in axes:
        for (ligne, sens, arret), departs in rangs.items():
            if arret in x["departs"]:
                for fin in x["arrivees"]:
                    if (ligne, sens, fin) in rangs:
                        res += par_rang(x, departs, rangs[ligne, sens, fin])
        for passages in courses.values():
            passages.sort()
            t = next((t for t, a in passages if a in x["departs"]), None)
            fin = next((u for u, b in passages if t is not None and u > t and b in x["arrivees"]), None)
            if fin and plausible(x, fin - t):
                res.append((x["id"], t, fin - t))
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
