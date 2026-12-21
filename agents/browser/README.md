# Module Agent : Browser Agent (nouveau module)

- **Identifiant** : `browser`
- **Responsable** : Libre
- **Statut** : `planned`
- **Rôle modèle** : `browser`
- **Contrats partagés** : `task.schema.json`, `result.schema.json`, `model_call.schema.json`

## Rôle

Module dédié à l'automatisation web contrôlée (navigation, lecture structurée, actions vérifiées). Isolé dès le départ pour être implémenté à part.

## Règle d'isolation

Ce module ne doit **jamais** importer un autre agent directement.
Toute communication passe par les contrats de `protocols/` et le `Model Gateway`.

## Tester ce module seul

```bash
# Tests unitaires isolés
python -m pytest agents/browser/test_agent.py -q

# Chat interactif dédié à cet agent
tools/dev.sh chat-agent browser

# Test ponctuel en ligne de commande
python -m pilote.agents.standalone --agent browser --text "Ouvre youtube.com et prépare une recherche" --offline
```
