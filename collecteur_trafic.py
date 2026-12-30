#!/usr/bin/env python3
"""
Collecteur de trafic Boulogne-Billancourt (Google Routes API).

Deux modes :

  profil   Construit le "trafic type" de chaque tronçon pour chaque jour de la
           semaine et chaque heure. Google ne donne pas le trafic passé : on lui
           demande un trajet à un départ FUTUR, et sa prévision est calculée à
           partir de l'historique du trafic à ce jour et cette heure-là.
           C'est exactement ce que montre la vue "trafic habituel" de Google Maps.

  releve   Mesure le trafic RÉEL maintenant et l'ajoute à historique_reel.csv.
           Lancé toutes les 15 min (cron / launchd), il construit au fil des jours
           votre propre historique réel, heure par heure.

Aucune dépendance : Python 3.9+ uniquement.

Exemples :
  export GOOGLE_MAPS_API_KEY="votre_cle"
  python3 collecteur_trafic.py profil --dry-run              # estime le nombre d'appels
  python3 collecteur_trafic.py profil --heures 7-10,16-20    # heures de pointe seulement
  python3 collecteur_trafic.py profil                         # 6h-22h, 7 jours
  python3 collecteur_trafic.py releve                         # une mesure maintenant
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

ICI = os.path.dirname(os.path.abspath(__file__))
PARIS = ZoneInfo("Europe/Paris")
URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
CHAMPS = ",".join([
    "routes.duration",
    "routes.staticDuration",
    "routes.distanceMeters",
    "routes.polyline.encodedPolyline",
    "routes.travelAdvisory.speedReadingIntervals",
])
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


def niveau(ratio):
    """Niveau de congestion à partir du rapport durée avec trafic / durée à vide."""
    if ratio < 1.15:
        return "fluide"
    if ratio < 1.4:
        return "dense"
    if ratio < 1.8:
        return "chargé"
    return "bouché"


def secondes(txt):
    return float(str(txt).rstrip("s") or 0)


DETAIL = False  # --detail : traffic on polyline (tarif Enterprise, 1 000 appels gratuits/mois)


def appel(cle, seg, depart_utc=None, modele="BEST_GUESS", essais=4):
    corps = {
        "origin": {"location": {"latLng": {"latitude": seg["origine"]["lat"], "longitude": seg["origine"]["lng"]}}},
        "destination": {"location": {"latLng": {"latitude": seg["destination"]["lat"], "longitude": seg["destination"]["lng"]}}},
        "travelMode": "DRIVE",
        "routingPreference": "TRAFFIC_AWARE_OPTIMAL",
        "polylineQuality": "HIGH_QUALITY",
        "languageCode": "fr-FR",
        "units": "METRIC",
    }
    if DETAIL:
        corps["extraComputations"] = ["TRAFFIC_ON_POLYLINE"]
    champs = CHAMPS if DETAIL else CHAMPS.replace(",routes.travelAdvisory.speedReadingIntervals", "")
    if depart_utc is not None:
        corps["departureTime"] = depart_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        corps["trafficModel"] = modele
    req = urllib.request.Request(
        URL,
        data=json.dumps(corps).encode(),
        headers={"Content-Type": "application/json", "X-Goog-Api-Key": cle, "X-Goog-FieldMask": champs},
        method="POST",
    )
    for i in range(essais):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read())
            route = (data.get("routes") or [None])[0]
            if not route:
                raise RuntimeError("aucun itinéraire renvoyé")
            return route
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")
            if e.code in (429, 500, 503) and i < essais - 1:
                time.sleep(2 ** i)
                continue
            raise RuntimeError(f"HTTP {e.code} : {msg[:300]}")
        except urllib.error.URLError:
            if i < essais - 1:
                time.sleep(2 ** i)
                continue
            raise


def mesure(seg, route):
    duree = secondes(route.get("duration", "0s"))
    vide = secondes(route.get("staticDuration", "0s")) or duree or 1
    dist = route.get("distanceMeters", 0)
    ratio = duree / vide if vide else 1
    intervalles = (route.get("travelAdvisory") or {}).get("speedReadingIntervals") or []
    pts = {"NORMAL": 0, "SLOW": 0, "TRAFFIC_JAM": 0}
    for it in intervalles:
        n = it.get("endPolylinePointIndex", 0) - it.get("startPolylinePointIndex", 0)
        pts[it.get("speed", "NORMAL")] = pts.get(it.get("speed", "NORMAL"), 0) + max(n, 0)
    total = sum(pts.values()) or 1
    code = {"NORMAL": 0, "SLOW": 1, "TRAFFIC_JAM": 2}
    iv = [[it.get("startPolylinePointIndex", 0), it.get("endPolylinePointIndex", 0), code.get(it.get("speed", "NORMAL"), 0)]
          for it in intervalles if it.get("speed", "NORMAL") != "NORMAL"]
    return {
        "iv": iv,
        "pl": (route.get("polyline") or {}).get("encodedPolyline"),
        "duree_s": round(duree),
        "duree_a_vide_s": round(vide),
        "distance_m": dist,
        "ratio": round(ratio, 3),
        "niveau": niveau(ratio),
        "vitesse_kmh": round(dist / duree * 3.6, 1) if duree else None,
        "part_lent": round(pts["SLOW"] / total, 2),
        "part_bouchon": round(pts["TRAFFIC_JAM"] / total, 2),
    }


def heures_depuis(txt):
    res = []
    for part in txt.split(","):
        if "-" in part:
            a, b = part.split("-")
            res += list(range(int(a), int(b) + 1))
        elif part.strip():
            res.append(int(part))
    return sorted(set(h for h in res if 0 <= h <= 23))


def prochain_depart(jour, heure, apres):
    """Prochaine date (heure de Paris) au jour/heure voulus, au moins 1 jour après `apres`."""
    base = (apres + dt.timedelta(days=1)).date()
    for k in range(8):
        d = base + dt.timedelta(days=k)
        if d.weekday() == jour:
            return dt.datetime(d.year, d.month, d.day, heure, 0, tzinfo=PARIS)
    raise ValueError


def charger_axes(chemin):
    with open(chemin, encoding="utf-8") as f:
        data = json.load(f)
    return data["troncons"] if isinstance(data, dict) else data


def cmd_profil(a, cle):
    axes = charger_axes(a.axes)
    axes = filtrer(axes, a.troncons)
    heures = heures_depuis(a.heures)
    jours = [JOURS.index(j) for j in a.jours.split(",")] if a.jours else list(range(7))
    total = len(axes) * len(jours) * len(heures)
    print(f"{len(axes)} tronçons × {len(jours)} jours × {len(heures)} heures = {total} appels Google")
    gratuit, prix = (1000, 15) if DETAIL else (5000, 10)
    print(f"Gratuit jusqu'à {gratuit} appels/mois, puis ~{prix} $ les 1 000 → coût estimé ~{max(0, total - gratuit) * prix / 1000:.0f} $")
    if a.dry_run:
        return
    if total > a.max_appels:
        sys.exit(f"Plus de {a.max_appels} appels : réduisez --heures/--jours ou relevez --max-appels.")

    sortie = a.sortie
    resultat = {"genere_le": None, "source": "Google Routes API (trafic prévu = historique typique)", "troncons": {}, "mesures": {}}
    if os.path.exists(sortie):  # reprise : on garde ce qui est déjà collecté
        with open(sortie, encoding="utf-8") as f:
            resultat = json.load(f)
    maintenant = dt.datetime.now(PARIS)
    n = 0
    alertes = set()
    for seg in axes:
        resultat["troncons"].setdefault(seg["id"], {k: seg.get(k) for k in ("nom", "sens", "quartier", "type", "origine", "destination")})
        for j in jours:
            for h in heures:
                n += 1
                cle_m = f"{seg['id']}|{j}|{h}"
                if cle_m in resultat["mesures"] and not a.forcer:
                    continue
                depart = prochain_depart(j, h, maintenant)
                try:
                    route = appel(cle, seg, depart.astimezone(dt.timezone.utc), a.modele)
                except Exception as e:
                    print(f"  ! {seg['id']} {JOURS[j]} {h}h : {e}")
                    continue
                m = mesure(seg, route)
                prevu = seg.get("longueur_m_estimee") or 0
                if prevu and m["distance_m"] > 1.8 * prevu and seg["id"] not in alertes:
                    alertes.add(seg["id"])
                    print(f"  ⚠ {seg['id']} : Google fait {m['distance_m']} m au lieu de ~{prevu} m → vérifier ses points dans axes_boulogne.json")
                base = resultat["troncons"][seg["id"]]
                if not base.get("polyline"):
                    base["polyline"] = m["pl"]
                if m["pl"] == base["polyline"]:
                    m.pop("pl")
                if not m["iv"]:
                    m.pop("iv")
                resultat["mesures"][cle_m] = m
                print(f"  [{n}/{total}] {seg['nom']} ({seg.get('sens','')}) {JOURS[j]} {h}h → {m['niveau']} x{m['ratio']}")
                if n % 25 == 0:
                    ecrire(resultat, sortie)
                time.sleep(a.pause)
    resultat["genere_le"] = maintenant.isoformat(timespec="minutes")
    ecrire(resultat, sortie)
    exporter_csv(resultat, os.path.splitext(sortie)[0] + ".csv")
    print(f"OK → {sortie} et {os.path.splitext(sortie)[0]}.csv")


def ecrire(resultat, sortie):
    tmp = sortie + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(resultat, f, ensure_ascii=False)
    os.replace(tmp, sortie)


def exporter_csv(resultat, chemin):
    """Table à plat, prête pour Excel ou comme fichier de connaissance d'un agent Copilot."""
    cols = ["troncon_id", "rue", "sens", "quartier", "jour", "heure", "duree_s", "duree_a_vide_s",
            "ratio_congestion", "niveau", "vitesse_kmh", "part_lent", "part_bouchon", "distance_m"]
    with open(chemin, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(cols)
        for k, m in sorted(resultat["mesures"].items(), key=lambda kv: (kv[0].split("|")[0], int(kv[0].split("|")[1]), int(kv[0].split("|")[2]))):
            sid, j, h = k.split("|")
            t = resultat["troncons"].get(sid, {})
            w.writerow([sid, t.get("nom"), t.get("sens"), t.get("quartier"), JOURS[int(j)], f"{int(h):02d}:00",
                        m["duree_s"], m["duree_a_vide_s"], str(m["ratio"]).replace(".", ","), m["niveau"],
                        str(m["vitesse_kmh"]).replace(".", ","), str(m["part_lent"]).replace(".", ","),
                        str(m["part_bouchon"]).replace(".", ","), m["distance_m"]])


GRANDS_AXES = ["reine-ouest-vers-pont-st-cloud", "reine-ouest-vers-centre", "vaillant-vers-paris", "vaillant-vers-marcel-sembat",
               "leclerc-vers-pont-sevres", "leclerc-vers-marcel-sembat", "jaures-nord-vers-eglise", "jaures-nord-vers-reine",
               "jaures-centre-vers-sembat", "jaures-centre-vers-reine", "pont-st-cloud-vers-st-cloud", "pont-st-cloud-vers-boulogne",
               "pont-sevres-vers-sevres", "pont-sevres-vers-boulogne", "le-gallo-vers-pont-st-cloud"]


def filtrer(axes, txt):
    if not txt:
        return axes
    voulus = set(GRANDS_AXES) if txt == "grands-axes" else set(txt.split(","))
    return [s for s in axes if s["id"] in voulus]


def cmd_releve(a, cle):
    if a.plage:
        h = dt.datetime.now(PARIS).hour
        if h not in heures_depuis(a.plage):
            print(f"{h}h à Paris : hors de la plage {a.plage}, pas de relevé.")
            return
    axes = filtrer(charger_axes(a.axes), a.troncons)
    chemin = a.historique
    neuf = not os.path.exists(chemin)
    maintenant = dt.datetime.now(PARIS)
    releve = {}
    with open(chemin, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        if neuf:
            w.writerow(["horodatage", "jour", "heure", "troncon_id", "rue", "sens", "duree_s", "duree_a_vide_s",
                        "ratio_congestion", "niveau", "vitesse_kmh"])
        for seg in axes:
            try:
                m = mesure(seg, appel(cle, seg))
                releve[seg["id"]] = {k: m[k] for k in ("ratio", "duree_s", "duree_a_vide_s", "vitesse_kmh", "iv", "pl") if m.get(k)}
            except Exception as e:
                print(f"  ! {seg['id']} : {e}")
                continue
            w.writerow([maintenant.isoformat(timespec="minutes"), JOURS[maintenant.weekday()], maintenant.strftime("%H:%M"),
                        seg["id"], seg["nom"], seg.get("sens"), m["duree_s"], m["duree_a_vide_s"],
                        str(m["ratio"]).replace(".", ","), m["niveau"], str(m["vitesse_kmh"]).replace(".", ",")])
            print(f"  {seg['nom']} ({seg.get('sens','')}) → {m['niveau']} x{m['ratio']}")
            time.sleep(a.pause)
    if not releve:
        sys.exit("Aucune mesure obtenue : l'archive n'est pas modifiée. Vérifiez la clé Google et la Routes API.")
    # archive par jour (site/data/archive/AAAA-MM-JJ.json) + dernier relevé (site/data/dernier.json)
    dossier = os.path.join(os.path.dirname(os.path.abspath(chemin)), "archive")
    os.makedirs(dossier, exist_ok=True)
    jour = maintenant.strftime("%Y-%m-%d")
    fj = os.path.join(dossier, jour + ".json")
    arch = {"date": jour, "releves": {}}
    if os.path.exists(fj):
        with open(fj, encoding="utf-8") as f:
            arch = json.load(f)
    arch["releves"][maintenant.strftime("%H:%M")] = releve
    ecrire(arch, fj)
    fi = os.path.join(dossier, "index.json")
    idx = {"jours": []}
    if os.path.exists(fi):
        with open(fi, encoding="utf-8") as f:
            idx = json.load(f)
    idx["jours"] = sorted(set(idx["jours"]) | {jour})
    idx["dernier"] = maintenant.isoformat(timespec="minutes")
    idx["troncons"] = {seg["id"]: {k: seg.get(k) for k in ("nom", "sens", "quartier", "type", "origine", "destination")} for seg in axes}
    ecrire(idx, fi)
    ecrire({"heure": maintenant.isoformat(timespec="minutes"), "mesures": releve}, os.path.join(os.path.dirname(os.path.abspath(chemin)), "dernier.json"))
    print(f"OK → {len(releve)} tronçons ajoutés à {chemin} et {fj}")


def exporter_bot(data, maintenant=None):
    """Fichiers légers lus par le bot Copilot (site/data/bot) : hier.json, aujourdhui.json et jours/AAAA-MM-JJ.json.
    Aucun appel Google : tout vient de l'archive des vrais relevés."""
    maintenant = maintenant or dt.datetime.now(PARIS)
    arch, bot = os.path.join(data, "archive"), os.path.join(data, "bot")
    os.makedirs(os.path.join(bot, "jours"), exist_ok=True)
    troncons = {}
    if os.path.exists(os.path.join(arch, "index.json")):
        with open(os.path.join(arch, "index.json"), encoding="utf-8") as f:
            troncons = json.load(f).get("troncons", {})

    contextes = {}
    if os.path.exists(os.path.join(data, "contexte.json")):
        with open(os.path.join(data, "contexte.json"), encoding="utf-8") as f:
            contextes = json.load(f)

    def contexte(date):
        """Météo, vacances, jour férié et travaux du jour, en phrases."""
        c, d = contextes.get("jours", {}).get(date.isoformat(), {}), date.isoformat()
        l = [f"Jour férié : {c['ferie']}." if c.get("ferie") else "", f"{c['vacances']}." if c.get("vacances") else ""]
        if c.get("pluie_mm") is not None:
            l.append(f"Pluie : {c['pluie_mm']} mm" + (", surtout à " + ", ".join(f"{h}h" for h in c["pluie_heures"]) if c.get("pluie_heures") else "") + ".")
        if c.get("temp_min") is not None:
            l.append(f"Températures de {round(c['temp_min'])} à {round(c['temp_max'])} °C.")
        l += [f"Travaux {t['lieu']} : {t['detail']}{'. ' + t['effet'] if t.get('effet') else ''}, du {t['debut']} au {t['fin']}."
              for t in contextes.get("travaux", []) if t["debut"] <= d and (not t.get("fin") or d <= t["fin"])]
        return [x for x in l if x]

    def resume(date):
        releves = {}
        chemin = os.path.join(arch, date.isoformat() + ".json")
        if os.path.exists(chemin):
            with open(chemin, encoding="utf-8") as f:
                releves = json.load(f)["releves"]
        axes = {}
        for heure, mesures in sorted(releves.items()):
            for sid, m in mesures.items():
                t = troncons.get(sid, {})
                axe = axes.setdefault(sid, {"rue": t.get("nom", sid), "sens": t.get("sens"), "quartier": t.get("quartier"), "mesures": [], "releves": []})
                axe["releves"].append((m["ratio"], heure))
                perdues = max(m["duree_s"] - m["duree_a_vide_s"], 0) / 60
                axe["mesures"].append(f"{heure} : {m['duree_s'] / 60:.1f} min de trajet, {perdues:.1f} min perdues, {niveau(m['ratio'])}, "
                                      f"{m.get('vitesse_kmh')} km/h, {m.get('n', '?')} bus")
        for axe in axes.values():
            r = axe.pop("releves")
            axe["pire_heure"], axe["meilleure_heure"] = max(r)[1], min(r)[1]
        bref = []
        if releves:
            moyennes = {h: sum(m["ratio"] for m in x.values()) / len(x) for h, x in releves.items() if "07:00" <= h <= "21:00"} or {h: 1 for h in releves}
            pire = max(moyennes, key=moyennes.get)
            top = sorted(((sum(x[s]["ratio"] for x in releves.values() if s in x) / sum(s in x for x in releves.values()), s) for s in axes), reverse=True)[:3]
            bref = [f"Heure la plus chargée dans la ville : {pire}, trajets {round((moyennes[pire] - 1) * 100)} % plus longs que quand ça roule bien.",
                    "Axes les plus ralentis sur la journée : " + ", ".join(f"{axes[s]['rue']} {axes[s]['sens']}" for _, s in top) + "."]
        return {
            "date": date.isoformat(), "jour": JOURS[date.weekday()], "disponible": bool(axes),
            "message": "Temps mesurés avec les bus, heure de Paris. Source : Île-de-France Mobilités, Licence Mobilités." if axes else "Aucun relevé pour cette date.",
            "en_bref": bref, "contexte": contexte(date), "heures_relevees": sorted(releves), "axes": list(axes.values()),
        }

    auj = maintenant.date()
    ecrire(resume(auj), os.path.join(bot, "aujourdhui.json"))
    ecrire(resume(auj - dt.timedelta(days=1)), os.path.join(bot, "hier.json"))
    if os.path.isdir(arch):
        for nom in os.listdir(arch):
            if nom[:4].isdigit():
                ecrire(resume(dt.date.fromisoformat(nom[:10])), os.path.join(bot, "jours", nom))
    exporter_habituel(data, bot)
    print(f"OK → données du bot dans {bot}")


def exporter_habituel(data, bot):
    """habituel/lundi.json … dimanche.json : temps habituel par axe et par heure, pour comparer."""
    chemin = os.path.join(data, "trafic_boulogne.json")
    if not os.path.exists(chemin):
        return
    with open(chemin, encoding="utf-8") as f:
        d = json.load(f)
    os.makedirs(os.path.join(bot, "habituel"), exist_ok=True)
    for j, jour in enumerate(JOURS):
        axes = []
        for sid, t in d["troncons"].items():
            heures = [f"{h:02d}:00 : {m['duree_s'] / 60:.1f} min, {niveau(m['ratio'])}"
                      for h in range(24) if (m := d["mesures"].get(f"{sid}|{j}|{h}"))]
            if heures:
                axes.append({"rue": t["nom"], "sens": t["sens"], "quartier": t["quartier"], "heures": heures})
        ecrire({"jour": jour, "message": "Temps habituel d'après les horaires des bus, arrondi à la minute.", "axes": axes},
               os.path.join(bot, "habituel", jour + ".json"))


def lire_cle():
    """Clé Google : variable GOOGLE_MAPS_API_KEY, sinon fichier cle_google.txt à côté du script."""
    cle = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()
    f = os.path.join(ICI, "cle_google.txt")
    if not cle and os.path.exists(f):
        with open(f, encoding="utf-8") as fh:
            cle = fh.read().strip()
    return cle


def main():
    p = argparse.ArgumentParser(description="Collecteur de trafic Boulogne-Billancourt (Google Routes API)")
    p.add_argument("mode", choices=["profil", "releve", "bot"],
                   help="bot : prépare les fichiers lus par le bot Copilot (aucun appel Google)")
    p.add_argument("--axes", default=os.path.join(ICI, "axes_boulogne.json"))
    p.add_argument("--sortie", default=os.path.join(ICI, "site", "data", "trafic_boulogne.json"))
    p.add_argument("--historique", default=os.path.join(ICI, "site", "data", "historique_reel.csv"))
    p.add_argument("--heures", default="6-22", help="ex. 7-10,16-20 (heure de Paris)")
    p.add_argument("--jours", default="", help="ex. lundi,vendredi (défaut : les 7)")
    p.add_argument("--troncons", default="", help="ids séparés par des virgules, ou grands-axes (défaut : tous)")
    p.add_argument("--modele", default="BEST_GUESS", choices=["BEST_GUESS", "PESSIMISTIC", "OPTIMISTIC"])
    p.add_argument("--max-appels", type=int, default=5000)
    p.add_argument("--pause", type=float, default=0.15)
    p.add_argument("--forcer", action="store_true", help="recollecter même ce qui existe déjà")
    p.add_argument("--plage", default="", help="releve : heures de Paris où mesurer, ex. 7-22 (défaut : toujours)")
    p.add_argument("--detail", action="store_true", help="découpe lent/bouchon le long de la rue (plus cher)")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    global DETAIL
    DETAIL = a.detail
    if a.mode == "bot":
        exporter_bot(os.path.dirname(os.path.abspath(a.historique)))
        return
    cle = lire_cle()
    if not cle and not a.dry_run:
        sys.exit("Collez votre clé Google dans cle_google.txt (voir LISEZMOI.md).")
    (cmd_profil if a.mode == "profil" else cmd_releve)(a, cle)


if __name__ == "__main__":
    main()
