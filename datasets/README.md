# Jeux de données

`fixtures/telemetry.csv` est un échantillon synthétique construit pour vérifier l’exploration. Il contient une température manquante volontairement. `raw/` reçoit les sources publiques ou simulées. `processed/` contient les dérivés. Les deux répertoires ignorent les données locales.

Pour chaque source ajoutée, noter la référence, la date d’acquisition, les conditions d’utilisation et l’empreinte du fichier. Les données AI4I, C-MAPSS et CWRU sont conservées dans des répertoires séparés.

## Sessions réelles annotées à quatre signaux

Copier les deux modèles CSV de `datasets/templates/` dans `datasets/raw/`
avant de les remplir. Utiliser une virgule comme séparateur, un point
décimal et des horodatages avec fuseau, de préférence en UTC avec `Z`.

1. Exporter une ligne toutes les cinq secondes et par session, avec les
   quatre mesures synchronisées : température du moteur en °C, vitesse
   de vibration RMS en mm/s, courant RMS en A et vitesse de rotation en
   tr/min. Garder un identifiant de session distinct par enregistrement
   et un identifiant stable par machine. Documenter le capteur, son
   emplacement et le régime de fonctionnement dans la fiche de collecte.
2. Garder les 61 premières mesures confirmées normales pour établir la
   référence et laisser le temps de construire les fenêtres du modèle.
   Enregistrer des sessions entièrement normales et des sessions avec
   incidents observés. Attribuer l’étiquette avec une preuve indépendante
   des prédictions, par exemple une référence d’intervention ou de journal
   d’essai supervisé.
3. Couvrir chaque session avec des intervalles contigus, début inclus et
   fin exclue. La dernière fin vaut le dernier horodatage plus 5 secondes.
   Les conditions prises en charge sont `normal`, `current`, `vibration`
   et `overheating`. Utiliser ce protocole sur les événements à une seule
   étiquette et séparés par une période normale. Une période incertaine
   doit être résolue avant d’inclure sa session dans ce benchmark.

Depuis `ml-service`, avec les artefacts des détecteurs figés présents :

~~~powershell
.venv/Scripts/python.exe -m evaluation.evaluate_real_sessions --measurements ../datasets/raw/real_measurements.csv --annotations ../datasets/raw/real_annotations.csv
~~~

Le script vérifie la cadence, la couverture des annotations et les
empreintes des modèles. Il applique les seuils figés et produit
`annotated.csv` et `real_metrics.json` dans
`datasets/processed/maintenai-specialized-anomalies-v4/real_sessions/`.
Le délai est calculé depuis la première mesure comprise dans l’intervalle
anormal. Les conditions absentes des enregistrements ne figurent pas dans
les métriques par scénario.

## Essai réel CORA F50

Le [jeu CORA](https://doi.org/10.34810/DATA2500) fournit quatre essais
stationnaires retenus pour ce pilote. H est sain, BD correspond au défaut
de roulement, U au balourd et M au désalignement. Le
[`script`](../ml-service/evaluation/evaluate_cora.py) applique les modèles
et seuils figés aux huit premières minutes de chaque essai.

Les blocs de cinq secondes utilisent la moyenne de T1, le courant RMS de
C1 et la vitesse vibratoire RMS dérivée de l’accélération Vy après
suppression des fréquences sous 5 Hz. Pour la vitesse de rotation, le
script prend la dernière mesure disponible à la fin du bloc. Les 36
premiers blocs sains servent à calculer la référence. L’évaluation commence
après cette période et la construction des fenêtres.

Les défauts sont annotés par enregistrement. Le temps de première alerte
est compté depuis le début de l’enregistrement. Il ne représente pas le
délai depuis un début de panne annoté. Le rapport
`cora_f50_metrics.json` contient le protocole, les empreintes des extraits
et les résultats par essai et par détecteur.

## Calibration CORA F50 et test F5

Le script `evaluation.calibrate_cora` fixe chaque seuil au 99e percentile
des scores des quinze premières minutes de l’essai sain F50, après
établissement de la référence et construction des fenêtres. Les modèles
et la confirmation de deux dépassements sur trois sont conservés. À F5,
les 36 premiers blocs sains donnent la référence locale. Les seuils sont
comparés sur les huit premières minutes des essais H, HB, M, OB, W25 et
W75. U et W50 n’ont pas de fichier RPM. Pour BD, le fichier RPM est
identique au vecteur de temps RPM.

Depuis `ml-service`, avec les extraits CORA dans deux dossiers séparés et
les artefacts figés présents :

~~~powershell
.venv/Scripts/python.exe -m evaluation.calibrate_cora --calibration-dir <dossier-F50> --test-dir <dossier-F5> --output-dir ../datasets/processed/maintenai-specialized-anomalies-v4/real/cora_calibration
~~~

Le script produit `cora_f50_calibrated_thresholds.json` avant la lecture
des signaux F5, puis `cora_f5_test.json` avec les épisodes d’alerte par
essai et les empreintes des extraits utilisés.

## Comparaison des caractéristiques spectrales CORA

`evaluation.compare_cora_spectral` réentraîne deux Isolation Forest sur
les mêmes fenêtres saines F50. Le premier reprend les 17 variables
existantes, dont le résidu de courant. Le second ajoute cinq fractions
de puissance du courant C1 et quatre fractions de puissance de
l’accélération Vy. Chaque bloc de cinq secondes est centré et pondéré
par une fenêtre de Hann avant calcul du spectre. Les bandes du courant
sont exprimées en multiples du pic de C1 entre 2 et 100 Hz. Celles de
la vibration sont exprimées en multiples de la vitesse de l’arbre. On
compare la moyenne glissante des fractions à la médiane du début sain.

Les seuils au 95e percentile sont calculés sur la fin de l’essai sain F50.
Les fenêtres d’entraînement et de calibration ne partagent aucune mesure.
Les deux modèles appliquent la même confirmation de deux dépassements sur
trois et la même référence locale saine à F5. Les six essais F5 ont déjà
été analysés lors du test précédent et servent à une comparaison exploratoire.

~~~powershell
.venv/Scripts/python.exe -m evaluation.compare_cora_spectral --f50-dir <dossier-F50> --f5-dir <dossier-F5> --output ../datasets/processed/maintenai-specialized-anomalies-v4/real/cora_spectral_comparison.json
~~~

## Isolation Forest à régime égal sur CORA F50

`evaluation.evaluate_cora_same_regime` utilise les 17 variables du modèle
sans spectre. Sur les trente premières minutes de l’essai sain, les
minutes 0 à 3 servent à la référence, 3 à 12 à l’entraînement, 12 à 20 au
réglage du seuil au 95e percentile et 20 à 30 au test. Les fenêtres
retenues restent dans leur bloc chronologique, y compris la mesure RPM
la plus ancienne utilisée. Les trois blocs partagent la référence et
proviennent du même enregistrement.

Le test avec défaut porte sur les huit premières minutes des essais BD,
HB, M et U, avec la même référence saine et le même seuil. Il conserve
la confirmation de deux dépassements sur trois. La première alerte est
datée depuis le début de l’enregistrement.

~~~powershell
.venv/Scripts/python.exe -m evaluation.evaluate_cora_same_regime --healthy-dir <dossier-F50-sain-30-min> --fault-dir <dossier-F50-defauts-8-min> --output ../datasets/processed/maintenai-specialized-anomalies-v4/real/cora_f50_same_regime.json
~~~

## Comparaison supervisée sur les répétitions CORA

Les essais de démarrage fournissent cinq répétitions par état à F50 et
F5. La comparaison utilise le courant C1, l’accélération Vy et la vitesse
RPM. La température n’est pas incluse dans ces essais. On extrait trois
fenêtres de dix secondes des secondes 10 à 30 et on prend le score
médian par enregistrement. Les deux Random Forest apprennent les
étiquettes binaires sain et défaut, avec et sans bandes fréquentielles.
Isolation Forest apprend sur les essais sains.

À F50 et à F5, chacun des cinq plis réserve une répétition entière de
chaque état pour le test, au sein du même régime. La répétition suivante fournit l’essai sain de
calibration et les trois autres servent à l’apprentissage. Le transfert
F50 vers F5 entraîne sur les répétitions F50 1 à 4 et calibre sur l’essai
sain F50 5. Dans cette comparaison de transfert, les cinq répétitions F5
sont réservées au test. Les étiquettes portent sur l’état de
l’enregistrement complet.

~~~powershell
.venv/Scripts/python.exe -m evaluation.compare_cora_supervised --raw-dir <dossier-des-fichiers-CORA-F50-et-F5-T> --output ../datasets/processed/maintenai-specialized-anomalies-v4/real/cora_supervised_comparison.json
~~~
