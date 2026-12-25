# Conformité au cahier des charges NEXORA v1.0

Audit (phase 0) du 2026-12-24 sur la branche `feat/nexora-V1_0_architecture`. Statuts du §87 : Validée, Partiellement validée, Non validée, Bloquée, Non testée. « Validée » = couverte par un test automatique reproductible dans ce dépôt ; un test simulé (`dry_run`, faux exécuteur) ne vaut pas validation réelle.

| § | Exigence | État actuel | Défaut | Correction | Statut |
| --- | --- | --- | --- | --- | --- |
| 13 | DAG, cycles, parallélisme, isolation d'échec, retries | `core-rust` Scheduler, tests `core_tests.rs` | pas de reprise après redémarrage testée | test de reprise SQLite | Validée (sauf reprise) |
| 14 | États d'opération | `pending`..`failed` dans le schéma | `awaiting_confirmation`, `partially_completed`, `unknown` partiels | aligner l'énumération | Partiellement validée |
| 50-55 | Garde indépendant du modèle | `pilote-guard` + `PermissionGuard` | actions inconnues autorisées par défaut | **corrigé** : refus par défaut, liste `SAFE_ACTIONS`, `move_file` en confirmation | Validée (test `unknown_actions_are_blocked_by_default`) |
| 52 | Contrôle des chemins (liens symboliques, traversée, dossiers secrets) | `_safe_home_path` résout les liens puis vérifie `$HOME` | fenêtre de course entre vérification et accès | `O_NOFOLLOW` côté Rust | Partiellement validée (tests de lien symbolique, traversée, `.ssh` ; course non testée) |
| 38 | Exécution de commandes sous contrôle du Garde | Garde évalue la commande | — | **corrigé** : Rust injecte l'argv résolu (`_resolved`), Python l'exécute sans shell et refuse toute commande non résolue ; timeout configurable ; sans `--execute` aucune exécution | Validée (tests Rust `guard_resolves_exact_argv...` et Python `test_run_command_*`) |
| 38 | Scripts complexes | commande unique seulement | pas de scripts multi-lignes | **ajouté** : `system.run_script` (bash, sh, python3), confirmation obligatoire, script conservé dans `~/.nexora/scripts` | Validée (tests) ; test réel sous `--execute` non fait |
| 39 | Sudo contrôlé | zenity (pile historique) ; `/dev/tty` en V1 | V1 ne passe pas par le helper | reprendre le mécanisme zenity | Partiellement validée |
| 58, 62 | Résultat normalisé, pas de succès sans preuve | `ok/verified` | pas de `status`, `operation_id`, `duration_ms` | **corrigé** : `normalize_result` (success / unknown / failed / blocked) | Validée (`test_v1_conformite.py`) |
| 76-78 | Protocole versionné | NDJSON `id`/`method` | pas de version | **corrigé** : champ `protocol`, version inconnue refusée | Validée côté Python ; Rust n'envoie pas encore la version |
| 70-72 | Multi-modèles, fallback | `FallbackLLMRouter`, 4 fournisseurs | DeepSeek en tête partout, pas de routage par complexité, fallback silencieux vers un modèle plus faible | décider la politique, router par rôle | Partiellement validée |
| 54 | Contenu Web non fiable, injection de prompt | **ajouté** : `untrusted.neutralize` retire les phrases d'instruction des extraits, prompt de synthèse traitant le Web comme données | filtrage par motifs, pas infaillible | liste de motifs à enrichir | Partiellement validée (tests unitaires) |
| 16 | Gestionnaire de fichiers | `find_files`, filtres, corbeille, déplacement ; **ajoutés** : `documents.search_content`, `files.duplicate_search` (taille puis SHA-256, rien supprimé) | pas d'index persistant, copie/renommage dédiés absents | indexation SQLite | Partiellement validée |
| 17 | Lecture de documents | **ajouté** : `documents.read` (txt, md, csv, pdf, docx, odt), pagination, PDF scanné signalé, fichier corrompu = échec explicite | OCR absent | OCR optionnel | Validée (txt, docx) ; PDF dépend de `pdftotext` ou `pypdf`, non testé ici |
| 18 | Édition de documents | `system.write_file` (confirmation) | pas d'édition ciblée ni de sauvegarde automatique | outil `document.edit` avec copie `.bak` | Non validée |
| 20-22 | Applications, fenêtres | `launch_app`, détection PATH/Snap/Flatpak ; **ajoutés** : `app.close` (vérifie la disparition), `system.window_list` (X11, `wmctrl`) | pas de focus/minimiser ; Wayland non supporté | `wmctrl`/`xdotool` | Partiellement validée |
| 23-33 | Browser Agent | pile historique (CDP/Brave), YouTube, recherche | V1 n'a pas de DOM/onglets | brancher `browser_driver` dans V1 | Partiellement validée |
| 34-44 | Système, réseau, Bluetooth, audio | **ajoutés** : batterie, stockage, processus (liste, signal vérifié), services, journaux, `network.status`, `bluetooth.status`, `audio.status` ; un outil ou une valeur absente = échec explicite | pas d'action sur services/Wi-Fi/Bluetooth (connexion, appairage) ; non testé sur matériel réel ici | actions avec confirmation | Partiellement validée |
| 45-46 | Python / développement | `git_status`, **ajoutés** `python.environment_list`, `python.package_check` | pas d'installation dans un venv ciblé | `python.package_install` avec confirmation | Partiellement validée |
| 47-49 | Mémoire, historique | historique de 8 tours, rapports SQLite | pas de préférences | table de préférences | Partiellement validée |
| 60-63 | Vérification indépendante | `verified` par outil | preuves non structurées | champ `evidence` | Partiellement validée |
| 64-69 | Synthèse honnête | `synthesize_report` sans invention | pas de tableaux, progression | formateurs | Partiellement validée |
| 79-87 | Tests | Python 210 réussis, Rust passent (rust/ et core-rust/), 46 tests d'agents | pas de tests de bout en bout réels (clé API et PC requis) | `tests/e2e` | Partiellement validée |
| 98 | Vision exclue du périmètre initial | `cpp/vision` existe | contradiction avec la phase ultérieure | à garder isolé, hors chemin critique | Validée (isolée) |

## Ordre recommandé

1. Test réel sous `--execute` de bout en bout (nécessite votre clé API et votre PC) : scripts, fermeture d'app, signal, confirmation.
2. Édition de documents avec sauvegarde (§18) et OCR (§17).
3. Actions réseau/Bluetooth/services avec confirmation (§36, §40-41).
4. Index de fichiers persistant, cache (§16.10, §90).
5. Reprise après redémarrage du Core (§85), `O_NOFOLLOW` côté Rust (§52).
6. Routage multi-modèles par complexité et politique de fournisseurs (§71-72).

## Retour arrière

Chaque changement est un commit séparé : `git revert <commit>`.
