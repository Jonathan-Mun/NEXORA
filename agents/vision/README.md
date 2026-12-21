# Module Agent : Vision Agent (interface C++ / Python)

- **Identifiant** : `vision`
- **Responsable** : Partenaire
- **Statut** : `planned`
- **Rôle modèle** : `vision`
- **Contrats partagés** : `vision_roi.schema.json`, `result.schema.json`, `task.schema.json`

## Rôle

Prépare le découpage ROI et reçoit les captures/buffers du module natif C++ (`multimedia/vision/`). Aucun appel direct à la capture depuis Python.

## Règle d'isolation

Ce module ne doit **jamais** importer un autre agent directement.
Toute communication passe par les contrats de `protocols/` et le `Model Gateway`.

## Tester ce module seul

```bash
# Tests unitaires isolés
python -m pytest agents/vision/test_agent.py -q

# Chat interactif dédié à cet agent
tools/dev.sh chat-agent vision

# Test ponctuel en ligne de commande
python -m pilote.agents.standalone --agent vision --text "Localise la barre d'adresse de Firefox" --offline
```
