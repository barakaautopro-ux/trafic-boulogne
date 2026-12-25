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
with open(os.path.join(ICI, "arrets_boulogne.json"), encoding="utf-8") as f:
    ARRETS = json.load(f)


def secondes(txt):
    h, m, s = txt.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


RANG = re.compile(r"^(\d{8})\.(\d+)\.([AR])\.")  # numéro de course de la RATP, ex. 20261224.12.A.C01152:LOC


def plausible(axe, duree):
    """Plus de 45 km/h ou plus de 6 fois le temps calme : erreur de suivi, pas du trafic."""
    return axe["longueur_m"] / 12.5 <= duree <= 6 * axe["duree_a_vide_s"]


def metres(a, b):
    """Distance à vol d'oiseau entre deux arrêts de Boulogne, ou None si l'un est inconnu."""
    if a not in ARRETS or b not in ARRETS:
        return None
    a, b = ARRETS[a], ARRETS[b]
    return math.hypot((a["lat"] - b["lat"]) * 111320, (a["lon"] - b["lon"]) * 73200)


def decalages(departs, arrivees, attendu):
    """{bus: écart de rang} entre deux arrêts proches. On cherche la suite d'écarts la plus crédible de la journée :
    durées proches du temps attendu (une minute ou deux entre voisins, bien moins que l'attente entre deux bus),
    peu de changements d'écart, peu de bus manquants à l'arrivée."""
    bus = sorted(departs, key=departs.get)
    couts, retours = None, []
    for jour, n in bus:
        t, notes = departs[jour, n], {}
        for k in range(-40, 41):
            d = arrivees.get((jour, n + k))
            if d is None:
                notes[k] = 1.0
            elif 0 < d - t <= 6 * attendu:
                notes[k] = min(abs(math.log(max(d - t, 20) / attendu)), 2)
            else:
                notes[k] = 3
        if couts is None:
            couts = notes
            continue
        mieux = min(couts, key=couts.get)
        choix = {k: k if couts[k] <= couts[mieux] + 1.5 else mieux for k in notes}
        couts = {k: notes[k] + (couts[k] if choix[k] == k else couts[mieux] + 1.5) for k in notes}
        retours.append(choix)
    k, res = min(couts, key=couts.get), {}
    for i in range(len(bus) - 1, -1, -1):
        res[bus[i]] = k
        if i:
            k = retours[i - 1][k]
    return res


def par_rang(axe, suite, passages):
    """Le numéro RATP est un rang (le n-ième bus à cet arrêt), pas un bus. Quand des bus commencent ou finissent en
    route, les rangs de deux arrêts sont décalés, et ce décalage change dans la journée. On le retrouve d'arrêt en arrêt."""
    presents = [a for a in suite if len(passages.get(a, {})) >= 3]
    if not presents or presents[0] != suite[0] or len(presents) < 2:
        return []
    pas = [metres(a, b) for a, b in zip(suite, suite[1:])]
    pas = pas if all(pas) else [1] * len(pas)
    part = {a: sum(pas[:i]) / sum(pas) for i, a in enumerate(suite)}  # avancement de l'arrêt sur l'axe, de 0 à 1
    fin = presents[-1]
    if part[fin] < 0.6:
        return []
    def attendu(a, b):
        return max(1.15 * axe["duree_a_vide_s"] * (part[b] - part[a]), 40)

    ecarts = {(a, b): decalages(passages[a], passages[b], attendu(a, b)) for i, a in enumerate(presents) for b in presents[i + 1:]}
    res = []
    for (jour, rang), t in passages[suite[0]].items():
        ici, reste = suite[0], presents[1:]
        while reste:  # arrêt suivant où ce bus a été vu
            for b in reste:
                k = ecarts[ici, b].get((jour, rang))
                if k is not None and 0 < passages[b].get((jour, rang + k), 0) - passages[ici][jour, rang] <= 6 * attendu(ici, b):
                    rang, reste, ici = rang + k, reste[reste.index(b) + 1:], b
                    break
            else:
                break
        if ici == fin:
            duree = (passages[fin][jour, rang] - t) / part[fin]  # arrêt final absent du temps réel : durée prolongée
            if plausible(axe, duree):
                res.append((axe["id"], t, duree))
    return res


def trajets(lignes, axes):
    """[(axe, seconde de départ, durée)] : un trajet par bus vu au départ puis à l'arrivée d'un axe."""
    courses, rangs = collections.defaultdict(list), collections.defaultdict(lambda: collections.defaultdict(dict))
    for r in lignes:
        m = RANG.match(r["course"])
        if m:
            rangs[r["ligne"], m[3]][r["arret_id"]][m[1], int(m[2])] = secondes(r["heure"])
        else:
            courses[r["course"]].append((secondes(r["heure"]), r["arret_id"]))
    res = []
    for x in axes:
        for ligne, suite in x["suites"].items():
            for sens in "AR":
                if (ligne, sens) in rangs:
                    res += par_rang(x, suite, rangs[ligne, sens])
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


def caler(axes, tous):
    """Remplace le temps calme des horaires par celui des vraies mesures (les 20 % de trajets les plus rapides de 7 h à 22 h)
    quand il est plus long. Sinon un axe où les bus attendent toujours au départ paraîtrait bouché toute la journée."""
    vus = collections.defaultdict(list)
    for ident, t, d in tous:
        if 7 * 3600 <= t < 22 * 3600:
            vus[ident].append(d)
    for x in axes:
        d = sorted(vus[x["id"]])
        if len(d) >= 40:
            x["duree_a_vide_s"] = max(x["duree_a_vide_s"], d[len(d) // 5])


def main():
    with open(os.path.join(ICI, "axes_bus.json"), encoding="utf-8") as f:
        axes = json.load(f)["axes"]
    dossier, arch = os.path.join(ICI, "passages"), os.path.join(DATA, "archive")
    os.makedirs(arch, exist_ok=True)
    jours, dernier, par_jour = [], None, {}
    for nom in sorted(os.listdir(dossier)) if os.path.isdir(dossier) else []:
        with open(os.path.join(dossier, nom), encoding="utf-8") as f:
            par_jour[nom[:-4]] = trajets(list(csv.DictReader(f, delimiter=";")), axes)
    caler(axes, [t for tous in par_jour.values() for t in tous])
    for date, tous in par_jour.items():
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
