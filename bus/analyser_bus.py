#!/usr/bin/env python3
"""Transforme les passages de bus en temps de trajet par axe et par heure, pour l'app et pour le bot. Aucun appel à l'API.
Lit bus/passages/AAAA-MM-JJ.csv(.gz), écrit site/data/archive/ (heures et demi-heures), site/data/rues.json, dernier.json et bot/."""
import collections
import csv
import datetime as dt
import gzip
import json
import math
import os
import re
import statistics
import sys
from zoneinfo import ZoneInfo

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ICI, ".."))
from collecteur_trafic import JOURS, ecrire, exporter_bot, niveau  # noqa: E402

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


def trajets_rues(lignes, troncons):
    """[(tronçon, ligne, seconde de départ, durée)] : temps de chaque bus d'un arrêt au suivant, dans toutes les rues desservies."""
    rangs, courses = collections.defaultdict(lambda: collections.defaultdict(dict)), collections.defaultdict(list)
    for r in lignes:
        m, t = RANG.match(r["course"]), secondes(r["heure"])
        if m:
            rangs[r["ligne"], m[3]][r["arret_id"]][m[1], int(m[2])] = t
        else:
            courses[r["ligne"], r["course"]].append((t, r["arret_id"]))
    suites = collections.defaultdict(list)
    for (ligne, _), p in courses.items():
        p.sort()
        for (t, a), (u, b) in zip(p, p[1:]):
            suites[ligne, a, b].append((t, u - t))
    res = []
    for x in troncons:
        mini, attendu = x["longueur_m"] / 14, max(x["longueur_m"] / 5.5, 25)
        for a, b, ligne, _ in x["liens"]:
            temps = list(suites.get((ligne, a, b), ()))
            for sens in "AR":
                p = rangs.get((ligne, sens), {})
                if len(p.get(a, ())) >= 5 and len(p.get(b, ())) >= 5:
                    for (jour, n), k in decalages(p[a], p[b], attendu).items():
                        if (jour, n + k) in p[b]:
                            temps.append((p[a][jour, n], p[b][jour, n + k] - p[a][jour, n]))
            res += [(x["id"], ligne, t, d) for t, d in temps if mini <= d <= 8 * attendu + 60]
    return res


DEBUT, FIN, PAS = 390, 1350, 30  # 6h30 à 22h30, par demi-heure (en minutes)


class Estimation:
    """Temps de parcours à un moment donné, plus juste que la médiane des quelques bus de l'heure. Un bus seul est très variable
    (feux, montées) : on part de la tendance de toute la ville à ce moment, puis on la corrige avec les bus du tronçon passés autour,
    d'autant plus qu'ils sont nombreux. Vérifié sur 46 000 temps réels : l'erreur sur un bus caché aux calculs diminue nettement."""

    def __init__(self, par_jour, largeur, poids):
        self.largeur, self.poids, series = largeur, poids, collections.defaultdict(list)
        for tous in par_jour.values():
            for ident, ligne, t, d in tous:
                series[ident, ligne].append(d)
        medianes = {k: math.log(statistics.median(v)) for k, v in series.items() if len(v) >= 12}
        self.base, self.obs, self.ville = {}, {}, {}
        for ident in {k[0] for k in medianes}:
            l = [(m, len(series[k])) for k, m in medianes.items() if k[0] == ident]
            self.base[ident] = sum(m * n for m, n in l) / sum(n for _, n in l)
        for jour, tous in par_jour.items():
            o = collections.defaultdict(list)
            for ident, ligne, t, d in tous:
                if (ident, ligne) in medianes:
                    o[ident].append(((t + d / 2) / 60, min(max(math.log(d) - medianes[ident, ligne], -1.1), 1.4)))
            self.obs[jour] = o
            paquets = collections.defaultdict(lambda: [0, 0.0])  # par tranche de 5 min, pour aller vite
            for l in o.values():
                for t, y in l:
                    paquets[int(t // 5)][0] += 1
                    paquets[int(t // 5)][1] += y
            self.ville[jour] = {}
            for q in range(0, 1500, 5):
                n = s = 0
                for c, (m, y) in paquets.items():
                    if abs(c * 5 + 2.5 - q) < 60:
                        w = math.exp(-((c * 5 + 2.5 - q) / 20) ** 2 / 2)
                        n, s = n + w * m, s + w * y
                self.ville[jour][q] = s / n if n > .5 else None
        niveaux = collections.defaultdict(list)
        for jour in par_jour:
            for ident in self.base:
                for t in range(420, 1320, 30):
                    if (x := self.ecart(jour, ident, t + 15)) is not None:
                        niveaux[ident].append(x)
        self.calme = {i: sorted(v)[len(v) // 10] for i, v in niveaux.items()}  # le dixième des moments les plus rapides

    def ecart(self, jour, ident, t):
        g = self.ville[jour].get(int(t // 5) * 5)
        l = self.obs[jour].get(ident)
        if g is None or not l:
            return None
        n = s = 0
        for u, y in l:
            if abs(u - t) < 3 * self.largeur:
                w = math.exp(-((u - t) / self.largeur) ** 2 / 2)
                n, s = n + w, s + w * (y - g)
        return g + s / (n + self.poids) if n >= .6 else None

    def bus(self, jour, ident, debut, fin):
        return sum(debut <= u < fin for u, _ in self.obs[jour].get(ident, ()))

    def valeur(self, jour, x, t, debut, fin):
        """Mesure affichée pour le tronçon x à la minute t ; n = bus comptés entre debut et fin."""
        ident = x["id"]
        e = self.ecart(jour, ident, t) if ident in self.calme else None
        if e is None:
            return None
        ratio, calme = max(math.exp(e - self.calme[ident]), 1), math.exp(self.base[ident] + self.calme[ident])
        return {"ratio": round(ratio, 3), "duree_s": round(calme * ratio), "duree_a_vide_s": round(calme), "niveau": niveau(ratio),
                "vitesse_kmh": round(x["longueur_m"] / (calme * ratio) * 3.6, 1), "n": self.bus(jour, ident, debut, fin)}


# Voitures par jour, les deux sens réunis : comptages du département des Hauts-de-Seine (Licence Ouverte)
VOITURES = {"Pont de Sèvres": "environ 81 700 (2022)", "Avenue Édouard-Vaillant": "environ 46 400 (2021)", "Avenue du Général Leclerc": "environ 45 400 (2021)",
            "Avenue du Maréchal de Lattre de Tassigny": "environ 29 200 (2021)", "Route de la Reine": "de 14 600 à 20 100 selon l'endroit (2021)",
            "Boulevard des Îles": "environ 19 700 (2021)", "Quai du Point du Jour": "environ 18 000 (2021)",
            "Boulevard de la République": "environ 11 500 (2021)", "Avenue André-Morizet": "environ 10 800 (2021)"}


def voitures(nom):
    return next(({"voitures_par_jour": v} for k, v in VOITURES.items() if nom.startswith(k) and " à " not in nom), {})


def plages(heures):
    """{7: "fluide", 8: "dense", 9: "dense"} devient « 07h fluide ; 08h-09h dense »."""
    res = []
    for h, n in sorted(heures.items()):
        if res and res[-1][2] == n and res[-1][1] == h - 1:
            res[-1][1] = h
        else:
            res.append([h, h, n])
    return " ; ".join(f"{a:02d}h{f'-{b:02d}h' if b > a else ''} {n}" for a, b, n in res)


def rues_du_jour(date, rues, e):
    """Fichier du bot : chaque rue, chaque portion et chaque sens, en quelques mots."""
    res = collections.defaultdict(list)
    for x in rues:
        m = {h: v for h in range(7, 23) if (v := e.valeur(date, x, h * 60 + 30, h * 60, h * 60 + 60)) and v["n"]}
        if m:
            pire, mieux = max(m, key=lambda h: m[h]["ratio"]), min(m, key=lambda h: m[h]["ratio"])
            res[x["nom"]].append({"portion": f"de {x['de']} à {x['a']}, {x['longueur_m']} m", "niveaux": plages({h: v["niveau"] for h, v in m.items()}),
                                  "pire_heure": f"{pire:02d}h : {m[pire]['duree_s'] / 60:.1f} min au lieu de {m[pire]['duree_a_vide_s'] / 60:.1f}, {m[pire]['vitesse_kmh']} km/h, {m[pire]['n']} bus",
                                  "meilleure_heure": f"{mieux:02d}h : {m[mieux]['duree_s'] / 60:.1f} min"} | ({"remarque": "couloir de bus : les voitures peuvent rouler moins bien"} if x["couloir_bus"] >= .4 else {}))
    d = dt.date.fromisoformat(date)
    return {"date": date, "jour": JOURS[d.weekday()], "disponible": bool(res),
            "message": "Mesures faites avec les bus, arrêt par arrêt, heure de Paris. Source : Île-de-France Mobilités, Licence Mobilités." if res else "Aucun relevé pour cette date.",
            "rues": [{"rue": n} | voitures(n) | {"portions": p} for n, p in sorted(res.items())]}


def lire(nom):
    with open(os.path.join(ICI, nom), encoding="utf-8") as f:
        return json.load(f)


def passages(chemin):
    ouvrir = gzip.open if chemin.endswith(".gz") else open
    with ouvrir(chemin, "rt", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))


def main():
    axes, rues = lire("axes_bus.json")["axes"], lire("rues_bus.json")["troncons"]
    dossier, arch = os.path.join(ICI, "passages"), os.path.join(DATA, "archive")
    os.makedirs(os.path.join(arch, "fin"), exist_ok=True)
    os.makedirs(os.path.join(DATA, "bot", "rues"), exist_ok=True)
    noms = sorted(n for n in os.listdir(dossier) if n[:4].isdigit()) if os.path.isdir(dossier) else []
    par_axe, par_rue = {}, {}
    for nom in noms[-35:]:  # les jours plus anciens restent tels qu'ils ont été publiés
        lignes = passages(os.path.join(dossier, nom))
        par_axe[nom[:10]] = [(i, "", t, d) for i, t, d in trajets(lignes, axes)]
        par_rue[nom[:10]] = trajets_rues(lignes, rues)
    par_axe = {j: t for j, t in par_axe.items() if t}
    if not par_axe:
        return
    ea, er = Estimation(par_axe, 30, 6), Estimation({j: par_rue[j] for j in par_axe}, 40, 12)
    rues = [x for x in rues if x["id"] in er.calme]
    for date, tous in par_axe.items():
        dernier_bus = max(t + d for _, _, t, d in tous) / 60
        releves, creneaux = {}, [q for q in range(DEBUT, FIN, PAS) if q + 10 <= dernier_bus]
        for h in sorted({int(t // 3600) for _, _, t, _ in tous}):
            m = {x["id"]: v for x in axes if (v := ea.valeur(date, x, h * 60 + 30, h * 60, h * 60 + 60)) and v["n"]}
            if m:
                releves[f"{h:02d}:00"] = m
        ecrire({"date": date, "releves": releves}, os.path.join(arch, date + ".json"))
        fin = {"date": date, "debut": DEBUT, "pas": PAS, "calme": {}, "ratio": {}, "bus": {}}
        for e, liste in ((ea, axes), (er, rues)):
            for x in liste:
                v = [e.valeur(date, x, q + PAS / 2, q - PAS / 2, q + 1.5 * PAS) for q in creneaux]
                if any(v):
                    fin["calme"][x["id"]] = next(m for m in v if m)["duree_a_vide_s"]
                    fin["ratio"][x["id"]] = [m and round(m["ratio"] * 100) for m in v]
                    fin["bus"][x["id"]] = "".join(str(min(m["n"], 9)) if m else "0" for m in v)
        with open(os.path.join(arch, "fin", date + ".json"), "w", encoding="utf-8") as f:
            json.dump(fin, f, separators=(",", ":"))
        ecrire(rues_du_jour(date, rues, er), os.path.join(DATA, "bot", "rues", date + ".json"))
        print(f"{date} : {len(tous)} trajets d'axe, {len(par_rue[date])} temps d'arrêt à arrêt, {len(releves)} heures, {len(fin['ratio'])} tronçons")
    # direct : la dernière heure mesurée
    minuit = dt.datetime.fromisoformat(date).replace(tzinfo=PARIS)
    direct = [{x["id"]: v for x in l if (v := e.valeur(date, x, dernier_bus - 20, dernier_bus - 60, dernier_bus + 1)) and v["n"]} for e, l in ((ea, axes), (er, rues))]
    dernier = {"heure": (minuit + dt.timedelta(minutes=dernier_bus)).isoformat(timespec="minutes"), "mesures": direct[0], "rues": direct[1]}
    ecrire({"jours": sorted(n[:10] for n in os.listdir(arch) if n[:4].isdigit()), "dernier": dernier["heure"],
            "troncons": {x["id"]: {k: x[k] for k in ("nom", "sens", "quartier", "type", "longueur_m", "origine", "destination")} | voitures(x["nom"]) for x in axes}},
           os.path.join(arch, "index.json"))
    ecrire({"source": "Île-de-France Mobilités (Licence Mobilités), IGN BD TOPO, GPSO et Hauts-de-Seine (Licence Ouverte)",
            "troncons": {x["id"]: {"nom": x["nom"], "sens": f"de {x['de']} à {x['a']}", "longueur_m": x["longueur_m"], "couloir_bus": x["couloir_bus"],
                                   "lignes": sorted({l[2] for l in x["liens"]}), "origine": x["origine"], "destination": x["destination"],
                                   "polyline": x["polyline"]} | voitures(x["nom"]) for x in rues}}, os.path.join(DATA, "rues.json"))
    ecrire(dernier, os.path.join(DATA, "dernier.json"))
    exporter_bot(DATA)
    auj = dt.datetime.now(PARIS).date()
    for nom, jour in (("aujourdhui", auj), ("hier", auj - dt.timedelta(days=1))):
        ecrire(rues_du_jour(jour.isoformat(), rues if jour.isoformat() in par_rue else [], er), os.path.join(DATA, "bot", "rues", nom + ".json"))


if __name__ == "__main__":
    main()
