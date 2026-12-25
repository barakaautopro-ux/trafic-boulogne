#!/usr/bin/env python3
"""Prépare les axes mesurés par les bus à partir des horaires officiels (GTFS Île-de-France Mobilités).
À relancer quand les lignes ou les arrêts changent :
  curl -o gtfs.zip https://eu.ftp.opendatasoft.com/stif/GTFS/IDFM-gtfs.zip && python3 bus/preparer_axes.py gtfs.zip
Écrit bus/axes_bus.json (arrêts de départ et d'arrivée, tracé, temps de référence) et
site/data/trafic_boulogne.json (temps habituel par jour et par heure, tiré des horaires des bus)."""
import collections
import csv
import datetime as dt
import io
import json
import math
import os
import sys
import zipfile

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ICI, ".."))
from collecteur_trafic import niveau  # noqa: E402

JOURS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
# id, rue, sens, quartier, type, arrêts de départ, arrêts d'arrivée, arrêts de passage obligés (vide = aucun)
AXES = [
    ("pont-st-cloud-vers-boulogne", "Pont de Saint-Cloud", "vers Boulogne", "Pont de Saint-Cloud", "pont", "474434 24918 37783 478511 37135", "27091", ""),
    ("pont-st-cloud-vers-st-cloud", "Pont de Saint-Cloud", "vers Saint-Cloud", "Pont de Saint-Cloud", "pont", "427159", "474434 493435 37784", ""),
    ("pont-sevres-vers-boulogne", "Pont de Sèvres", "vers Boulogne", "Pont de Sèvres", "pont", "9978", "24484", ""),
    ("pont-sevres-vers-sevres", "Pont de Sèvres", "vers Sèvres", "Pont de Sèvres", "pont", "493349 8013 8012 40211", "8101", ""),
    ("reine-ouest-vers-centre", "Route de la Reine (ouest)", "vers Bd Jean-Jaurès et Paris", "Rhin et Danube", "axe majeur", "420439", "25542", ""),
    ("reine-ouest-vers-pont-st-cloud", "Route de la Reine (ouest)", "vers Pont de Saint-Cloud", "Rhin et Danube", "axe majeur", "25545", "420440", ""),
    ("reine-est-vers-paris", "Route de la Reine (est)", "vers Porte de Saint-Cloud", "Victor Hugo", "axe majeur", "25542", "25516", "24017"),
    ("reine-est-vers-jean-jaures", "Route de la Reine (est)", "vers Bd Jean-Jaurès", "Victor Hugo", "axe majeur", "420443", "25545", "24019"),
    ("vaillant-vers-paris", "Avenue Édouard-Vaillant", "vers Porte de Saint-Cloud", "Marcel Sembat", "axe majeur", "40608 41286", "37719 463531", "25509"),
    ("vaillant-vers-marcel-sembat", "Avenue Édouard-Vaillant", "vers Marcel Sembat", "Marcel Sembat", "axe majeur", "37719 420443", "7832 488349", "8125"),
    ("jaures-nord-vers-reine", "Boulevard Jean-Jaurès (nord)", "vers Route de la Reine", "Église - Jean Jaurès", "axe majeur", "28123", "25542", "39565"),
    ("jaures-nord-vers-eglise", "Boulevard Jean-Jaurès (nord)", "vers l'Église", "Église - Jean Jaurès", "axe majeur", "28130", "22548", "28125"),
    ("jaures-sud-vers-pont-billancourt", "Boulevard Jean-Jaurès (sud)", "vers Pont de Billancourt", "Point du Jour", "axe majeur", "28129", "28122", "28121"),
    ("jaures-sud-vers-sembat", "Boulevard Jean-Jaurès (sud)", "vers Marcel Sembat", "Point du Jour", "axe majeur", "40807", "24034", "35144"),
    ("morizet-vers-sembat", "Avenue André-Morizet", "vers Marcel Sembat", "Hôtel de Ville", "axe majeur", "427199", "40608", "9271"),
    ("morizet-vers-rhin-danube", "Avenue André-Morizet", "vers Rhin et Danube", "Hôtel de Ville", "axe majeur", "7832", "28749", "40824"),
    ("jbc-vers-rhin-danube", "Avenue Jean-Baptiste-Clément", "vers Rhin et Danube", "Église - Albert Kahn", "axe majeur", "34240", "427168", "427165"),
    ("jbc-vers-eglise", "Avenue Jean-Baptiste-Clément", "vers l'Église", "Église - Albert Kahn", "axe majeur", "427169", "34241", "427167"),
    ("gallieni-reine-vers-sembat", "Route de la Reine à Marcel Sembat (arrêt Gallieni)", "vers Marcel Sembat", "Centre-ville", "traversée", "25542", "28129", "18717"),
    ("gallieni-reine-vers-reine", "Route de la Reine à Marcel Sembat (arrêt Gallieni)", "vers Route de la Reine", "Centre-ville", "traversée", "24034", "28130", "18716"),
    ("ouest-vers-pont-sevres", "Rhin et Danube à Pont de Sèvres (arrêt Stade)", "vers Pont de Sèvres", "Stade - Maréchal Juin", "traversée", "427233", "493966", "25974"),
    ("ouest-vers-rhin-danube", "Rhin et Danube à Pont de Sèvres (arrêt Stade)", "vers Rhin et Danube", "Stade - Maréchal Juin", "traversée", "25976", "427234", "25977"),
    ("nord-vers-molitor", "Rhin et Danube à Porte Molitor (arrêt Jean Jaurès)", "vers Porte Molitor", "Boulogne nord", "traversée", "25421", "37127", "25422"),
    ("nord-vers-rhin-danube", "Rhin et Danube à Porte Molitor (arrêt Jean Jaurès)", "vers Rhin et Danube", "Boulogne nord", "traversée", "39564", "37129", "25424"),
    ("silly-vers-kermen", "Rhin et Danube à Yves Kermen (arrêt Silly - Gallieni)", "vers Yves Kermen", "Silly - Gallieni", "traversée", "427194", "427201", "427195"),
    ("silly-vers-rhin-danube", "Rhin et Danube à Yves Kermen (arrêt Silly - Gallieni)", "vers Rhin et Danube", "Silly - Gallieni", "traversée", "427202", "24901", "427196"),
    ("guesde-vers-sembat", "Parc de Billancourt à Marcel Sembat", "vers Marcel Sembat", "Billancourt", "traversée", "495016", "41286", "463527"),
    ("guesde-vers-parc", "Parc de Billancourt à Marcel Sembat", "vers Parc de Billancourt", "Billancourt", "traversée", "488349", "495022", "462764"),
    ("point-du-jour-vers-issy", "Marcel Sembat à Quai du Point du Jour (arrêt Danjou)", "vers le quai et Issy", "Point du Jour", "traversée", "40608", "7839", "28750"),
    ("point-du-jour-vers-sembat", "Marcel Sembat à Quai du Point du Jour (arrêt Danjou)", "vers Marcel Sembat", "Point du Jour", "traversée", "460597", "7832", "24042"),
    ("seine-vers-paris", "Pont de Billancourt à Porte de Saint-Cloud (arrêt Rue de Seine)", "vers Porte de Saint-Cloud", "Point du Jour", "traversée", "20469", "23784", "40817"),
    ("seine-vers-pont-billancourt", "Pont de Billancourt à Porte de Saint-Cloud (arrêt Rue de Seine)", "vers Pont de Billancourt", "Point du Jour", "traversée", "427768", "7831", "29012"),
]


def sec(t):
    h, m, s = t.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


def metres(a, b):
    return math.hypot((a[1] - b[1]) * math.cos(math.radians(48.84)) * 111320, (a[0] - b[0]) * 110540)


def encode(pts):
    res, pa, pb = "", 0, 0
    for a, b in pts:
        a, b = round(a * 1e5), round(b * 1e5)
        for d in (a - pa, b - pb):
            d = ~(d << 1) if d < 0 else d << 1
            while d >= 0x20:
                res += chr((0x20 | (d & 0x1F)) + 63)
                d >>= 5
            res += chr(d + 63)
        pa, pb = a, b
    return res


def trouver(arrets, departs, arrivees, via):
    """Position (départ, arrivée) de l'axe dans la suite d'arrêts d'une course, ou None."""
    for i, a in enumerate(arrets):
        if a in departs:
            for j in range(i + 1, len(arrets)):
                if arrets[j] in arrivees:
                    return (i, j) if not via or via & set(arrets[i:j + 1]) else None
    return None


def main():
    z = zipfile.ZipFile(sys.argv[1])

    def lire(nom):
        return csv.DictReader(io.TextIOWrapper(z.open(nom), "utf-8-sig"))

    with open(os.path.join(ICI, "arrets_boulogne.json"), encoding="utf-8") as f:
        lignes = {l for a in json.load(f).values() for l in a["lignes"]}
    trips = {t["trip_id"]: t for t in lire("trips.txt") if t["route_id"].split(":")[-1] in lignes}
    suites = collections.defaultdict(list)
    f = csv.reader(io.TextIOWrapper(z.open("stop_times.txt"), "utf-8-sig"))
    t0 = next(f)
    it, ih, ia, iq = (t0.index(x) for x in ("trip_id", "departure_time", "stop_id", "stop_sequence"))
    for x in f:
        if x[it] in trips:
            suites[x[it]].append((int(x[iq]), x[ia].split(":")[-1], sec(x[ih])))
    # jours de circulation de chaque service, sur les 28 prochains jours
    auj = dt.date.today()
    dates = [auj + dt.timedelta(days=k) for k in range(28)]
    sert = collections.defaultdict(set)
    for c in lire("calendar.txt"):
        for d in dates:
            if c[JOURS[d.weekday()]] == "1" and c["start_date"] <= d.strftime("%Y%m%d") <= c["end_date"]:
                sert[c["service_id"]].add(d)
    for c in lire("calendar_dates.txt"):
        d = dt.datetime.strptime(c["date"], "%Y%m%d").date()
        if d in dates:
            (sert[c["service_id"]].add if c["exception_type"] == "1" else sert[c["service_id"]].discard)(d)
    pos = {s["stop_id"].split(":")[-1]: (float(s["stop_lat"]), float(s["stop_lon"]), s["stop_name"]) for s in lire("stops.txt")}

    numeros = {x["route_id"]: x["route_short_name"] for x in lire("routes.txt")}

    axes, mesures, voulues = [], {}, {}
    for ident, nom, sens, quartier, typ, dep, arr, via in AXES:
        dep, arr, via = set(dep.split()), set(arr.split()), set(via.split())
        cumul, traces, lig = collections.defaultdict(list), collections.Counter(), collections.defaultdict(collections.Counter)
        for tid, suite in suites.items():
            suite.sort()
            ids = [a for _, a, _ in suite]
            r = trouver(ids, dep, arr, via)
            if not r:
                continue
            i, j = r
            lig[numeros[trips[tid]["route_id"]]][tuple(ids[i:j + 1])] += 1
            h, d = suite[i][2], suite[j][2] - suite[i][2]
            jours = sert.get(trips[tid]["service_id"], ())
            traces[trips[tid].get("shape_id"), ids[i], ids[j]] += len(jours)
            for jour in jours:
                cumul[(jour.weekday() + h // 86400) % 7, h // 3600 % 24].append(d)
        if not cumul:
            print("! aucun bus :", ident)
            continue
        moy = {k: sum(v) / len(v) for k, v in cumul.items() if len(v) >= 4}
        shape, a, b = traces.most_common(1)[0][0]
        voulues[shape] = None
        axes.append({"id": ident, "nom": nom, "sens": sens, "quartier": quartier, "type": typ, "departs": sorted(dep), "arrivees": sorted(arr),
                     "via": sorted(via), "suites": {n: list(c.most_common(1)[0][0]) for n, c in lig.items()}, "_moy": moy, "_s": (shape, a, b)})
    pts = collections.defaultdict(list)
    for p in lire("shapes.txt"):
        if p["shape_id"] in voulues:
            pts[p["shape_id"]].append((int(p["shape_pt_sequence"]), float(p["shape_pt_lat"]), float(p["shape_pt_lon"])))
    troncons = {}
    for x in axes:
        shape, a, b = x.pop("_s")
        tr = [(la, lo) for _, la, lo in sorted(pts[shape])]
        i = min(range(len(tr)), key=lambda k: metres(tr[k], pos[a]))
        j = min(range(i, len(tr)), key=lambda k: metres(tr[k], pos[b]))
        tr = tr[i:j + 1] if j > i else [pos[a][:2], pos[b][:2]]
        x["longueur_m"] = round(sum(metres(p, q) for p, q in zip(tr, tr[1:])))
        x["polyline"] = encode(tr)
        x["origine"], x["destination"] = ({"lat": round(p[0], 6), "lng": round(p[1], 6)} for p in (tr[0], tr[-1]))
        troncons[x["id"]] = {k: x[k] for k in ("nom", "sens", "quartier", "type", "origine", "destination", "polyline")}
        # Temps « circulation calme » : les 20 % de créneaux les plus rapides entre 6h et 22h (arrêts compris),
        # sans descendre sous 22 km/h de moyenne, car les horaires sont arrondis à la minute.
        moy = x.pop("_moy")
        jour = sorted(m for (j, h), m in moy.items() if 6 <= h <= 22)
        vide = max(jour[len(jour) // 5], x["longueur_m"] / 22 * 3.6)
        x["duree_a_vide_s"] = round(vide)
        for (j, h), m in moy.items():
            ratio = max(m / vide, 1)
            mesures[f"{x['id']}|{j}|{h}"] = {"duree_s": round(m), "duree_a_vide_s": round(min(vide, m)), "ratio": round(ratio, 3),
                                             "niveau": niveau(ratio), "vitesse_kmh": round(x["longueur_m"] / m * 3.6, 1)}
    ids = {s for x in axes for c in ("departs", "arrivees", "via") for s in x[c]}
    with open(os.path.join(ICI, "axes_bus.json"), "w", encoding="utf-8") as f:
        json.dump({"arrets": {s: pos[s][2] for s in sorted(ids)}, "axes": axes}, f, ensure_ascii=False, indent=1)
    with open(os.path.join(ICI, "..", "site", "data", "trafic_boulogne.json"), "w", encoding="utf-8") as f:
        json.dump({"source": "Horaires des bus, Île-de-France Mobilités", "genere_le": auj.isoformat(), "troncons": troncons, "mesures": mesures}, f, ensure_ascii=False)
    for x in axes:
        r = [m["ratio"] for k, m in mesures.items() if k.split("|")[0] == x["id"]]
        print(f"{x['id']:36} {x['longueur_m']:5} m  à vide {x['duree_a_vide_s']:4} s  pire x{max(r):.2f}  {len(r)} créneaux")


if __name__ == "__main__":
    main()
