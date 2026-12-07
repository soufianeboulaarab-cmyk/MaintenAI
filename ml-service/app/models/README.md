# Modèles

## Baseline AI4I

Depuis le dossier `ml-service`, configure le répertoire local généré par
l’évaluation et démarre FastAPI.

```powershell
$env:MAINTENAI_AI4I_MODEL_DIR = (Resolve-Path ../datasets/processed/ai4i_comparison).Path
.venv/Scripts/python.exe -m uvicorn app.main:app
```

Ce dossier contient `ai4i-random-forest-v1.joblib` et `test_evaluation.json`.
Utilise les artefacts produits localement ou issus d’une source approuvée.
Le service contrôle l’empreinte du modèle, le schéma et la version de
scikit-learn avant de charger le fichier joblib. Pour un démarrage en
conteneur, monte ce même dossier en lecture seule et donne son chemin
interne à `MAINTENAI_AI4I_MODEL_DIR`.

Envoie à `POST /predict/failure` les six variables de classification.

```json
{
  "productType": "M",
  "airTemperatureC": 24.95,
  "processTemperatureC": 35.45,
  "rotationalSpeedRpm": 1551,
  "torqueNm": 42.8,
  "toolWearMin": 0
}
```

La réponse contient `modelVersion`, `failureScore`, `failureClass` et
`decisionThreshold`. Le score indique la sortie de la forêt aléatoire.
`/ready` renvoie 503 si le modèle est absent ou incompatible.

Le formulaire de rejeu dans l’espace Analyse envoie les six champs à
Spring Boot. Le backend les transmet à FastAPI, puis rattache le résultat
et les entrées à la machine sélectionnée.

## Rejouer une observation en HTTP

Avec FastAPI démarré, exécute cette commande depuis `ml-service` dans un
second terminal.

```powershell
.venv/Scripts/python.exe -m evaluation.replay_ai4i --row 1
```

Le rejeu lit le lot de validation par défaut. Les numéros d’observation
commencent à 1, après l’en-tête. Pour utiliser une autre source préparée
ou un autre port, passe `--csv` ou `--base-url`. La classe observée
apparaît dans le résultat local pour comparaison. La requête HTTP envoie
uniquement les six variables du modèle.
