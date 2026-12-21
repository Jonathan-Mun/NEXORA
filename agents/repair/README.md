# Module Agent : Agent de Réparation

- **Identifiant** : `repair`
- **Responsable** : Partenaire
- **Statut** : `implemented`
- **Rôle modèle** : `repair`
- **Contrats partagés** : `result.schema.json`, `model_call.schema.json`

## Rôle

Diagnostique un échec d'exécution (d'abord par règles déterministes instantanées, puis par modèle IA) et propose au plus 3 étapes soumises au Garde.

## Règle d'isolation

Ce module ne doit **jamais** importer un autre agent directement.
Toute communication passe par les contrats de `protocols/` et le `Model Gateway`.

## Tester ce module seul

```bash
# Tests unitaires isolés
python -m pytest agents/repair/test_agent.py -q

# Chat interactif dédié à cet agent
tools/dev.sh chat-agent repair

# Test ponctuel en ligne de commande
python -m pilote.agents.standalone --agent repair --text "dpkg was interrupted" --offline
```
