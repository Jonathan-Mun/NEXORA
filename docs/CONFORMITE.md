# Conformité au cahier des charges NEXORA v1.0

Audit (phase 0) du 2026-12-24 sur la branche `feat/nexora-V1_0_architecture`. Statuts du §87 : Validée, Partiellement validée, Non validée, Bloquée, Non testée. « Validée » = couverte par un test automatique reproductible dans ce dépôt ; un test simulé (`dry_run`, faux exécuteur) ne vaut pas validation réelle.

| § | Exigence | État actuel | Défaut | Correction | Statut |
| --- | --- | --- | --- | --- | --- |
| 13 | DAG, cycles, parallélisme, isolation d'échec, retries | `core-rust` Scheduler, tests `core_tests.rs` | pas de reprise après redémarrage testée | test de reprise SQLite | Validée (sauf reprise) |
| 14 | États d'opération | `pending`..`failed` dans le schéma | `awaiting_confirmation`, `partially_completed`, `unknown` partiels | aligner l'énumération | Partiellement validée |
| 50-55 | Garde indépendant du modèle | `pilote-guard` + `PermissionGuard` | actions inconnues autorisées par défaut | **corrigé** : refus par défaut, liste `SAFE_ACTIONS`, `move_file` en confirmation | Validée (test `unknown_actions_are_blocked_by_default`) |
| 52 | Contrôle des chemins à l'accès réel (liens symboliques, courses) | résolution sous `$HOME` côté Python | contrôle avant, pas au moment de l'accès | ouvrir avec `O_NOFOLLOW` côté Rust | Non validée |
| 38 | Exécution de commandes sous contrôle du Garde | Garde évalue la commande | `terminal.run_command` exécute la chaîne brute avec `shell=True`, pas l'argv résolu | exécuter l'argv résolu par le Garde | Non validée (risque ouvert) |
| 39 | Sudo contrôlé | zenity (pile historique) ; `/dev/tty` en V1 | V1 ne passe pas par le helper | reprendre le mécanisme zenity | Partiellement validée |
| 58, 62 | Résultat normalisé, pas de succès sans preuve | `ok/verified` | pas de `status`, `operation_id`, `duration_ms` | **corrigé** : `normalize_result` (success / unknown / failed / blocked) | Validée (`test_v1_conformite.py`) |
| 76-78 | Protocole versionné | NDJSON `id`/`method` | pas de version | **corrigé** : champ `protocol`, version inconnue refusée | Validée côté Python ; Rust n'envoie pas encore la version |
| 70-72 | Multi-modèles, fallback | `FallbackLLMRouter`, 4 fournisseurs | DeepSeek en tête partout, pas de routage par complexité, fallback silencieux vers un modèle plus faible | décider la politique, router par rôle | Partiellement validée |
| 54 | Contenu Web non fiable, injection de prompt | non traité explicitement | aucun test | ajouter tests d'injection sur `browser.research` | Non testée |
| 16 | Gestionnaire de fichiers | `find_files`, filtres, corbeille, déplacement | pas d'index, pas de recherche par contenu ni doublons | indexation SQLite | Partiellement validée |
| 17-18 | Lecture/édition de documents | CSV seulement | PDF, DOCX, ODT, édition absents | module documents | Non validée |
| 20-22 | Applications, fenêtres | `launch_app`, détection PATH/Snap/Flatpak | pas de fermeture, pas de fenêtres | `app.close`, `window.*` (X11) | Partiellement validée |
| 23-33 | Browser Agent | pile historique (CDP/Brave), YouTube, recherche | V1 n'a pas de DOM/onglets | brancher `browser_driver` dans V1 | Partiellement validée |
| 34-44 | Système, réseau, Bluetooth, audio | CPU, volume, `run_command` | pas de services, journaux, Wi-Fi, Bluetooth dédiés | outils ciblés | Non validée |
| 45-46 | Python / développement | `git_status` | pas d'environnements Python, pas d'exécution de tests | outils `python.*` | Non validée |
| 47-49 | Mémoire, historique | historique de 8 tours, rapports SQLite | pas de préférences | table de préférences | Partiellement validée |
| 60-63 | Vérification indépendante | `verified` par outil | preuves non structurées | champ `evidence` | Partiellement validée |
| 64-69 | Synthèse honnête | `synthesize_report` sans invention | pas de tableaux, progression | formateurs | Partiellement validée |
| 79-87 | Tests | Python 189 réussis, Rust passent, 46 tests d'agents | pas de tests de bout en bout réels ni de non-régression étiquetée | dossier `tests/e2e`, `tests/security` | Partiellement validée |
| 98 | Vision exclue du périmètre initial | `cpp/vision` existe | contradiction avec la phase ultérieure | à garder isolé, hors chemin critique | Validée (isolée) |

## Ordre recommandé

1. Exécuter l'argv résolu par le Garde (§38, §17 des principes).
2. Contrôle des chemins à l'accès (§52) et tests de sécurité du §84.
3. Documents PDF/DOCX et recherche par contenu (§16-18).
4. Outils système ciblés : services, journaux, Wi-Fi, Bluetooth, audio (§34-44).
5. Reprise après redémarrage et tests de bout en bout (§85).

## Retour arrière

Chaque changement est un commit séparé : `git revert <commit>`.
