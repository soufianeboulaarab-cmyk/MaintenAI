# MaintenAI

Fondations du projet de supervision et de maintenance prédictive. Le monorepo réunit React, Express, PostgreSQL, Prisma et FastAPI.

## Phase 2

| Volet | Résultat |
|---|---|
| Frontend | Navigation et pages de départ, vérification de l’API |
| Backend | Structure Express, route de santé, disponibilité PostgreSQL et première migration Sites et Machines |
| ML | Environnement Python, FastAPI, échantillon synthétique et script d’exploration |
| DevOps | Dockerfiles, Compose, vérifications GitHub Actions et procédure de contribution |

L’authentification, les opérations métier et les modèles entraînés arrivent aux jalons suivants. Le service ML répond sur `/health` et `/ready` renvoie 503 tant qu’aucun modèle n’est configuré. La CI construit les images et effectue un test intégré. Le déploiement distant sera défini plus tard.

## Démarrer avec Docker

Prérequis. Docker Desktop démarré ou Docker Engine avec le plugin Compose v2. Depuis la racine sous PowerShell.

~~~powershell
Copy-Item .env.example .env
docker compose config --quiet
docker compose build
docker compose up -d --no-build
docker compose ps -a
~~~

Ouvrir [MaintenAI](http://127.0.0.1:8080/). Vérifier [la connexion API et PostgreSQL](http://127.0.0.1:8080/api/ready). La migration Prisma est appliquée par le service ponctuel `migrate`, qui doit se terminer avec le code 0. Le frontend est le seul service publié sur l’hôte par défaut.

~~~powershell
docker compose logs -f backend frontend ml-service
docker compose down
~~~

Le volume PostgreSQL est conservé à l’arrêt. Les identifiants de `.env.example` sont réservés à la machine locale. Si tu ajustes les valeurs utilisées dans l’URL Compose, choisis des caractères compatibles avec un identifiant ou un mot de passe d’URL. Le port web peut être changé dans `.env`.

## Travailler sans conteneurs applicatifs

Prérequis. Node.js 24.11 ou ultérieur sur la série 24, npm, Python 3.14 et PostgreSQL 17. Pour lancer seulement PostgreSQL avec Docker, depuis la racine après avoir créé `.env`.

~~~powershell
docker compose -f compose.yaml -f compose.dev.yaml up -d postgres
~~~

Il est aussi possible d’utiliser une instance PostgreSQL locale avec une base déjà créée. Adapter alors `DATABASE_URL`. Dans un premier terminal.

~~~powershell
cd backend
Copy-Item .env.example .env
npm.cmd ci
npm.cmd run db:deploy
npm.cmd run build
npm.cmd run dev
~~~

Dans un deuxième terminal, à partir de la racine.

~~~powershell
cd frontend
npm.cmd ci
npm.cmd run dev
~~~

Vite indique l’URL locale dans la console. Il transmet `/api` à Express sur le port 3000. Dans un troisième terminal, à partir de la racine.

~~~powershell
cd ml-service
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe preprocessing/explore.py ../datasets/fixtures/telemetry.csv
.venv\Scripts\python.exe -m uvicorn app.main:app --reload
~~~

Pour explorer AI4I, exécuter ces commandes depuis le dossier ml-service. [Téléchargement officiel d’AI4I](https://archive.ics.uci.edu/dataset/601/ai4i%2B2020%2Bpredictive%2Bmaintenance%2Bda)

~~~powershell
python preprocessing/download_ai4i.py
.venv\Scripts\python.exe preprocessing/explore.py ../datasets/raw/ai4i2020.csv
~~~

## Mettre le dépôt sur GitHub

Créer un dépôt vide nommé `MaintenAI` dans le compte ou l’organisation de l’équipe. Depuis le dossier qui contient ce README, adapter la valeur de `origin`.

~~~powershell
git init -b main
git add .
git commit -m "Initialise les fondations MaintenAI"
git remote add origin https://github.com/VOTRE-COMPTE/MaintenAI.git
git push -u origin main
~~~

Si le dépôt local contient déjà le commit initial, passer directement à la configuration d’`origin` et au push. Les Actions se lancent au push sur `main` et lors des pull requests. Voir [CONTRIBUTING.md](CONTRIBUTING.md) pour les règles de revue.
