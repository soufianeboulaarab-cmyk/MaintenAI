# Phase 4 ML — Protocole Isolation Forest sur SKAB

L’inventaire couvre les 35 CSV officiels de [SKAB v0.9](https://github.com/waico/SKAB/tree/b2c0d46c2971dcbfe71e26087b6d231998bb91c2/data). Le [manifeste des sessions](skab-sessions.csv) fixe la partition de chaque CSV et enregistre son empreinte SHA-256. Les valeurs des capteurs ont servi aux contrôles de format et de validité. Les partitions ont été choisies sur les dates, les chevauchements d’horodatage et les familles d’essais.

## Signaux et annotations

| Colonne | Mesure |
|---|---|
| `Accelerometer1RMS`, `Accelerometer2RMS` | Accélération vibratoire RMS, en g |
| `Current` | Courant du moteur, en A |
| `Pressure` | Pression après la pompe, en bar |
| `Temperature` | Température du corps du moteur, en °C |
| `Thermocouple` | Température du fluide, en °C |
| `Voltage` | Tension du moteur, en V |
| `Volume Flow RateRMS` | Débit, en L/min. Le README officiel l’appelle `RateRMS`. |

`datetime` fournit l’horodatage. Dans les 34 fichiers annotés, `anomaly` vaut 0 pour une observation saine et 1 pour une observation anormale. `changepoint` signale des changements de régime annotés, dont plusieurs peuvent figurer dans le même fichier. Le fichier `anomaly-free/anomaly-free.csv` est déclaré sain dans le corpus et ne contient pas ces deux colonnes.

## Sessions réservées

| Partition | Sessions entières | Exposition saine avant la première anomalie | Exposition saine totale |
|---|---|---:|---:|
| Entraînement | `anomaly-free/anomaly-free.csv`, le 8 février 2020 | 2 h 46 min | 2 h 46 min |
| Calibration | `other/1.csv`, `other/2.csv`, `other/4.csv`, le 1er mars 2020 | 25 min 29 s | 30 min 35 s |
| Test réservé | `valve1/0.csv` à `valve1/15.csv`, `valve2/0.csv` à `valve2/3.csv`, le 9 mars 2020 | 3 h 19 min 30 s | 4 h 15 min 41 s |

Onze fichiers restent hors protocole. Dix fichiers `other` appartiennent à la même journée que la référence saine, dont `other/5.csv` qui chevauche la référence. Le dernier, `other/3.csv`, chevauche deux sessions de calibration. Les fichiers retenus ne se chevauchent pas. Le test porte sur deux familles d’essais de vannes recueillis le même jour sur le même banc.

## Mesure des fausses alertes

- Entraîner Isolation Forest sur le fichier sain. Régler le seuil et la confirmation des alertes uniquement avec les trois sessions de calibration. Ne jamais construire de fenêtre qui traverse deux fichiers ou une interruption de plus de deux secondes.
- Compter la durée saine à partir des horodatages. Un intervalle entre deux mesures contribue à l’exposition si les deux mesures sont saines et que l’intervalle dure au plus deux secondes. Les durées du tableau précèdent le retrait des fenêtres de démarrage du détecteur.
- Pour le taux principal, compter une fausse alerte par début d’épisode avant la première anomalie annotée. Diviser ce nombre par les heures saines effectivement évaluées dans ces préfixes. Présenter aussi la mesure sur tous les intervalles annotés sains, qui incluent les périodes de retour au régime normal.
- Rapporter les sessions avec anomalie détectées par famille, les épisodes de fausse alerte, le nombre de sessions saines avant anomalie affectées, le temps passé en alerte et le délai à partir du premier point anormal annoté.
