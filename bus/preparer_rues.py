#!/usr/bin/env python3
"""Prépare les rues mesurées : chaque tronçon va d'un arrêt de bus au suivant, avec son nom de rue officiel.
À relancer quand les lignes ou les arrêts changent (il faut pip install shapely) :
  curl -o gtfs.zip https://eu.ftp.opendatasoft.com/stif/GTFS/IDFM-gtfs.zip && python3 bus/preparer_rues.py gtfs.zip
Sources : horaires et tracés Île-de-France Mobilités (GTFS), rues IGN BD TOPO, couloirs de bus GPSO.
Écrit bus/rues_bus.json (tronçons et arrêts à suivre) et complète bus/arrets_boulogne.json."""
import collections
import csv
import io
import json
import math
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import zipfile

from shapely.geometry import LineString, MultiPoint, Point, shape
from shapely import concave_hull
from shapely.ops import substring, transform
from shapely.strtree import STRtree

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ICI)
from preparer_axes import encode  # noqa: E402

KX, KY, O = 73290, 111200, (2.2399, 48.8374)  # mètres par degré à Boulogne
ZONE = (48.805, 48.865, 2.19, 2.285)
PETITS = {"De", "Du", "Des", "La", "Le", "Les", "Et", "D", "L"}


def xy(lon, lat):
    return (lon - O[0]) * KX, (lat - O[1]) * KY


def lire_json(url):
    for i in range(4):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                return json.load(r)
        except (OSError, ValueError) as e:
            err = e
            time.sleep(2 + i)
    raise SystemExit(f"{url[:80]} : {err}")


def rues_ign():
    """Tronçons de rue de l'IGN où un bus peut rouler."""
    rues, i = [], 0
    while True:
        q = dict(SERVICE="WFS", VERSION="2.0.0", REQUEST="GetFeature", TYPENAMES="BDTOPO_V3:troncon_de_route", OUTPUTFORMAT="application/json",
                 SRSNAME="EPSG:4326", COUNT=1000, STARTINDEX=i, BBOX="48.812,2.200,48.858,2.275,urn:ogc:def:crs:EPSG::4326")
        lot = lire_json("https://data.geopf.fr/wfs/ows?" + urllib.parse.urlencode(q))["features"]
        for f in lot:
            p = f["properties"]
            if p["nature"] in ("Sentier", "Escalier", "Chemin") or (p["acces_vehicule_leger"] == "Physiquement impossible" and not p["reserve_aux_bus"]):
                continue
            g = [xy(*c[:2]) for c in f["geometry"]["coordinates"]]
            nom = p["nom_voie_ban_gauche"] or p["nom_voie_ban_droite"] or p["cpx_toponyme_route_nommee"] or ""
            rues.append({"g": LineString(g), "nom": nom, "sens": p["sens_de_circulation"], "sol": p["position_par_rapport_au_sol"],
                         "boulogne": "92012" in (p["insee_commune_gauche"], p["insee_commune_droite"])})
        i += 1000
        if len(lot) < 1000:
            return rues


def joli(nom):
    """« PONT DE SAINT-CLOUD » devient « Pont de Saint-Cloud »."""
    mots = [m if any(c.islower() for c in m) else "-".join(x.capitalize() for x in m.split("-")) for m in nom.split()]
    nom = " ".join(m.lower() if i and m in PETITS else m for i, m in enumerate(mots))
    for a, b in (("Seibert", "Seibert"), ("Dayde", "Daydé"), ("Edouard Vaillant", "Édouard-Vaillant"), ("Jean Jaurès", "Jean-Jaurès"), ("André Morizet", "André-Morizet"),
                 ("Jean Baptiste Clément", "Jean-Baptiste-Clément"), ("Ile ", "Île "), (" Iles", " Îles"), ("Emile", "Émile"), ("D'issy", "d'Issy"), ("Issy les", "Issy-les-"), ("Avenue le Jour", "Avenue Le Jour"),
                 ("President", "Président"), ("Rouget de Lisle", "Rouget de Lisle (Issy)"), ("Quai de Stalingrad", "Quai de Stalingrad (Issy)"),
                 ("Boulogne Billancourt Gambetta", "Gambetta"), ("Galliéni", "Gallieni"), ("Hôtel de Ville de Boulogne-Billancourt", "Hôtel de Ville")):
        nom = nom.replace(a, b)
    return nom.replace("les- ", "les-")


def rattacher(trace, rues, arbre):
    """Mètres parcourus dans chaque rue : le tracé est suivi tous les 8 m, en restant de préférence sur la même rue."""
    n = max(2, int(trace.length / 8))
    pts, cout, retour = [trace.interpolate(i / n, normalized=True) for i in range(n + 1)], None, []
    for i, p in enumerate(pts):
        a, b = pts[max(0, i - 1)], pts[min(n, i + 1)]
        cap, choix = math.atan2(b.y - a.y, b.x - a.x), {}
        for k in arbre.query(p.buffer(28)):
            r = rues[k]
            d = r["g"].distance(p)
            if d > 28:
                continue
            m = r["g"].project(p)
            u, v = r["g"].interpolate(max(0, m - 3)), r["g"].interpolate(min(r["g"].length, m + 3))
            for s in (1, -1):
                ec = abs((math.atan2(s * (v.y - u.y), s * (v.x - u.x)) - cap + math.pi) % (2 * math.pi) - math.pi)
                if ec < 1.1:
                    interdit = r["sens"] == ("Sens inverse" if s == 1 else "Sens direct")
                    choix[k, s] = (d / 8) ** 2 / 2 + (ec / .4) ** 2 / 2 + 3 * interdit + 1.5 * (r["sol"] not in ("0", None))
        if not choix:
            continue
        if cout is None:
            cout = choix
            retour.append({})
            continue
        mieux, neuf, bk = min(cout, key=cout.get), {}, {}
        for (k, s), c in choix.items():
            opts = [(cout[mieux] + 6, mieux)]
            for (k2, s2), c2 in cout.items():
                if (k2, s2) == (k, s):
                    opts.append((c2, (k2, s2)))
                else:
                    fin, deb = rues[k2]["g"].coords[-1 if s2 == 1 else 0], rues[k]["g"].coords[0 if s == 1 else -1]
                    e = math.dist(fin, deb)
                    opts.append((c2 + (.3 if e < 3 else 4 if e < 25 else 9), (k2, s2)))
            m = min(opts, key=lambda o: o[0])
            neuf[k, s], bk[k, s] = m[0] + c, m[1]
        cout = neuf
        retour.append(bk)
    if not cout:
        return {}, 0
    k = min(cout, key=cout.get)
    suite = [k]
    for bk in reversed(retour[1:]):
        k = bk[k]
        suite.append(k)
    noms, dedans = collections.Counter(), 0
    for k, _ in suite:
        noms[rues[k]["nom"]] += trace.length / len(suite)
        dedans += rues[k]["boulogne"] / len(suite)
    return noms, dedans


def nommer(noms):
    noms.pop("", None)
    if not noms:
        return None
    total, liste = sum(noms.values()), noms.most_common(2)
    if len(liste) > 1 and liste[1][1] > .38 * total:
        return f"{joli(liste[0][0])} et {joli(liste[1][0])[0].lower()}{joli(liste[1][0])[1:]}"
    return joli(liste[0][0])


def main():
    z = zipfile.ZipFile(sys.argv[1])

    def lire(nom):
        return csv.DictReader(io.TextIOWrapper(z.open(nom), "utf-8-sig"))

    st = {}
    for s in lire("stops.txt"):
        if s["stop_lat"] and s["stop_lon"]:
            la, lo = float(s["stop_lat"]), float(s["stop_lon"])
            if ZONE[0] < la < ZONE[1] and ZONE[2] < lo < ZONE[3]:
                st[s["stop_id"].split(":")[-1]] = (la, lo, s["stop_name"])
    routes = {r["route_id"]: r["route_short_name"] for r in lire("routes.txt") if r["route_type"] in ("3", "700", "704")}
    trips = {t["trip_id"]: (t["route_id"], t["shape_id"]) for t in lire("trips.txt") if t["route_id"] in routes}
    rues = rues_ign()
    contour = concave_hull(MultiPoint([c for r in rues if r["boulogne"] for c in r["g"].coords]), ratio=.05).buffer(60)
    dedans = {a for a, s in st.items() if contour.contains(Point(xy(s[1], s[0])))}
    liens, f = {}, csv.reader(io.TextIOWrapper(z.open("stop_times.txt"), "utf-8-sig"))  # les arrêts d'une course se suivent dans le fichier
    t0 = next(f)
    it, ia, iq = (t0.index(x) for x in ("trip_id", "stop_id", "stop_sequence"))
    avant = (None, None, -9)
    for x in f:
        if x[it] not in trips:
            continue
        a, q = x[ia].rsplit(":", 1)[-1], int(x[iq])
        if avant[0] == x[it] and q - avant[2] == 1 and avant[1] in st and a in st and (a in dedans or avant[1] in dedans):
            route, trace = trips[x[it]]
            liens.setdefault((avant[1], a, routes[route]), [trace, route.split(":")[-1], 0])[2] += 1
        avant = (x[it], a, q)
    liens = {k: v for k, v in liens.items() if v[2] >= 20 and not k[2].startswith("N")}  # ni lignes de nuit, ni courses isolées
    voulus, traces = {v[0] for v in liens.values()}, collections.defaultdict(list)
    for p in lire("shapes.txt"):
        if p["shape_id"] in voulus:
            traces[p["shape_id"]].append((int(p["shape_pt_sequence"]), float(p["shape_pt_lon"]), float(p["shape_pt_lat"])))
    traces = {k: LineString([xy(lo, la) for _, lo, la in sorted(v)]) for k, v in traces.items()}
    arbre = STRtree([r["g"] for r in rues])
    bus = []
    for x in lire_json("https://data.seineouest.fr/api/explore/v2.1/catalog/datasets/les-amenagements-cyclables/exports/geojson?where=code_insee%3D%2292012%22")["features"]:
        if "bus" in (x["properties"].get("type_amgt_cycl") or "") and x["geometry"]:
            bus.append(transform(lambda lo, la, *_: xy(lo, la), shape(x["geometry"])).buffer(14))

    def morceau(a, b, trace):
        """Partie du tracé officiel entre deux arrêts."""
        if trace not in traces:
            return None
        L, res = traces[trace], []
        for s in (a, b):
            P, cum, r = Point(xy(st[s][1], st[s][0])), 0, []
            for p, q in zip(L.coords, L.coords[1:]):
                seg = LineString((p, q))
                r.append((seg.distance(P), cum + seg.project(P)))
                cum += seg.length
            m = min(r)[0]
            res.append([x for x in r if x[0] <= m + 25])
        c = min(((da + db + .02 * (xb - xa), xa, xb) for da, xa in res[0] for db, xb in res[1] if xb > xa + 20), default=None)
        return substring(L, c[1], c[2]) if c else None

    troncons = []
    for (a, b, ligne), (trace, route, n) in sorted(liens.items(), key=lambda kv: -kv[1][2]):
        g = morceau(a, b, trace)
        if g is None or g.length > 2500:
            continue
        for t in troncons:  # même rue, mêmes bouts à 70 m près : même tronçon, plusieurs lignes
            if all(math.dist(t["g"].coords[k], g.coords[k]) < 70 for k in (0, -1)) and t["g"].hausdorff_distance(g) < 70:
                t["liens"].append([a, b, ligne, route])
                break
        else:
            troncons.append({"g": g, "a": a, "b": b, "liens": [[a, b, ligne, route]]})
    res = []
    for t in troncons:
        noms, part = rattacher(t["g"], rues, arbre)
        nom = nommer(noms)
        if not nom or part < .3:
            continue
        bouts = {st[t["a"]][2].strip(), st[t["b"]][2].strip()}
        nom = "Pont de Sèvres" if {"Pont de Sèvres", "Musée de Sèvres"} <= bouts else "Pont de Saint-Cloud" if {"Parc de Saint-Cloud", "Pont de Saint-Cloud - Albert Kahn"} <= bouts else nom
        g = t["g"].simplify(1.5)
        couloir = max((t["g"].intersection(b).length for b in bus), default=0)
        couloir = sum(min(t["g"].intersection(b).length, t["g"].length) for b in bus) if couloir else 0
        pts = [(y / KY + O[1], x / KX + O[0]) for x, y in g.coords]
        res.append({"id": f"{t['a']}-{t['b']}", "nom": nom, "de": joli(st[t["a"]][2].strip()), "a": joli(st[t["b"]][2].strip()), "longueur_m": round(t["g"].length),
                    "couloir_bus": round(min(1, couloir / t["g"].length), 2), "liens": t["liens"],
                    "origine": {"lat": round(pts[0][0], 6), "lng": round(pts[0][1], 6)}, "destination": {"lat": round(pts[-1][0], 6), "lng": round(pts[-1][1], 6)},
                    "polyline": encode(pts)})
    res.sort(key=lambda t: (t["nom"], t["id"]))
    with open(os.path.join(ICI, "rues_bus.json"), "w", encoding="utf-8") as f:
        json.dump({"troncons": res}, f, ensure_ascii=False, indent=1)
    chemin = os.path.join(ICI, "arrets_boulogne.json")
    with open(chemin, encoding="utf-8") as f:
        arrets = json.load(f)
    avant = len(arrets)
    for t in res:
        for a, b, ligne, route in t["liens"]:
            for s in (a, b):
                x = arrets.setdefault(s, {"nom": st[s][2], "lat": st[s][0], "lon": st[s][1], "lignes": {}})
                x["lignes"].setdefault(route, ligne)
    with open(chemin, "w", encoding="utf-8") as f:
        json.dump(arrets, f, ensure_ascii=False, indent=0)
    rues_ = {r for t in res for r in t["nom"].split(" et ")}
    print(f"{len(res)} tronçons, {len(rues_)} rues, {sum(t['longueur_m'] for t in res) / 1000:.1f} km ; arrêts suivis : {avant} puis {len(arrets)}")


if __name__ == "__main__":
    main()
