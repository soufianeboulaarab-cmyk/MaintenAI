# MaintenAI

Fondations du projet de supervision et de maintenance prédictive. Le monorepo réunit React/TypeScript, Java 21, Spring Boot et Hibernate, PostgreSQL et FastAPI.

## Organisation du backend

Les packages Java sont sous `backend/src/main/java/fr/maintenai/backend/`.

| Package | Responsabilité |
|---|---|
| `controller` | Routes REST, validation des entrées et réponses HTTP |
| `service` | Opérations métier, transactions et erreurs métier |
| `repository` | Accès aux données via Spring Data JPA |
| `entity` | Entités Hibernate et statuts métier |
| `dto` | Données reçues et renvoyées par l’API |
| `security` | Validation des JWT Keycloak et autorisation par rôle |

Par exemple, `POST /api/machines` passe par `ApiSecurity`, puis `EquipmentController` valide les données et appelle `EquipmentService`. Le service ouvre la transaction, charge le site et enregistre la machine via les dépôts JPA.

## Phase 2

| Volet | Résultat |
|---|---|
| Frontend | Navigation et pages de départ, vérification de l’API |
| Backend | API Spring MVC, entités et dépôts Sites et Machines avec Spring Data JPA et Hibernate, migrations SQL avec Flyway |
| ML | Environnement Python, FastAPI, échantillon synthétique et script d’exploration |
| DevOps | Dockerfiles, Compose, vérifications GitHub Actions et procédure de contribution |

Le MVP Dev ajoute la connexion via Keycloak, les sites, les équipements et un premier tableau de bord. Le service ML répond sur `/health` et `/ready` renvoie 503 tant qu’aucun modèle n’est configuré. La CI construit les images et effectue un test intégré. Le déploiement distant sera défini plus tard.

## Démarrer avec Docker

Prérequis. Docker Desktop démarré ou Docker Engine avec le plugin Compose v2. Depuis la racine sous PowerShell.

~~~powershell
Copy-Item .env.example .env
docker compose config --quiet
docker compose build
docker compose up -d --no-build
docker compose ps -a
~~~

Ouvrir [MaintenAI](http://127.0.0.1:8080/). Vérifier [la connexion API et PostgreSQL](http://127.0.0.1:8080/api/ready). Flyway applique les migrations SQL au démarrage du backend, puis Hibernate valide le schéma. Le frontend attend que le backend puisse interroger PostgreSQL. Le frontend est le seul service publié sur l’hôte par défaut.

~~~powershell
docker compose logs -f backend frontend ml-service
docker compose down
~~~

Le volume PostgreSQL est conservé à l’arrêt. Les identifiants de `.env.example` sont réservés à la machine locale. Le port web peut être changé dans `.env`.

## Configurer Keycloak en développement

Docker Compose démarre l’image officielle Keycloak sur [127.0.0.1:8180](http://127.0.0.1:8180) et importe le realm `maintenai` au premier lancement. Définis `KEYCLOAK_ADMIN_USERNAME` et `KEYCLOAK_ADMIN_PASSWORD` dans le fichier local `.env` avant le premier démarrage pour créer l’administrateur de la console. Si ces variables restent vides, la page locale Keycloak permet de créer le compte initial.

Depuis MaintenAI, le bouton **Créer un compte** ouvre l’inscription Keycloak. Le compte est créé automatiquement. Pour autoriser l’accès aux données, sélectionne cet utilisateur dans **Users** dans le realm `maintenai` et attribue-lui un rôle dans **Role mapping**. L’utilisateur se reconnecte ensuite pour obtenir un jeton avec ce rôle. Pour un realm déjà importé, active **Realm settings → Login → User registration** dans Keycloak.

| Rôles du realm | Accès à MaintenAI |
|---|---|
| `SUPER_ADMIN`, `INDUSTRIAL_ADMIN` | Consulter et modifier les équipements, consulter et créer les sites |
| `MAINTENANCE_MANAGER`, `TECHNICIAN`, `ANALYST` | Consulter les sites, les équipements et le tableau de bord |

Ouvre l’application via [127.0.0.1:8080/connexion](http://127.0.0.1:8080/connexion). Lance Vite sur `127.0.0.1:5173` pour utiliser les mêmes comptes en développement. Le client public `maintenai-web` utilise le flux Authorization Code avec PKCE S256. Spring Security valide la signature, l’émetteur et l’audience `maintenai-api` des JWT. Les jetons restent en mémoire dans le navigateur.

Keycloak utilise son propre service PostgreSQL `keycloak-db` et le volume `keycloak_pgdata`. Cette base conserve les comptes, les rôles et la configuration du realm. Le port PostgreSQL est accessible sur le réseau Docker dédié. Définis `KEYCLOAK_DB_PASSWORD` dans le fichier local `.env` avant la première initialisation du volume. La configuration HTTP de ce Compose sert au développement local. Après le premier import, gère les changements du realm depuis la console Keycloak, notamment les URL de redirection si tu changes le port web.

## Reprendre une base créée avec Prisma

Sur une base neuve, Flyway exécute la migration V1. Si le volume PostgreSQL contient déjà le schéma initial de MaintenAI, conserve le volume et vérifie que la migration Prisma `20261128000000_init` est terminée et que les tables `industrial_site` et `machine` existent. Sauvegarde la base, puis ajoute `BASELINE_PRISMA_SCHEMA=true` dans le fichier `.env` à la racine pour le premier démarrage avec Compose. En exécution locale, définis la même variable dans l’environnement du backend.

Flyway enregistre la version 1 comme déjà appliquée et conserve les données. Après le premier démarrage réussi, retire la variable. Les migrations suivantes seront appliquées par Flyway dans les deux cas.

## Travailler sans conteneurs applicatifs

Prérequis. JDK 21 et Maven 3.9 pour le backend, Node.js 24.11 ou ultérieur sur la série 24 et npm pour le frontend, Python 3.14 pour le service ML, et PostgreSQL 17. Pour lancer seulement PostgreSQL avec Docker, depuis la racine après avoir créé `.env`.

~~~powershell
docker compose -f compose.yaml -f compose.dev.yaml up -d postgres
~~~

Il est aussi possible d’utiliser une instance PostgreSQL locale avec une base déjà créée. Configurer le backend à l’aide des variables d’environnement ci-dessous. Adapter les valeurs à ton instance PostgreSQL. Dans un premier terminal PowerShell.

~~~powershell
cd backend
$env:DATABASE_JDBC_URL = 'jdbc:postgresql://localhost:5432/maintenai'
$env:DATABASE_USER = 'maintenai'
$env:DATABASE_PASSWORD = 'local_dev_only'
mvn spring-boot:run
~~~

Sous Bash, depuis la racine.

~~~bash
cd backend
export DATABASE_JDBC_URL=jdbc:postgresql://localhost:5432/maintenai
export DATABASE_USER=maintenai
export DATABASE_PASSWORD=local_dev_only
mvn spring-boot:run
~~~

Depuis `backend/`, `mvn verify` exécute les tests et construit `target/maintenai-backend.jar`. Pour inclure le test de persistance Hibernate, définis `MAINTENAI_POSTGRES_TEST=true` et pointe les variables de connexion vers une base PostgreSQL de test. Les routes `/health` et `/api/health` vérifient le processus. `/ready` et `/api/ready` vérifient PostgreSQL et répondent 503 si la base devient indisponible.

Dans un deuxième terminal, à partir de la racine.

~~~powershell
cd frontend
npm.cmd ci
npm.cmd run dev
~~~

Vite indique l’URL locale dans la console. Il transmet `/api` au backend Spring Boot sur le port 3000. Dans un troisième terminal, à partir de la racine.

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
