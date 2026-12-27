# Phase 4 ML — Détection d’anomalies sur CORA F15

Le [manifeste des sessions](cora-f15-sessions.csv) fige la répartition avant l’entraînement ou le réglage d’Isolation Forest. Il s’appuie sur le [catalogue CORA v3.0](https://dataverse.csuc.cat/dataset.xhtml?persistentId=doi%3A10.34810%2FDATA2500&version=3.0) et le [protocole d’acquisition publié](https://pmc.ncbi.nlm.nih.gov/articles/PMC13254333/). Les identifiants Dataverse du CSV désignent les fichiers de signaux et leurs axes temporels.

## Périmètre

- Tous les lots utilisent CORA `F15_T`, avec une rampe de démarrage de 10 secondes et 20 secondes à la consigne de 15 Hz (900 tr/min). Chaque enregistrement dure 30 secondes.
- Les trois signaux retenus sont le courant C1, l’accélération vibratoire Vy et la vitesse mesurée en tr/min. La température est mesurée dans les acquisitions stationnaires, tandis que ces répétitions de démarrage couvrent trois signaux.
- L’étiquette décrit l’état du banc pendant l’enregistrement entier. Une session saine couvre 30 secondes annotées saines. Une session avec défaut apporte zéro seconde annotée saine et l’instant d’apparition du défaut est inconnu.
- Les acquisitions F5 et F50 ont déjà servi aux comparaisons exploratoires. Les signaux F15 réservés sont identifiés dans le catalogue et leurs valeurs n’ont pas été chargées pour cette répartition.

## Répartition figée

| Partition | Sessions entières | Durée saine annotée |
|---|---:|---:|
| Entraînement et référence | H, répétitions 1 et 2 | 60 s |
| Calibration du seuil | H, répétition 3 | 30 s |
| Test réservé | Répétitions 4 et 5 des neuf conditions, soit 2 sessions saines et 16 avec défaut | 60 s |
| Hors protocole | 22 sessions avec défaut des répétitions 1 à 3 | 0 s |
| Exclusion pour canal manquant | W25 et W75, répétition 1, sans fichier C1 | 0 s |

Les 18 sessions de test restent à l’écart de l’entraînement, du calcul de la référence, du choix des variables et du réglage du seuil. Les fichiers `TimeCu`, `TimeVi` et `TimeRPM` décrivent des axes temporels partagés au sein d’une condition. Ils ne représentent pas des enregistrements supplémentaires.

Lors de l’évaluation, compter les sessions saines qui déclenchent une alerte et les sessions avec défaut détectées, par type. Rapporter aussi la durée saine effectivement analysée après construction des fenêtres. Avec deux sessions saines et 60 secondes annotées au test, ce pilote ne permet pas d’estimer précisément un taux de fausses alertes par heure. Les acquisitions proviennent du même banc.
