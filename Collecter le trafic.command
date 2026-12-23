#!/bin/bash
# Double-cliquez pour collecter le trafic habituel (6h-22h, 7 jours) avec votre clé de cle_google.txt
cd "$(dirname "$0")" || exit 1
python3 collecteur_trafic.py profil --dry-run
read -p "Lancer la collecte ? (o/n) " r
[ "$r" = "o" ] && python3 collecteur_trafic.py profil
read -p "Terminé. Appuyez sur Entrée pour fermer."
