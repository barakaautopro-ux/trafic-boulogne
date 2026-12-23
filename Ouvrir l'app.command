#!/bin/bash
# Double-cliquez ce fichier pour ouvrir l'app sur votre Mac (http://localhost:8765)
cd "$(dirname "$0")/site" || exit 1
( sleep 1; open "http://localhost:8765/" ) &
echo "App ouverte sur http://localhost:8765 — fermez cette fenêtre pour l'arrêter."
python3 -m http.server 8765
