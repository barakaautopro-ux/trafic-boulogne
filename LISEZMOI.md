# Trafic de Boulogne-Billancourt, heure par heure

L'app montre le trafic de Boulogne : hier (J-1), les jours passés par demi-heure, la dernière heure mesurée et un jour habituel. Trois vues : 32 grands axes, 32 rues portion par portion, et les voitures comptées aux portes de Paris sur 13 mois. Le bot Copilot répond aux questions à partir des mêmes mesures. Tout est gratuit, sauf la publication du bot (voir plus bas).

## Comment c'est mesuré
- Le robot suit les bus grâce aux données ouvertes d'Île-de-France Mobilités. Le temps mis par un bus d'un bout à l'autre d'un axe montre si la rue est chargée.
- Un bus seul varie beaucoup (feux, montées). Chaque valeur part donc de la tendance de toute la ville à ce moment, corrigée par les bus passés dans la rue dans la demi-heure autour. Plus il y a de bus, plus la rue compte. L'ordre de grandeur de l'erreur passe d'environ 12 % à 3 à 5 %. Contrôle : la courbe de la journée suit celle des capteurs de voitures de Paris (corrélation 0,98 le 28 décembre 2026 et 0,93 le 29).
- Le temps « quand ça roule bien » correspond aux 10 % de moments les plus rapides mesurés entre 7h et 22h, arrêts compris. « Habituel » vient des horaires officiels des bus.
- Les voitures aux portes viennent des capteurs de la Ville de Paris, publiés avec un jour de retard au moins. Quatre valeurs impossibles (plus de 5 500 voitures par heure sur un seul capteur) ont été retirées.
- La météo vient d'Open-Meteo, les travaux de Grand Paris Seine Ouest et du département.
- Niveaux : fluide jusqu'à 15 % de temps en plus, ralenti jusqu'à 40 %, chargé jusqu'à 80 %, bouché au-delà.
- On ne peut pas faire la même chose avec Google Maps ou TomTom : leurs conditions interdisent de conserver leurs mesures.

## Mise en route
1. Secret `PRIM_API_KEY` : jeton du portail PRIM, dans Settings → Secrets and variables → Actions.
2. Rendez le dépôt public : Settings → General → Danger Zone → Change visibility. Le robot démarre alors tout seul. Les secrets restent cachés.
3. Settings → Pages → Source : **GitHub Actions**.
4. L'app s'affiche sur https://barakaautopro-ux.github.io/trafic-boulogne/. Envoyez ce lien à qui vous voulez.

Le robot (`.github/workflows/trafic-bus.yml`) mesure de 6h30 à 22h30 et met l'app à jour toutes les heures, avec environ 930 appels par jour sur les 1 000 gratuits. Pour une mesure à la main : Actions → « Trafic par les bus » → Run workflow.
GitHub suspend les robots d'un dépôt public après 60 jours sans activité. Si cela arrive, un bouton permet de le relancer dans l'onglet Actions.

## Bot Microsoft Copilot
1. Dans [Copilot Studio](https://copilotstudio.microsoft.com), créez un agent et collez `copilot/instructions_agent.md` dans ses instructions. Il faut un compte Microsoft professionnel ou scolaire.
2. Outils → Ajouter un outil → API REST → importez `copilot/trafic_boulogne_connector.json`. Authentification : « Aucune ».
3. Testez avec « Comment roulait la route de la Reine hier à 18 h ? ».

L'essai gratuit de Copilot Studio permet de tester le bot, pas de le publier. L'ouvrir à des utilisateurs demande un abonnement ou le paiement à l'usage.

## Limites
- On mesure des bus, pas des voitures. Dans un couloir de bus, les voitures peuvent rouler moins bien.
- Le temps réel de la RATP donne le rang d'un bus à chaque arrêt, pas son identité. Le programme suit donc les bus d'arrêt en arrêt. Un bouchon extrême (plus de 3 fois le temps normal) peut être sous-estimé sur une ligne très fréquente.
- Vers Paris depuis le pont de Billancourt et vers Issy depuis Marcel Sembat, l'arrêt final n'est pas dans les données : le temps est mesuré jusqu'à l'arrêt d'avant, puis prolongé.
- Une mesure faite sur 1 ou 2 bus est peu sûre. Un bouchon de quelques minutes est lissé : on voit surtout ceux qui durent une demi-heure ou plus.
- L'historique commence le jour où le robot démarre. Le passé d'avant n'existe pas.
- Les rues sans bus ne sont pas couvertes. L'avenue du Général-Leclerc n'a presque que des bus de nuit.

## Fichiers
| Fichier | Rôle |
|---|---|
| `site/` | L'app et ses données (`data/archive/` pour les jours passés, `data/bot/` pour le bot). |
| `bus/collecteur_bus.py` | Suit les bus et enregistre leurs passages dans `bus/passages/`. |
| `bus/analyser_bus.py` | Calcule les temps de trajet par axe et par rue. |
| `bus/portes.py`, `bus/contexte.py` | Voitures aux portes de Paris ; météo, vacances et travaux. |
| `bus/preparer_axes.py`, `bus/preparer_rues.py` | Refont la liste des axes et des rues quand les lignes de bus changent. |
| `copilot/` | Instructions et connecteur du bot. |
| `collecteur_trafic.py` | Fonctions communes et ancien collecteur Google, non utilisé par le robot. |

Données : Île-de-France Mobilités, sous [Licence Mobilités](https://cloud.fabmob.io/s/eYWWJBdM3fQiFNm). Les données dérivées des bus sont sous la même licence. Voitures aux portes : Ville de Paris, licence ODbL (`site/data/portes/` et `site/data/bot/portes/` restent sous ODbL). Rues : IGN BD TOPO. Couloirs de bus et travaux : Grand Paris Seine Ouest et Hauts-de-Seine, Licence Ouverte. Météo : [Open-Meteo](https://open-meteo.com), CC BY 4.0, usage non commercial.
