# Module Agent : Agent de Langage

- **Identifiant** : `language`
- **Responsable** : Partenaire
- **Statut** : `implemented`
- **Rôle modèle** : `language`
- **Contrats partagés** : `messages.schema.json`, `model_call.schema.json`

## Rôle

Produit des réponses conversationnelles courtes en français naturel (compatibles TTS) sans jamais prétendre avoir exécuté une action.

## Règle d'isolation

Ce module ne doit **jamais** importer un autre agent directement.
Toute communication passe par les contrats de `protocols/` et le `Model Gateway`.

## Tester ce module seul

```bash
# Tests unitaires isolés
python -m pytest agents/language/test_agent.py -q

# Chat interactif dédié à cet agent
tools/dev.sh chat-agent language

# Test ponctuel en ligne de commande
python -m pilote.agents.standalone --agent language --text "Tu peux créer des fichiers ?" --offline
```
