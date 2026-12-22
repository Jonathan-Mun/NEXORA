# Avancement du projet NEXORA

Dernière mise à jour : 2026-12-22

## Résumé

- Modules implémentés : 8 / 13
- Modules partiels (en cours de modularisation) : 4
- Modules planifiés / stubs prêts : 1

Ce qui est validé dans le dépôt :
- **Architecture modulaire déployée** : 7 modules agents isolés (`agents/{classifier,execution,investigator,repair,language,vision,browser}/`), noyau `core/`, `multimedia/vision/` C++ (`libnexora_vision_stub.a` compilée), `data/result_processor/`, `interface/frontend/`, registre dynamique et CLI (`tools/dev.sh agents|test-agent|chat-agent|new-agent`).
- **Garde & moteur Rust** : `pilote-guard` + `pilote-engine` + `pilote-core` (`serde`/`serde_json`) — **55 tests Rust passés**.
- **Tests Python & contrats** : **123 tests Python passés** (4 ignorés), **14/14 exemples de schémas JSON valides/invalides OK**, et **6/6 tests isolés** pour `agents/classifier/`.
- **Classificateur v2.2 (module indépendant terminé)** : benchmark `groq` (`gpt-oss-20b`) **44/50 (88 %)** vs `groq_strong` (`gpt-oss-120b`) **47/51 (92 %)** en v1, puis **27/29 (93 %)** avant quota 429 en v2 ; v2.2 validée en réel sur volume relatif (`delta: -10`), `vision_task`, `repair_task` et enchaînement Chess.com multi-étapes (`t1 → t2 → t3` avec `requires_confirmation: true` sur compte Google).

## Tableau des modules

| Module | Langage | Statut | Responsable | Chemin cible | Contrats partagés |
| --- | --- | --- | --- | --- | --- |
| Protocoles & Schémas partagés | Protocoles | Implémenté | Partagé | `protocols/` | `task.schema.json`, `result.schema.json`, `model_call.schema.json`, `plan.schema.json` |
| Garde & Permissions déterministes | Rust | Implémenté | Jonathan | `core/permissions/` | `task.schema.json`, `config/commands.toml` |
| Moteur d’exécution Rust | Rust | Implémenté | Jonathan | `core/process_manager/` | `task.schema.json`, `result.schema.json`, `events.schema.json` |
| Planner Engine & Planning Loop | Rust | Partiel / En cours | Jonathan | `core/planner/` | `plan.schema.json`, `task.schema.json`, `result.schema.json` |
| Model Gateway (multi-appels) | Python | Partiel / En cours | Partagé | `core/model_gateway/` | `model_call.schema.json`, `config/models.toml` |
| Classificateur (pièce maîtresse) | Python | Implémenté | Jonathan | `agents/classifier/` | `plan.schema.json`, `task.schema.json`, `model_call.schema.json` |
| Agent d’exécution & normalisation | Python | Implémenté | Jonathan | `agents/execution/` | `task.schema.json`, `result.schema.json` |
| Agent Enquêteur (multi-étapes) | Python | Implémenté | Partenaire | `agents/investigator/` | `task.schema.json`, `result.schema.json`, `model_call.schema.json` |
| Agent de Réparation | Python | Implémenté | Partenaire | `agents/repair/` | `result.schema.json`, `model_call.schema.json` |
| Agent de Langage (conversation) | Python | Implémenté | Partenaire | `agents/language/` | `messages.schema.json`, `result.schema.json`, `model_call.schema.json` |
| Module Vision & Capture (C++) | C++ | Partiel / En cours | Partenaire | `multimedia/vision/` | `vision_roi.schema.json`, `result.schema.json`, `task.schema.json` |
| Pipeline Audio (STT / TTS) | Python | Planifié / Stub | Libre | `multimedia/audio/` | `events.schema.json`, `messages.schema.json` |
| Interface Graphique (TypeScript) | TypeScript | Partiel / En cours | Partenaire | `interface/frontend/` | `task.schema.json`, `result.schema.json`, `model_call.schema.json`, `events.schema.json` |

## Répartition d'équipe

### Jonathan
- Garde & Permissions déterministes (`core/permissions/`)
- Moteur d’exécution Rust (`core/process_manager/`)
- Planner Engine & Planning Loop (`core/planner/`)
- Classificateur (pièce maîtresse) (`agents/classifier/`)
- Agent d’exécution & normalisation (`agents/execution/`)

### Partenaire
- Agent Enquêteur (multi-étapes) (`agents/investigator/`)
- Agent de Réparation (`agents/repair/`)
- Agent de Langage (conversation) (`agents/language/`)
- Module Vision & Capture (C++) (`multimedia/vision/`)
- Interface Graphique (TypeScript) (`interface/frontend/`)

### Partagé (synchronisation obligatoire avant modification)
- Protocoles & Schémas partagés (`protocols/`)
- Model Gateway (multi-appels) (`core/model_gateway/`)

## Prochaine étape prioritaire

1. Relancer `python tools/eval_classifier.py llm groq_strong` après réinitialisation du quota gratuit Groq pour figer le score officiel de la **v2.2** sur les 51 cas.
2. Ajouter à `tests/fixtures/classifier_cases.jsonl` des cas dédiés à `vision_task`, `browser_task`, `repair_task` et `set_volume.delta`.
3. Connecter les modules suivants au plan de `dispatch` du Classificateur : `delta` dans `agents/execution/`, boucle DAG dans `core/planner/`, implémentation de `agents/browser/` et capture réelle dans `multimedia/vision/` (C++).
4. Fusionner la branche `feat/architecture-modulaire-classifier-v2` dans `main` une fois `tools/dev.sh check` validé.
