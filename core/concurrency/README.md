# core/concurrency — Gestion centralisée de la concurrence

Règles :
- Lecture indépendante : parallélisme autorisé.
- Modification de ressources distinctes : parallélisme généralement autorisé.
- Modification d'une même ressource : verrouillage exclusif via `ResourceLockTable` (`rust/crates/pilote-core/src/resource_locks.rs`).
- Les limites d'appels IA sont gérées séparément des limites d'exécution système.
