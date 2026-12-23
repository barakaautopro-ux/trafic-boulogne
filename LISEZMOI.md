# Trafic Boulogne-Billancourt : mode d'emploi

## Ce qu'il y a dans ce dossier
| Fichier | Rôle |
|---|---|
| `site/` | **L'app sur une vraie carte Google Maps** (c'est ce dossier qu'on met en ligne pour le partager). |
| `site/config.js` | L'endroit où coller votre clé Google pour la carte. |
| `site/data/` | Les données affichées (remplies par le collecteur). |
| `Ouvrir l'app.command` | Double-clic : ouvre l'app sur votre Mac. |
| `Collecter le trafic.command` | Double-clic : demande à Google le trafic habituel (6h-22h, 7 jours). |
| `collecteur_trafic.py` | Le programme de collecte (options avancées ci-dessous). |
| `cle_google.txt` | Votre clé Google pour la collecte (reste sur votre Mac, n'est jamais mise en ligne). |
| `axes_boulogne.json` | Les 40 tronçons surveillés. |
| `copilot/` | Le kit pour l'agent Microsoft Copilot. |
| `index.html` | L'ancienne version sans carte Google (aussi en ligne sur Claude : https://claude.ai/artifact/9F78QB5vprdQUjTHRAST44). |

## Ce que l'app montre
- **Habituel** : pour chaque rue, chaque jour et chaque heure, le trafic que Google prévoit à partir de son historique. C'est la même chose que la vue « trafic habituel » de Google Maps, rue par rue, en vert, orange et rouge.
- **Hier** : le vrai trafic mesuré hier (ou un autre jour passé), heure par heure, comparé à l'habituel.
- **En direct** : la couche trafic de Google Maps et le dernier relevé du robot, mis à jour toutes les 5 minutes.
- **Trajet libre** : cliquez deux points n'importe où. L'app demande à Google le temps de trajet habituel de 6h à 22h et donne la meilleure heure pour partir.
- **Partager** : le bouton copie un lien qui ouvre exactement la même vue (jour, heure, rue).

## 1. Créer la clé Google (10 min, une seule fois)
1. Allez sur https://console.cloud.google.com, créez un projet et activez la facturation. Google offre un quota gratuit chaque mois.
2. Dans « API et services » puis « Bibliothèque », activez **Maps JavaScript API** et **Routes API**.
3. Dans « Identifiants », cliquez « Créer une clé API ». Créez-en deux :
   - **Clé carte**, à coller dans `site/config.js`. Dans « Restrictions d'application », choisissez « Sites web » et ajoutez `http://localhost:8765/*` puis l'adresse de votre site une fois en ligne (ex. `https://trafic-boulogne.netlify.app/*`). Dans « Restrictions d'API », gardez Maps JavaScript API et Routes API.
   - **Clé collecte**, à coller dans `cle_google.txt`. Restreignez-la à Routes API seulement.
4. Conseillé : dans « Quotas » de la Routes API, mettez une limite par jour (ex. 500), pour que l'app partagée ne coûte jamais cher.

## 2. Collecter le trafic habituel
Double-cliquez `Collecter le trafic.command`. Il affiche d'abord le nombre d'appels et le coût, puis demande de confirmer.
- Version standard : 40 tronçons × 7 jours × 17 heures = 4 760 appels. Les 5 000 premiers appels du mois sont gratuits. Chaque rue reçoit une seule couleur.
- Version détaillée, avec le vert, l'orange et le rouge le long de chaque rue comme sur Google Maps : dans le Terminal, `python3 collecteur_trafic.py profil --detail --heures 7-10,16-20`. Les 1 000 premiers appels du mois sont gratuits, ensuite c'est environ 15 $ les 1 000. Cette commande fait 2 520 appels, soit environ 23 $.
- Si le collecteur affiche « ⚠ Google fait … m au lieu de … m », un des points de cette rue est mal placé dans `axes_boulogne.json`. Il faut le corriger.

## 3. Archive réelle (optionnel)
`python3 collecteur_trafic.py releve` mesure le trafic de maintenant et l'ajoute à l'archive. Pour le lancer automatiquement toutes les 15 minutes, de 7h à 21h : `crontab -e`, puis ajoutez la ligne
`*/15 7-21 * * * cd ~/Documents/app-trafic-boulogne && /usr/bin/python3 collecteur_trafic.py releve`
Ça fait 40 appels par relevé, soit environ 2 200 par jour. C'est au-delà du quota gratuit : pour commencer, gardez une mesure par heure (`0 7-21 * * *`).

## 4. Ouvrir l'app sur votre Mac
Double-cliquez `Ouvrir l'app.command`. L'app s'ouvre dans votre navigateur.

## 5. Mise à jour automatique et partage (robot GitHub, gratuit)
Le robot tourne chez GitHub, même quand votre Mac est éteint. Toutes les 2 heures, entre 7h et 22h, il mesure le vrai trafic des 15 grands axes. Ça fait 120 appels Google par jour, dans le quota gratuit. Attention, le mois de la première collecte « habituel » (4 760 appels), le total dépasse un peu les 5 000 gratuits. Il range la mesure dans l'archive, ce qui alimente la vue « Hier » et la vue « En direct ». Ensuite, il remet le site en ligne avec les nouvelles données.
1. Le code est dans le dépôt GitHub `trafic-boulogne`. Ne mettez jamais `cle_google.txt` dedans.
2. Dans le dépôt, ouvrez **Settings → Secrets and variables → Actions → New repository secret**. Nom : `GOOGLE_MAPS_API_KEY`, valeur : votre clé de collecte.
3. Ouvrez **Settings → Pages**. Dans « Source », choisissez **GitHub Actions**. Avec un compte GitHub gratuit, le site n'est publié que si le dépôt est public. Les données de trafic ne sont pas sensibles, et la clé reste cachée dans les secrets.
4. Ouvrez l'onglet **Actions**, puis « Relevés trafic » et « Run workflow », pour faire un premier essai.
5. L'adresse du site s'affiche dans Settings → Pages (`https://votre-nom.github.io/nom-du-depot/`). Ajoutez-la aux restrictions de la clé carte, puis envoyez-la à votre ami.

Pour changer les rues mesurées ou les heures, allez dans Settings → Secrets and variables → Actions, onglet Variables. `TRONCONS` vaut `grands-axes` ou une liste d'identifiants, `PLAGE` vaut par exemple `7-22`.

Sans GitHub, vous pouvez aussi glisser le dossier `site` sur https://app.netlify.com/drop. Mais dans ce cas, le site ne se met pas à jour tout seul.

## 6. Bot Microsoft Copilot (trafic d'hier et des jours passés)
Le bot lit les relevés publiés sur votre site. Il n'appelle jamais Google : une question posée au bot ne coûte rien côté Google.
1. Mettez d'abord le site en ligne (partie 5), sinon le bot ne trouve pas les données. Vérifiez que `https://barakaautopro-ux.github.io/trafic-boulogne/data/bot/hier.json` s'ouvre.
2. Dans [Copilot Studio](https://copilotstudio.microsoft.com), créez un agent et collez `copilot/instructions_agent.md` dans ses instructions. Il faut un compte Microsoft professionnel ou scolaire.
3. Outils → Ajouter un outil → API REST → importez `copilot/trafic_boulogne_connector.json`. Authentification : « Aucune ».
4. Testez avec « Comment roulait la route de la Reine hier à 18 h ? ».

L'essai gratuit de Copilot Studio permet de tester le bot, pas de le publier. Pour l'ouvrir à des utilisateurs, il faut un abonnement ou le paiement à l'usage.

`copilot/google_routes_connector.json` est facultatif : il interroge Google en direct et consomme votre quota Google.

## Limites
- Google ne donne pas le trafic d'une date passée précise. « Habituel » est sa prévision basée sur l'historique. Seule « Archive réelle » contient de vraies mesures datées, à partir du jour où vous lancez les relevés.
- Les positions de 10 tronçons sur 40 sont vérifiées. Les autres seront contrôlées à la première collecte (alerte ⚠).
- Sytadin ne couvre que les autoroutes et voies rapides, sans API. Il reste utile à côté pour la N118, l'A13 et le périphérique.
- Les conditions de Google Maps Platform (article 3.2.3) interdisent de conserver ses données hors exceptions, et les durées de trajet ne font pas partie des exceptions. Ne lancez pas le robot avec une clé Google pour bâtir un historique avant d'avoir réglé ce point. Une autre source est à l'étude.
