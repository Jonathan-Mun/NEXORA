# core/agent_manager — Distribution & instances d'agents

Responsabilités :
- Découvrir et enregistrer les agents déclarés dans `agents/*/manifest.json`.
- Gérer des pools d'instances indépendants des modèles (ex: 3 instances Execution partageant le même modèle via Gateway).
- Distribuer les tâches prêtes en respectant les verrous de ressources.
- Gérer délais, reprises et annulations.
