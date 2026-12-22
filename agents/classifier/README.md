# Module Agent : Classificateur (pièce maîtresse)

- **Identifiant** : `classifier`
- **Responsable** : Jonathan
- **Statut** : `implemented`
- **Rôle modèle** : `classifier`
- **Contrats partagés** : `plan.schema.json`, `task.schema.json`, `model_call.schema.json`

## Rôle

Analyse la demande utilisateur + le contexte de session, produit un JSON strict (`order`, `chat`, `mixed`, `investigate`, `confirmation`, `cancel`, `correction`, `emergency_stop`) et détermine les modules cibles (`route_to_module`).

## Règle d'isolation

Ce module ne doit **jamais** importer un autre agent directement.
Toute communication passe par les contrats de `protocols/` et le `Model Gateway`.

## Tester ce module seul

```bash
# Tests unitaires isolés
python -m pytest agents/classifier/test_agent.py -q

# Chat interactif dédié à cet agent
tools/dev.sh chat-agent classifier

# Test ponctuel en ligne de commande
python -m pilote.agents.standalone --agent classifier --text "Stop !" --offline
```
