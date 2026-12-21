# core/planner — Planner Engine & Planning Loop

Responsabilités :
- Recevoir la demande et le contexte depuis Input Manager.
- Appeler le modèle Planner via `core/model_gateway/`.
- Valider le plan (`plan_validator.rs`), construire le graphe de dépendances (`dependency_manager.rs`).
- Relancer un appel modèle si les résultats intermédiaires exigent une correction (`planning_loop.rs`).
- Limiter le nombre d'appels, la profondeur, le temps et le budget.

Transition depuis l'existant : la logique actuelle est dans `python/src/pilote/agents/brain.py` et migrera progressivement vers `rust/crates/pilote-core/`.

Note Cargo : vérifier que `rust/crates/pilote-core/Cargo.toml` déclare `serde = { version = "1", features = ["derive"] }` et `serde_json = "1"` avant de compiler `contracts.rs`.
