# Module Agent : Agent d'exécution (v2)

- **Identifiant** : `execution`
- **Responsable** : Jonathan
- **Statut** : `implemented`
- **Rôle modèle** : `execution`
- **Contrats partagés** : `task.schema.json`, `result.schema.json`, `plan.schema.json`

## Rôle

Prend en charge les 10 actions système (dont set_volume percent/delta), pré-contrôle aligné Garde Rust, dry-run en standalone et needs_info si paramètre manquant.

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
python -m pilote.agents.standalone --agent execution --text "baisse le volume de 15%" --offline
```
