# Architecture modulaire de NEXORA

NEXORA repose sur un principe central : **un moteur central en Rust contrôle l'état, la concurrence, les permissions et l'orchestration**, tandis que chaque agent et chaque modèle IA intervient comme un module indépendant.

## Arborescence modulaire

```text
NEXORA/
├── core/                  # Noyau d'orchestration (Rust)
│   ├── planner/           # Planning Loop, décomposition, validation DAG
│   ├── agent_manager/     # Registre, pool d'instances, distribution
│   ├── concurrency/       # Planificateur, limites, verrous, annulation
│   ├── model_gateway/     # Routeur, requêtes concurrentes, quotas, coûts
│   ├── permissions/       # Façade vers rust/crates/pilote-guard/
│   ├── process_manager/   # Façade vers rust/crates/pilote-engine/
│   └── events/            # Bus d'événements asynchrones
├── agents/                # Modules agents isolés (un dossier = un agent)
│   ├── classifier/        # Pièce maîtresse : routage multi-tâches
│   ├── execution/         # Normalisation & exécution via le Garde
│   ├── investigator/      # Diagnostic multi-étapes
│   ├── repair/            # Règles + diagnostic IA après échec
│   ├── language/          # Conversation vocale française
│   ├── vision/            # Contrat Python relié au module C++
│   └── browser/           # Futur agent navigateur
├── multimedia/
│   ├── vision/            # Module natif C++ (CMake autonome + en-tête ROI)
│   └── audio/             # Pipeline STT / TTS
├── data/
│   └── result_processor/  # Vérification à 3 niveaux (déclaré / vérifié / atteint)
├── interface/
│   └── frontend/          # Module graphique TypeScript indépendant
├── protocols/             # Contrats JSON partagés (source unique de vérité)
├── config/                # models.toml, commands.toml, settings.toml
├── rust/                  # Workspace Rust existant (conservé intact)
├── python/                # Package Python existant (conservé intact)
└── tools/                 # dev.sh, new_agent.py, validate_examples.py
```

## Les 3 niveaux de parallélisme

1. **Niveau 1 — Modèles** : appels IA simultanés via `Model Gateway` (quotas propres par fournisseur).
2. **Niveau 2 — Agents** : plusieurs instances travaillent sur des tâches indépendantes.
3. **Niveau 3 — Opérations** : exécution parallèle de lectures / ressources distinctes avec verrous d'écriture.

## Workflow d'équipe (travailler sur un agent sans déranger les autres)

```bash
# Lister tous les modules agents découverts
tools/dev.sh agents

# Créer un nouvel agent indépendant complet en une commande
tools/dev.sh new-agent monitor

# Tester uniquement son agent
tools/dev.sh test-agent classifier

# Ouvrir un chat dédié à un seul agent
tools/dev.sh chat-agent classifier

# Valider tous les contrats JSON partagés
tools/dev.sh schemas
```
