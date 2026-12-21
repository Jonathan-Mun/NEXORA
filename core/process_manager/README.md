# core/process_manager — Moteur d'exécution système

L'implémentation active et testée vit dans `rust/crates/pilote-engine/` :
- Socket Unix multi-clients
- Exécution sans shell avec environnement minimal
- Journal SQLite WAL
- Progression en direct (`sudo askpass`)
- Annulation et arrêt d'urgence
