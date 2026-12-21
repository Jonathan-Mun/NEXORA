# core/model_gateway — Passerelle universelle vers les modèles

Responsabilités :
- Point d'entrée unique pour Planner, Classifier, Vision, Execution, Investigator, Repair, Language, STT et TTS.
- Gérer des appels concurrents sans file globale unique (quotas par fournisseur/modèle).
- Tracer chaque appel avec `protocols/model_call.schema.json`.

Implémentation active : `python/src/pilote/gateway/`.
