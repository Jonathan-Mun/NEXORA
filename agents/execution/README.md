# Module Agent : Agent d'exécution

- **Identifiant** : `execution`
- **Responsable** : Jonathan
- **Statut** : `implemented`
- **Rôle modèle** : `execution`
- **Contrats partagés** : `task.schema.json`, `result.schema.json`, `plan.schema.json`

## Rôle

Normalise les chemins Linux, construit un plan validé et délègue systématiquement l'exécution au Garde Rust (`pilote-guard`) et au moteur (`pilote-engine`).

## Règle d'isolation

Ce module ne doit **jamais** importer un autre agent directement.
Toute communication passe par les contrats de `protocols/` et le `Model Gateway`.

## Tester ce module seul

```bash
# Tests unitaires isolés
python -m pytest agents/execution/test_agent.py -q

# Chat interactif dédié à cet agent
tools/dev.sh chat-agent execution

# Test ponctuel en ligne de commande
python -m pilote.agents.standalone --agent execution --text "df -h" --offline
```
