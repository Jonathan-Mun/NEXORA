# Avancement du projet NEXORA

Dernière mise à jour : 2026-12-21

## Résumé

- Modules implémentés : 6 / 13
- Modules partiels (en cours de modularisation) : 4
- Modules planifiés / stubs prêts : 3

Ce qui est déjà solide et validé dans le dépôt : le **Garde déterministe Rust** (`pilote-guard`), le **moteur d'exécution Rust** (`pilote-engine` avec socket Unix, journal SQLite WAL, sudo askpass et arrêt d'urgence), ainsi que les agents **exécution/chemins**, **enquêteur**, **réparation** et **langage**.

## Tableau des modules

| Module | Langage | Statut | Responsable | Chemin cible | Contrats partagés |
| --- | --- | --- | --- | --- | --- |
| Protocoles & Schémas partagés | Protocoles | Partiel / En cours | Partagé | `protocols/` | `task.schema.json`, `result.schema.json`, `model_call.schema.json`, `plan.schema.json` |
| Garde & Permissions déterministes | Rust | Implémenté | Jonathan | `core/permissions/` | `task.schema.json`, `config/commands.toml` |
| Moteur d’exécution Rust | Rust | Implémenté | Jonathan | `core/process_manager/` | `task.schema.json`, `result.schema.json`, `events.schema.json` |
| Planner Engine & Planning Loop | Rust | Partiel / En cours | Jonathan | `core/planner/` | `plan.schema.json`, `task.schema.json`, `result.schema.json` |
| Model Gateway (multi-appels) | Python | Partiel / En cours | Partagé | `core/model_gateway/` | `model_call.schema.json`, `config/models.toml` |
| Classificateur (pièce maîtresse) | Python | Partiel / En cours | Jonathan | `agents/classifier/` | `plan.schema.json`, `task.schema.json`, `model_call.schema.json` |
| Agent d’exécution & normalisation | Python | Implémenté | Jonathan | `agents/execution/` | `task.schema.json`, `result.schema.json` |
| Agent Enquêteur (multi-étapes) | Python | Implémenté | Partenaire | `agents/investigator/` | `task.schema.json`, `result.schema.json`, `model_call.schema.json` |
| Agent de Réparation | Python | Implémenté | Partenaire | `agents/repair/` | `result.schema.json`, `model_call.schema.json` |
| Agent de Langage (conversation) | Python | Implémenté | Partenaire | `agents/language/` | `messages.schema.json`, `model_call.schema.json` |
| Module Vision & Capture (C++) | C++ | Planifié / Stub | Partenaire | `multimedia/vision/` | `vision_roi.schema.json`, `result.schema.json`, `task.schema.json` |
| Pipeline Audio (STT / TTS) | Python | Planifié / Stub | Libre | `multimedia/audio/` | `events.schema.json`, `messages.schema.json` |
| Interface Graphique (TypeScript) | TypeScript | Planifié / Stub | Partenaire | `interface/frontend/` | `task.schema.json`, `result.schema.json`, `model_call.schema.json`, `events.schema.json` |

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

1. Appliquer la mise à jour modulaire (`apply_nexora_modular_update.sh`) pour figer les contrats partagés entre Rust, Python, C++ et TypeScript.
2. Vérifier chaque agent individuellement avec `python -m pilote.agents.standalone --agent <nom>` ou depuis le Studio Modulaire.
3. Attaquer le **Classificateur** (pièce maîtresse) : affiner le routage multi-tâches, le contexte de session, l'évaluation sur `tests/fixtures/classifier_cases.jsonl` et l'intégration vers la **Planning Loop** Rust.
