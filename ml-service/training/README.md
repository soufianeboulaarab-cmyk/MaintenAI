# Entraînement

## Variante Random Forest AI4I

Depuis `ml-service`, avec les lots et le modèle AI4I v1 disponibles :

~~~powershell
.venv/Scripts/python.exe -m training.improve_ai4i_forest
~~~

Le script compare les entrées historiques avec trois variables dérivées :
la différence entre les températures procédé et air, la puissance
mécanique en watts et le produit de l’usure par le couple. Il compare
aussi deux tailles minimales de feuille et deux réglages du nombre de
variables proposées à chaque division. Le modèle et son seuil sont
choisis sur la validation en maximisant le rappel avec au plus autant
de faux positifs que la v1. Le modèle retenu et le fichier
`comparison.json` sont enregistrés dans
`datasets/processed/ai4i-random-forest-v2/`.

Le test réutilise le découpage AI4I de la v1 pour comparer les deux
modèles sur les mêmes observations. Le seuil de la v2 est conservé dans
le rapport et doit être appliqué aux scores `predict_proba` de sa classe 1.

Pour la recherche élargie au budget de 26 faux positifs constaté avec la
v2 sur la validation :

~~~powershell
.venv/Scripts/python.exe -m training.improve_ai4i_forest --extended --max-validation-false-positives 26
~~~

La recherche ajoute des interactions température–vitesse et usure–couple
par type de produit. Elle varie aussi la taille de la forêt, les poids de
classe et les réglages des arbres. Les résultats sont enregistrés dans
`datasets/processed/ai4i-random-forest-v3/`.

### Random Forest entraînée sur trois sources

~~~powershell
.venv/Scripts/python.exe -m training.train_ai4i_multisource --kaggle <csv-s3e17> --figshare <csv-figshare-32946731>
~~~

Le script met AI4I, Kaggle S3E17 et Figshare 32946731 dans le même
schéma, écarte les entrées identiques aux cibles contradictoires et ne
conserve qu'une ligne par combinaison d'entrées. Chaque source reçoit
le même poids total dans l'entraînement avant la pondération des classes.
Le seuil est fixé sur les 20 % de lignes de validation, stratifiées par
source et par classe.

Le test est un nouveau lot synthétique généré avec les paramètres
documentés dans le [générateur TinyMind](https://github.com/danmcleran/tinymind/blob/master/examples/predictive_maintenance/predictive_maintenance.cpp).
Le modèle, les observations réservées et le rapport sont enregistrés
dans `datasets/processed/ai4i-random-forest-multisource/`. Les fausses
alertes sont rapportées par observation saine.

### Flux de télémétrie simulé pour la V2

Depuis `ml-service`, avec l'artefact AI4I v2 disponible :

~~~powershell
.venv/Scripts/python.exe -m evaluation.simulate_ai4i_iot --output-dir ../datasets/processed/ai4i-iot-v2
~~~

Le flux tourne jusqu'à `Ctrl+C` ou à la création du fichier désigné par
`--stop-file`. Ajouter `--max-observations 100000` pour arrêter le flux
après exactement 100 000 observations. Utiliser un dossier de sortie neuf pour chaque
exécution. Chaque ligne de `telemetry_predictions.ndjson` contient un
message de télémétrie, la décision de la v2 et l'étiquette de simulation.
Le bilan `summary.json` est écrit à l'arrêt, après le dernier lot
complété. La cadence horodatée est virtuelle. Le taux de fausses
alertes est calculé par observation saine.

## Détection d’anomalies MaintenAI

Depuis `ml-service`, avec les dépendances Python du projet installées :

```powershell
.venv/Scripts/python.exe -m preprocessing.generate_anomaly_data
.venv/Scripts/python.exe -m training.train_anomaly
```

Le générateur produit des sessions synthétiques de régime normal, d’échauffement,
de vibration excessive et de hausse du courant. Il inclut des variations normales
de charge. Les scénarios et étiquettes servent à l’évaluation. Le modèle utilise
seulement la moyenne, l’écart type et l’évolution de chacun des quatre capteurs
sur les 12 dernières mesures. À la cadence de cinq secondes, la première et la
dernière lecture d’une fenêtre sont espacées de 55 secondes.

L’entraînement utilise des sessions normales. Le seuil correspond au 99e
percentile des scores des fenêtres normales de validation. Il est appliqué tel
quel au test. Une fenêtre est étiquetée selon son dernier point. Une alarme
fausse correspond à une séquence continue de fenêtres signalées hors anomalie.
Le délai se mesure depuis le début du scénario anormal jusqu’à la première
détection pendant l’événement.

Les CSV sont écrits dans `datasets/raw/maintenai_anomaly_v1/`. Le modèle et le
rapport de validation et de test sont écrits dans
`datasets/processed/maintenai-isolation-forest-v1/`. Ces résultats mesurent la
performance sur les scénarios synthétiques. L’inférence dans FastAPI relève de
l’intégration suivante.

### Variante avec référence normale

Après l’entraînement de la baseline, exécute depuis `ml-service` :

```powershell
.venv/Scripts/python.exe -m training.compare_anomaly_reference
```

La variante prend la médiane des 36 premières mesures normales de chaque
session comme référence fixe. Elle ajoute quatre écarts, un par capteur,
entre la moyenne de la fenêtre et cette référence. La première fenêtre
évaluée commence après la période de référence. En situation réelle, la
période initiale doit être confirmée comme normale avant de servir de référence.

Les deux modèles sont comparés sur les mêmes fenêtres de validation et
aux mêmes percentiles de leurs scores normaux respectifs. Le lot de test
reste de côté. Les résultats et le modèle candidat sont écrits dans
`datasets/processed/maintenai-isolation-forest-reference-v2/`.

### Confirmation des alertes sur la validation

```powershell
.venv/Scripts/python.exe -m evaluation.confirm_anomaly_alerts
```

Le script compare un dépassement immédiat et une confirmation à deux
dépassements dans les trois dernières fenêtres, sans mélanger les sessions.
Il essaie plusieurs seuils, puis retient la configuration qui détecte le
plus d’événements dans la limite du taux de fausses alertes de la baseline
au 99e percentile. Le rapport `alert_confirmation_validation.json`
contient aussi le délai de détection et les résultats par scénario.

### Écart de courant ajusté à la vitesse

```powershell
.venv/Scripts/python.exe -m training.compare_anomaly_current
```

La régression apprend sur les sessions normales la variation attendue de
courant pour une variation de vitesse par rapport à la référence de la
session. Le courant excédentaire est utilisé comme score dédié et comme
variable d’une nouvelle forêt. Les deux méthodes appliquent la confirmation
sur deux fenêtres sur trois. Le rapport `current_residual_validation.json`
compare les résultats sur la validation, au même budget de fausses alertes.

### Combiner courant, vibration et échauffement

```powershell
.venv/Scripts/python.exe -m evaluation.compare_specialized_anomalies
```

Après l’essai sur le courant, ce script ajuste les vibrations à la vitesse
et utilise un historique de 24 observations pour l’échauffement. Les seuils
sont choisis ensemble sur les mêmes fenêtres de validation que la forêt
enrichie. Un épisode continu compte comme une alerte par capteur. Les
fausses alertes sont additionnées par détecteur pour établir le taux global.
Les scores, seuils et résultats figurent dans
`datasets/processed/maintenai-specialized-anomalies-v4/specialized_validation.json`.

### Tester les réglages figés

```powershell
.venv/Scripts/python.exe -m evaluation.evaluate_frozen_anomalies
```

Le script enregistre les seuils et les empreintes des modèles avant de
générer 100 sessions avec une graine distincte. La forêt enrichie et les
trois détecteurs spécialisés utilisent les mêmes fenêtres et leur seuil
fixé sur la validation. Le dossier `holdout/` contient la configuration
figée, les nouvelles sessions et le rapport. Ces sessions sont inédites
pour les modèles et suivent le même générateur synthétique.

### Contrôle sur vibrations réelles annotées

Le banc [BREAM de M. Öper](https://doi.org/10.5281/zenodo.22680719) fournit
des vibrations mesurées en mm/s et une condition annotée par enregistrement.
Le test utilise l’archive du [commit publié](https://github.com/merveoper/bream-thesis-dataset/tree/7713a2ae6d821ab9e43911727655578d37880fb9).

```powershell
.venv/Scripts/python.exe -m evaluation.evaluate_bream_vibration --archive CHEMIN_VERS_BREAM.zip --source-commit 7713a2ae6d821ab9e43911727655578d37880fb9 --output ../datasets/processed/maintenai-specialized-anomalies-v4/real/bream_vibration_metrics.json
```

Le script prend la dernière mesure observée à chaque point de la grille de
cinq secondes. Il calcule la référence vibratoire à partir des 36 premières
mesures d’un enregistrement sain réservé. L’écart de vitesse est nul pour le
banc à régime fixe. Le seuil et la règle de confirmation restent figés.
La détection se mesure par fichier, car le défaut est déjà présent au début
de chaque enregistrement annoté. Ce protocole évalue le canal vibration.
