# core/orchestrator — Écosystème & Communication inter-agents

Cette 3e branche relie **les 6 agents opérationnels** sans modifier ni `vision` ni `audio` :

```
Utilisateur -> classifier -> EcosystemOrchestrator (DAG + Bus d'événements)
                                  ├── execution     (actions système + pré-Garde)
                                  ├── browser       (open_url / browser_task sécurisé)
                                  ├── investigator  (diagnostic lecture seule)
                                  ├── repair        (handoff auto si execution échoue)
                                  ├── language      (reçoit verified_results uniquement)
                                  └── core-guard    (emergency_stop prioritaire)
```

## Garanties clés
- **Pause/reprise `needs_info`** : si un agent manque d'une donnée, l'orchestrateur pose la question, reprend la tâche exacte et enchaîne le reste du plan.
- **Confirmation humaine** : toute action `requires_confirmation` (ou jugée sensible par le pré-Garde / browser) attend `oui` / `non` avant d'exécuter.
- **Dépendances DAG** : si `t1` échoue ou est bloqué, les tâches dépendantes sont ignorées proprement (`skipped`).
- **Handoff `execution -> repair`** : un échec d'exécution déclenche automatiquement un diagnostic `repair` sûr (jamais exécuté sans confirmation).
- **Mémoire vérifiée** : `language` ne reçoit que les résultats marqués `verified_by_system=True`.
- **Vision & audio différés** : `vision` retourne proprement `skipped` sans bloquer le reste du plan.

## Tester
```bash
tools/dev.sh test-ecosystem
tools/dev.sh ecosystem --offline --show-events
tools/dev.sh ecosystem --show-events
```
