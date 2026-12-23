#!/usr/bin/env python3
"""Sonde : enregistre quelques photos des passages de bus à Boulogne-Billancourt (API PRIM, Île-de-France Mobilités).
Sert à voir si les données permettent de mesurer le temps de trajet des bus entre deux arrêts.
Fait 4 appels à l'API globale, à une minute d'intervalle (quota gratuit : 1 000 par jour).
Données sous Licence Mobilités, source Île-de-France Mobilités."""
import datetime as dt
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.request

ICI = os.path.dirname(os.path.abspath(__file__))
URL = "https://prim.iledefrance-mobilites.fr/marketplace/estimated-timetable?LineRef=ALL"


def appel(cle):
    req = urllib.request.Request(URL, headers={"apikey": cle, "Accept": "application/json", "Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            brut = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                brut = gzip.decompress(brut)
            return json.loads(brut)
    except urllib.error.HTTPError as e:
        sys.exit(f"L'API a répondu {e.code} : {e.read()[:300].decode(errors='replace')}")


def ref(x):
    return (x or {}).get("value", "") if isinstance(x, dict) else (x or "")


def courses_boulogne(rep, arrets):
    """Courses (un bus sur une ligne) qui passent par au moins un arrêt de Boulogne."""
    gardees = []
    for liv in rep["Siri"]["ServiceDelivery"].get("EstimatedTimetableDelivery", []):
        for cadre in liv.get("EstimatedJourneyVersionFrame", []):
            for c in cadre.get("EstimatedVehicleJourney", []):
                appels = (c.get("EstimatedCalls") or {}).get("EstimatedCall", [])
                if any(ref(a.get("StopPointRef")).rstrip(":").split(":")[-1] in arrets for a in appels):
                    gardees.append(c)
    return gardees


def main():
    cle = os.environ.get("PRIM_API_KEY", "").strip()
    if not cle:
        sys.exit("Ajoutez le secret GitHub PRIM_API_KEY (jeton du portail PRIM).")
    with open(os.path.join(ICI, "arrets_boulogne.json"), encoding="utf-8") as f:
        arrets = json.load(f)
    photos = []
    for i in range(4):
        if i:
            time.sleep(60)
        c = courses_boulogne(appel(cle), arrets)
        photos.append({"heure": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "courses": c})
        print(f"photo {i + 1} : {len(c)} courses de bus à Boulogne")
    with open(os.path.join(ICI, "echantillon.json"), "w", encoding="utf-8") as f:
        json.dump(photos, f, ensure_ascii=False)


if __name__ == "__main__":
    main()
