# NEXORA (Pilote) - Avancement

Mis à jour le 2026-12-24, branche `feat/nexora-V1_0_architecture`.

Python comprend et planifie, Rust exécute sous contrôle du Garde. Trois piles coexistent et passent leurs tests ; il reste à les unifier.

## État par pile

| Pile | Contenu | Tests |
| --- | --- | --- |
| Historique `pilote` | `rust/` (core, guard, engine, journal SQLite, socket) et `python/src/pilote/` (passerelle, classificateur, cerveau, langage, réparation, enquêteur, orchestrateur DAG, mode réel, intégrations Phase 3) | Rust ~55 ; Python 210 réussis, 4 ignorés |
| V1 `nexora` | `core-rust/` (planificateur DAG, ordonnanceur 4 tâches en parallèle, retries, SQLite) et `intelligence-python/` (plan JSON strict, 29 outils, synthèse) | `cargo test` OK ; `tests/python/test_v1_core.py` OK |
| Modules par agent | `agents/<nom>/` : classifier, execution, investigator, repair, language, vision, browser | 46 tests, via `tools/test_agents.sh` |
| Vision | `cpp/vision` : capture X11 réelle ; `multimedia/vision` : squelette | pas en CI |
| Interface | `interface/frontend/src/contracts/nexora.ts` : contrats seulement | aucun |

Contrats : 14 exemples JSON validés sur 14 (`tools/validate_examples.py`).

## Conformité au cahier des charges

Matrice complète dans `docs/CONFORMITE.md`. Appliqué : Garde V1 en refus par défaut ; exécution de l'argv résolu par le Garde (plus de `shell=True`) ; `system.run_script` ; 17 nouveaux outils (documents, doublons, batterie, stockage, processus, services, journaux, réseau, Bluetooth, audio, fenêtres, fermeture d'app, Python) ; résultats normalisés ; protocole versionné ; neutralisation des instructions dans les pages Web ; `pilote-guard` dédoublonné. Reste : test réel sous `--execute`, édition de documents, actions réseau/Bluetooth/services, index persistant, reprise après redémarrage, routage multi-modèles.

## Flux V1

`nexora-core` lit la phrase, demande un plan JSON au worker Python, l'ordonnanceur Rust exécute les sous-tâches, le Garde décide Autoriser / Confirmer / Bloquer, Python rédige la réponse. Sans `--execute`, tout est simulé.

## Fournisseurs de modèles

Depuis 6e9d6ab, `config/models.toml` place DeepSeek (`deepseek-v4-pro`) en premier pour tous les rôles, avant Groq et Gemini. Les prompts (et les sorties tronquées en mode enquêteur) partent donc d'abord chez DeepSeek. Décision à confirmer : l'intention initiale était Groq seul.

## Problèmes connus

| Problème | Correction |
| --- | --- |
| ~~V1 : `run_command` exécutait la chaîne brute~~ | Corrigé : argv résolu du Garde, sans shell |
| ~~`PermissionGuard` : `_ => Allow` par défaut~~ | Corrigé : refus par défaut + liste `SAFE_ACTIONS` |
| ~~`pilote-guard` en double~~ | Corrigé : `core-rust` pointe vers `rust/crates/pilote-guard` |
| `shared/protocols/` diffère de `protocols/` ; deux arbres C++ vision ; `core/*` = READMEs ; `core/planner/planning_loop.rs` hors crate | Nettoyer ou documenter |
| `pytest agents` : tous les fichiers `agent.py` ont le même nom de module | Corrigé : `tools/test_agents.sh` (un processus par agent), ajouté à `dev.sh check` |

## Décisions prises

- Chaque agent est développé et testé seul, sans importer un autre agent.
- Dangereux mais légitime : confirmation. Absurde : bloqué. Le Garde intervient à l'exécution.
- Mot de passe sudo : fenêtre système (zenity) uniquement, jamais via Pilote, un modèle ou le journal.
- Clé API jamais dans le chat ni dans Git ; seul `.env.example` est suivi.
- Sorties de commandes hors de l'historique du modèle, sauf enquêteur (tronquées) et fin d'erreur nettoyée pour la réparation.
- Tout ce qui n'est pas un « oui » explicite annule.

## Suite

- [x] Moteur Rust, Garde, journal, multi-clients, annulation, arrêt d'urgence
- [x] Passerelle de modèles (bascule, pause sur 429)
- [x] Classificateur, cerveau, langage, réparation, enquêteur, chemins
- [x] Orchestrateur DAG, mode réel, intégrations navigateur / YouTube / Spotify / GitHub
- [x] Pile V1 : planificateur, ordonnanceur parallèle, 29 outils
- [x] Capture X11 en C++
- [ ] Choisir le fournisseur par défaut (DeepSeek ou Groq)
- [x] Exécution V1 alignée sur le Garde
- [ ] Fusionner les piles ; doublons restants : `shared/protocols`, deux arbres vision
- [ ] Classificateur : améliorer les benchmarks (groq_strong 47/51)
- [ ] Voix : synthèse, écoute, écho du micro
- [ ] Interface TypeScript
- [ ] Service systemd, paquet .deb
