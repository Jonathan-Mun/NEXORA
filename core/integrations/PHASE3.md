# Phase 3 — Intégrations et Moteurs de Contrôle (NEXORA)

Implémente l'architecture modulaire définie dans la spécification Phase 3 :

```
Utilisateur -> Planner (registre de capacités) -> Execution Manager (permissions, dépendances, reprises bornées)
            -> Moteur spécialisé (browser / youtube / spotify / whatsapp / github)
            -> Résultat structuré vérifié (sans secrets) -> Synthèse naturelle -> Utilisateur
```

## Fichiers ajoutés
- `python/src/pilote/integrations/contracts.py` — `Capability`, `IntegrationTask`, `IntegrationResult`, `evaluate_permission`, `sanitize_for_llm`
- `python/src/pilote/integrations/registry.py` — `IntegrationRegistry`
- `python/src/pilote/integrations/manager.py` — `ExecutionManager`
- `python/src/pilote/integrations/browser_engine.py` — `BrowserEngine` (détection Brave Snap, CDP, profil persistant, onglets, DOM, sessions, formulaires sans mot de passe, téléchargements vérifiés, crochet Vision Bridge)
- `python/src/pilote/integrations/engines.py` — `YouTubeEngine`, `SpotifyEngine` (MPRIS/`playerctl`), `WhatsAppEngine` (brouillon `wa.me`), `GitHubEngine` (REST API réelle)
- `python/src/pilote/integrations/planner.py` — `Phase3Planner`
- `python/src/pilote/integrations/cli.py` — test autonome moteur par moteur
- `tests/unit/test_phase3.py` — suite de tests complète

## Commandes
```bash
tools/dev.sh test-phase3
tools/dev.sh phase3-status
tools/dev.sh phase3-caps
tools/dev.sh test-engine github --task search_repositories --params '{"query":"playwright"}'
```
