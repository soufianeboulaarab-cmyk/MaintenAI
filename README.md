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

Pour activer la liste des techniciens, crée le client confidentiel OpenID Connect
`maintenai-directory` dans le realm `maintenai`. Active l’authentification du
client et les comptes de service. Désactive les flux de connexion utilisateur
sur ce client. Attribue `realm-management` → `view-users` à son compte de
service, puis configure `KEYCLOAK_DIRECTORY_CLIENT_SECRET` dans `.env` et
redémarre le backend. Seuls les responsables maintenance et les super admins
peuvent consulter la liste dans MaintenAI. Elle contient les comptes actifs
ayant le rôle `TECHNICIAN`.

## Guide de démonstration Dev

### Préparer les comptes et démarrer

1. Depuis la racine du dépôt, lance `docker compose up -d --build` puis `docker compose ps`.
2. Ouvre [Keycloak](http://127.0.0.1:8180/admin/) et sélectionne le realm `maintenai`.
3. Crée ou inscris trois utilisateurs, puis attribue les rôles `INDUSTRIAL_ADMIN`, `MAINTENANCE_MANAGER` et `TECHNICIAN`. Reconnecte les utilisateurs après toute attribution de rôle.
4. Ouvre [MaintenAI](http://127.0.0.1:8080/connexion). Pour comparer les droits, déconnecte-toi entre deux comptes ou utilise des profils de navigateur séparés.

### Rejouer le parcours

| Étape | Action | Résultat attendu |
|---|---|---|
| 1 · Équipement | En tant qu’administrateur industriel, crée un site puis une machine. | La fiche affiche le site et le statut. |
| 2 · Mesure normale | Sur la fiche de la machine, enregistre 68 °C, 3 mm/s, 12 A et 1500 tr/min. | Une ligne apparaît dans l’historique et la température apparaît dans le graphique. |
| 3 · Mesure critique | Enregistre 95 °C, 3 mm/s, 12 A et 1500 tr/min. | **Alertes** affiche une alerte critique liée à la machine. |
| 4 · Prise en charge | Avec le responsable maintenance, acquitte l’alerte puis clique sur **Planifier une intervention**. Sélectionne un technicien actif, une priorité et renseigne la description. | L’alerte garde la date du premier acquittement. L’intervention démarre au statut **Planifiée**. |
| 5 · Intervention | Avec le technicien affecté, ouvre **Interventions**, clique sur **Démarrer**, ajoute un rapport puis clique sur **Terminer**. Pour une pompe, saisis aussi les débits avant et après intervention en L/min. | Le rapport daté et les débits sont visibles dans **Afficher les rapports**. Le statut devient **Terminée**. Un autre technicien ne voit pas cette intervention. |
| 6 · Prédiction | Avec le responsable maintenance, un analyste ou le Super Admin, ouvre **Analyse**, sélectionne la machine et lance **Défaillance (rejeu AI4I)** avec les valeurs préremplies. | L’historique affiche la décision, le score, le seuil et la version du modèle sous la mention **Rejeu AI4I**. |

Les seuils sont des valeurs de démonstration. Une alerte de vigilance est créée à partir de 75 °C ou 6 mm/s. Elle est critique à partir de 90 °C ou 10 mm/s. Une mesure et son alerte sont enregistrées dans la même transaction. Le couple équipement et horodatage identifie une mesure et évite les doublons.

Pour vérifier la protection côté API, exécute `curl -i http://127.0.0.1:8080/api/alerts` sans jeton. La réponse doit être `401`. Les écritures interdites à un rôle donnent `403`. Les demandes d’intervention d’un autre technicien donnent `404`, et les doublons ou transitions de statut interdites donnent `409`.

Les tests d’intégration PostgreSQL vérifient le rejeu d’une mesure au même instant avec un autre décalage UTC et contrôlent qu’une seule mesure et une seule alerte sont conservées. Ils vérifient aussi les autorisations HTTP appliquées par Spring Security avec des rôles de realm simulés. Pour valider la connexion et les jetons émis par Keycloak, suis la préparation des comptes ci-dessus, puis rejoue le CSV avec le compte de service.

### Comprendre le code et raccorder FastAPI

- `MonitoringController` expose les routes HTTP. `ApiSecurity` contrôle les rôles et `MonitoringService` vérifie aussi l’affectation des techniciens à partir du sujet du JWT.
- `MonitoringRepository` utilise Spring JDBC pour les opérations d’historique et les écritures atomiques. Les sites et machines restent gérés par Hibernate. Flyway V2 crée les tables de suivi.
- L’interface React appelle ces routes via l’adaptateur Keycloak existant. L’ingestion est testable depuis la fiche machine et depuis `POST /api/measurements` avec un JWT de rôle autorisé.
- Pour la classification lancée depuis **Analyse**, React envoie `machineId`, `kind: "FAILURE"` et un objet `ai4i` avec les six entrées. Spring Boot transmet cet objet à FastAPI et enregistre les entrées et le résultat sous la machine sélectionnée. La migration Flyway V3 permet de distinguer le rejeu d’une prédiction issue d’une mesure enregistrée. Le dashboard lance les simulations et la migration V4 relie leurs prédictions aux alertes.
- Depuis `backend/`, `mvn verify` lance les tests. Pour inclure les tests d’intégration, configure une base PostgreSQL de test et active `MAINTENAI_POSTGRES_TEST=true`.

### Vérifier les écrans de suivi

- Dans **Équipements**, recherche la machine par nom ou par numéro de série, puis applique le filtre **Statut**. Dans **Alertes**, sélectionne **Critique** et le nom de la machine pour retrouver son alerte. Efface les filtres pour retrouver la liste complète.
- Ouvre **Tableau de bord** après avoir enregistré une mesure récente. Vérifie le compteur des dernières 24 heures et, si la mesure a créé une alerte, la liste des dernières alertes. Après acquittement, reviens au tableau de bord pour vérifier que le compteur des alertes à acquitter a baissé.
- En tant qu’analyste, responsable maintenance ou Super Admin, ouvre **Analyse**. Après un rejeu réussi, **Versions utilisées** affiche le nombre de prédictions enregistrées et la dernière utilisation par type et version. Ces compteurs proviennent de PostgreSQL et décrivent l’usage du modèle.
- Les routes de lecture associées sont `GET /api/dashboard` et `GET /api/predictions/models`. Les droits sont vérifiés côté Spring Security.

### Rejouer les mesures d’un simulateur

Le script `scripts/replay_telemetry.py` lit le format CSV de `datasets/fixtures/telemetry.csv`. Il transmet chaque mesure à l’API et conserve son horodatage d’origine. Tu peux aussi lui fournir un CSV exporté par un simulateur qui produit les mêmes colonnes. Les mesures et le rejeu AI4I utilisent des profils de données distincts.

1. Dans Keycloak, crée un client OpenID Connect `maintenai-simulator` dans le realm `maintenai`. Active **Client authentication** et **Service accounts roles**. Désactive **Standard flow** et **Direct access grants**.
2. Attribue le rôle de realm `TELEMETRY_INGEST` au compte de service. Crée ce rôle si ton realm existant ne le contient pas. Ce compte peut uniquement envoyer des mesures sur les routes métier.
3. Dans **Client scopes**, ouvre le scope dédié du client, puis ajoute un mapper **Audience**. Mets `maintenai-api` dans **Included Custom Audience** et active son ajout à l’access token.
4. Crée une machine de test via MaintenAI et copie son UUID depuis l’URL de sa fiche.
5. Depuis la racine, charge le secret du client en mémoire dans ton terminal Bash, puis lance le rejeu.

~~~bash
read -rsp "Secret du client Keycloak : " MAINTENAI_TELEMETRY_CLIENT_SECRET
printf '\n'
export MAINTENAI_TELEMETRY_CLIENT_SECRET
python3 scripts/replay_telemetry.py datasets/fixtures/telemetry.csv \
  --machine-id UUID_DE_LA_MACHINE --skip-invalid --interval 1
unset MAINTENAI_TELEMETRY_CLIENT_SECRET
~~~

Avec ce CSV, le premier envoi crée trois mesures et signale une ligne incomplète. Une deuxième exécution sur la même machine compte trois doublons. Recharge la fiche **Équipements → machine → Mesures** pour voir les lectures. L’option `--dry-run` valide le fichier sans envoyer de requête ni demander de secret. Sans `--skip-invalid`, le script valide l’ensemble du CSV avant d’envoyer la première mesure.

Pour la démonstration des seuils, remplace le chemin du CSV dans la commande par `datasets/fixtures/telemetry-demo.csv` et utilise une nouvelle machine de test. Ce scénario envoie successivement 68,5 °C, 76 °C et 95 °C. Trois mesures doivent apparaître dans la fiche et deux alertes doivent être créées, une de vigilance et une critique. Les horodatages historiques restent visibles dans la fiche machine. Le compteur des dernières 24 heures suit la date de mesure.

### Démarrer Compose avec le modèle AI4I

Le modèle V2 et son rapport doivent être présents dans `datasets/processed/ai4i-random-forest-v2/`. Récupère-les auprès de l’équipe ou génère-les avec les scripts indiqués dans le [guide ML](ml-service/app/models/README.md). Depuis la racine du dépôt, démarre la pile avec le montage des artefacts en lecture seule.

~~~powershell
docker compose -f compose.yaml -f compose.ai4i.yaml up -d --build
~~~

Sous **Analyse**, l’encart du modèle affiche la disponibilité annoncée par FastAPI. Il affiche aussi la précision, le rappel, le score F1 et le seuil du rapport AI4I monté en lecture seule. Ces valeurs décrivent le lot de test AI4I. La liste **Versions utilisées** décrit les prédictions enregistrées dans MaintenAI.

Pour lancer le flux IoT de démonstration depuis le navigateur, ouvre
**Tableau de bord → Équipement de simulation** avec un compte
Super Admin, responsable maintenance ou analyste. Choisis le **Tour CNC**
ou la **Fraiseuse CNC** enregistrée. Chaque équipement dispose de son propre
flux continu, fondé sur le même profil synthétique AI4I.
La Random Forest V2 estime le risque de panne. Le détecteur thermique
estime l’écart attendu entre la température du procédé et celle de l’air
à partir de la vitesse et du couple, puis confirme les écarts inhabituels
sur deux observations consécutives. Le flux injecte des hausses et des
baisses de température en épisodes dont le moment, la durée et le sens varient.
Clique sur **Lancer la simulation**. Une nouvelle
observation synthétique à six variables est envoyée environ toutes les
deux secondes via l’API. Le tableau affiche le score, la prédiction et
l’état simulé. Chaque prédiction est rattachée à l’équipement et reste
disponible dans **Analyse**. Le compteur **Anomalies** compte chaque
observation signalée une seule fois, même si plusieurs types sont détectés.
Les types signalés sur la dernière observation s’affichent sous le compteur.
Changer d’équipement laisse tourner les simulations déjà lancées. Clique sur
**Arrêter la simulation** pour arrêter le flux sélectionné. Quitter le
tableau de bord arrête tous les flux.

Pour entraîner le détecteur thermique et produire le rapport de test, exécute
depuis `ml-service` avec Python de l’environnement ML :

```powershell
python -m training.train_machine_tool_anomaly
```

Compose charge `datasets/processed/ai4i-thermal-anomaly-v1/thermal-model.json`
au démarrage de FastAPI. Le rapport `test_evaluation.json` indique les blocs
AI4I réservés au test et les sessions générées séparément. AI4I est un jeu
synthétique de fraisage. Les résultats portent sur la démonstration et
ne valident pas les performances sur un tour ou une fraiseuse réels.
L’historique **Analyse** enregistre les prédictions du détecteur différé et le
score de la V2 utilisé pour la comparaison. Les décisions thermiques restent
visibles dans le panneau de simulation pendant le flux.

L’usure du tour et de la fraiseuse augmente de 2, 3 ou 5 minutes selon le type
de produit. La simulation marque certaines fins de vie comme des pannes et
remet le compteur à zéro à la mesure suivante, comme après un changement d’outil.
Le détecteur différé utilise cette nouvelle mesure pour finaliser la décision
sur la coupe précédente. Le dashboard compare les deux décisions sur les mêmes
coupes finalisées. Le détecteur différé conserve aussi une alerte V2 lorsque la
puissance mécanique sort de la plage simulée de 3,5 à 9 kW ou que le produit de
l’usure par le couple dépasse la limite du type L, M ou H. Le détecteur différé
déclenche les alertes de panne des deux machines. Quand une remise à zéro confirme
une panne, l’alerte remonte à la coupe précédente. Les détecteurs d’anomalies
peuvent aussi ouvrir ou enrichir une alerte de suivi.

Avec le modèle V2 et le CSV AI4I déjà préparés, exécute ces commandes depuis
`ml-service/` dans l’environnement Python du projet, avec Node.js 24 disponible.

```text
python -m training.compare_ai4i_v2_specialists
python -m evaluation.evaluate_ai4i_wear_rescue
python -m evaluation.compare_ai4i_live_wear --rows 10000
```

Le dernier script rejoue le générateur du dashboard avec une graine fixe par
machine et écrit `datasets/processed/ai4i-wear-rescue/simulation_comparison.json`.
Pour comparer le détecteur différé d’origine à la règle déployée, lance
`python -m evaluation.diagnose_ai4i_live_wear_losses`. Le rapport
`datasets/processed/ai4i-wear-rescue/simulation_loss_analysis.json` détaille les
coupes récupérées, les fausses alertes et les résultats sur les flux de contrôle.
Relance ensuite la pile avec `compose.ai4i.yaml` pour charger le détecteur dans
le service ML local.

Le tableau rejoue aussi des essais réels de fraisage sur Hurco VM20i à côté
de la V2. Le broutement est évalué sur le canal acoustique `sensor1` près de
la broche dans les [essais Purdue](https://github.com/purduelamm/mt_cutting_dataset).
La règle vibratoire compare les valeurs RMS d’accélération et de vitesse
vibratoire du moteur de broche à une référence de coupes saines à vitesse
comparable. Elle est évaluée avec les annotations de coupe [MSM](https://doi.org/10.34740/kaggle/ds/8392825).
Les trois flux sont indépendants. Pour la démonstration, le tableau
affiche leurs résultats côte à côte à chaque pas, avec les temps d’origine
des essais visibles au survol. Chaque lancement tire un ordre de sessions
pour chaque capteur et conserve l’ordre d’origine des coupes d’une session.
Le profil Tour CNC rejoue aussi les essais de fraisage Hurco.

Pour refaire l’évaluation depuis `ml-service`, lance
`python -m evaluation.evaluate_cnc_vibrations`. Place les WAV du canal
`sensor1` dans `datasets/raw/imi-chatter` sous le nom de leur dossier
d’expérience, par exemple `Exp0-2.wav`. Place le classeur Purdue sous
`datasets/raw/msm-spindle/imi-chatter-labels.xlsx` et les fichiers MTConnect
et d’annotations des sessions IMI VM20i sous `datasetN-mtc.csv` et
`datasetN-label.csv` dans le même dossier. Les résultats par coupe sont dans
`datasets/processed/cnc-vibration-evaluation.json`. Le tableau utilise
`frontend/public/cnc-vibration-replay.json`, qui contient les décisions du
modèle sur les sessions réservées rejouées dans la démo. Ce fichier est
généré localement et doit être présent avant le build du frontend pour
activer le rejeu de broutement et de vibration. Le backend lit ce même fichier
en lecture seule dans Compose pour vérifier les détections associées aux coupes.

Le test d’intégration Java du rejeu utilise une vraie base de test et FastAPI. Avec ces services démarrés, configure aussi `MAINTENAI_AI4I_TEST=true` et `ML_BASE_URL` pour exécuter ce test avec Maven. Définis aussi `MAINTENAI_AI4I_EVALUATION` vers `test_evaluation.json` pour vérifier l’affichage du rapport.

### Simuler une pompe centrifuge dans le tableau de bord

Dans **Équipement de simulation**, choisis un équipement actif de type **Pompe centrifuge** puis clique sur **Lancer la simulation de la pompe**. Le flux rejoue les vibrations des essais réservés NLN-EMP Motor 4 sur deux canaux et y associe un débit synthétique. Après la prise de référence initiale, les scénarios de fermeture de vanne, déséquilibre et cavitation se répètent avec des retours à la normale, jusqu’à l’arrêt manuel ou la sortie du tableau de bord. Le panneau affiche les 200 dernières observations et les prédictions enregistrées sont accessibles dans **Analyse**.

Pour la pompe, le tour et la fraiseuse, les observations consécutives avec une
détection alimentent la même alerte de simulation. Une observation sans détection
termine l’épisode. Une panne rend l’alerte critique et une anomalie seule déclenche
une alerte de vigilance. Depuis le panneau, ouvre **Consulter la dernière alerte**.
Un Super Admin ou un responsable maintenance peut l’acquitter et planifier une
intervention. Le technicien affecté peut la démarrer, rédiger son rapport et la
terminer.

Pour chaque observation de deux secondes simulées, FastAPI classe la même fenêtre avec la Random Forest Motor 4 et calcule les alertes SKAB à partir du débit et des deux valeurs RMS. La règle de débit compare la médiane des dix dernières mesures à la référence et confirme deux dépassements à 3 %. La règle vibratoire demande deux hausses conjointes d’au moins 5 %, dont une d’au moins 50 %. Les références utilisent les mesures de 30 à 60 secondes. La colonne **Anomalie** indique la baisse ou la hausse du débit, la hausse des vibrations ou les deux selon les règles déclenchées.

Le Compose principal monte `datasets/processed/nln-emp-motor4/` dans FastAPI. Récupère auprès de l’équipe les trois artefacts `random-forest.joblib`, `training.json` et `replay.json`, ou prépare-les localement. Le script d’export utilise les deux canaux extraits de NLN-EMP, le manifeste local du découpage et le modèle déjà entraîné. Exécute-le depuis `ml-service` avec le Python de l’environnement ML.

```powershell
python -m evaluation.export_nln_pump_replay --raw <dossier-des-CSV-extraits> --manifest ../datasets/nln-emp-motor4-split.csv --trained <dossier-du-modele-entraine> --output ../datasets/processed/nln-emp-motor4
```

Pour un lancement natif, définis `MAINTENAI_PUMP_MODEL_DIR` vers le dossier exporté avant de démarrer FastAPI.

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
