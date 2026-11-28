# Contribuer à MaintenAI

1. Partir de `main` à jour et ouvrir une branche courte, par exemple `feat/readiness`.
2. Exécuter les vérifications du composant modifié et ajouter la migration lorsque le schéma change.
3. Ouvrir une pull request. Désigner un membre concerné par le changement pour relire.
4. Fusionner après revue et réussite des contrôles applicables.

Sur GitHub, configurer la protection de `main` selon les possibilités du dépôt. Demander une revue et rendre obligatoires les jobs `frontend`, `backend`, `ml` et `docker` après leur première exécution. Pour un changement de contrat, faire relire par les producteurs et consommateurs concernés.
