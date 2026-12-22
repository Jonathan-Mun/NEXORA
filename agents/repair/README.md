# Module Agent : Agent de Réparation (v2)

- **Identifiant** : `repair`
- **Responsable** : Partenaire
- **Statut** : `implemented`
- **Rôle modèle** : `repair`
- **Contrats partagés** : `result.schema.json`, `model_call.schema.json`

## Rôle

Règles déterministes étendues (dpkg, verrou apt, ModuleNotFoundError, disque plein, port occupé, permission denied, DNS, git), filtre anti-rm, max 3 étapes, needs_info et délégation IA.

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
