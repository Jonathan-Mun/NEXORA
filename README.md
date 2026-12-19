# NEXORA

### Assistant intelligent multimodal pour le contrôle et l'automatisation du bureau Linux

> **NEXORA est un assistant de bureau intelligent, vocal et multi-agents, conçu pour comprendre les intentions de l'utilisateur, interagir avec son environnement Linux et exécuter des tâches de manière autonome, coordonnée et sécurisée.**

<p align="center">
  <strong>Voice-first · Multi-agent · Context-aware · Secure execution</strong>
</p>

---

## 1. Présentation du projet

NEXORA est un projet d'assistant personnel intelligent dont l'objectif est de permettre à un utilisateur de contrôler son ordinateur principalement par la voix, en utilisant le langage naturel.

Contrairement à un assistant vocal classique qui se limite à répondre à des questions ou à exécuter des commandes prédéfinies, NEXORA vise à comprendre des demandes complexes, à les décomposer en tâches, à mobiliser plusieurs agents spécialisés et à coordonner leur exécution.

L'assistant doit être capable de :

- Comprendre des instructions exprimées naturellement.
- Maintenir le contexte d'une conversation.
- Interpréter les nouvelles demandes en fonction des tâches précédentes.
- Décomposer une demande complexe en plusieurs opérations.
- Exécuter plusieurs tâches indépendantes en parallèle.
- Interagir avec les applications et les services du système Linux.
- Observer l'écran et exploiter des informations visuelles.
- Interrompre immédiatement une réponse vocale lorsqu'un utilisateur reprend la parole.
- Conserver un historique cohérent des conversations et des tâches.
- Contrôler et sécuriser toutes les actions exécutées sur la machine.

Le projet repose sur une architecture hybride combinant **Python et Rust**.

Python constitue principalement la couche d'intelligence et d'orchestration. Rust assure les composants critiques liés à l'exécution, à la sécurité, à la synchronisation et à la gestion des ressources système.

### 1.1 Objectifs principaux

1. Concevoir un assistant vocal capable de fonctionner en continu.
2. Développer une architecture multi-agents spécialisée.
3. Séparer la compréhension du langage de l'exécution des actions.
4. Permettre une gestion intelligente des tâches simultanées.
5. Assurer une interruption immédiate et cohérente des interactions vocales.
6. Garantir une exécution contrôlée des opérations système.
7. Construire une architecture modulaire permettant l'ajout de nouveaux agents et fournisseurs d'IA.

### 1.2 Plateforme cible

| Élément | Choix initial |
|---|---|
| Système cible | Linux |
| Environnement initial | Ubuntu |
| Langage IA et orchestration | Python |
| Langage système | Rust |
| Communication interne | Unix Domain Sockets |
| Gestion des données | SQLite et état partagé |
| Interface principale | Voix |
| Interface complémentaire | Écran et interactions système |
| Architecture | Multi-agents |

Windows pourra être envisagé dans une phase ultérieure, après stabilisation de la version Linux.

---

## 2. Philosophie de conception

NEXORA est construit autour de plusieurs principes fondamentaux.

### 2.1 Un seul interlocuteur

Même si plusieurs agents participent au traitement d'une demande, l'utilisateur ne doit pas avoir l'impression de discuter avec plusieurs intelligences différentes.

Le modèle de langage responsable de la communication constitue l'unique interlocuteur de NEXORA.

Les autres agents travaillent en arrière-plan et transmettent leurs résultats au système central.

### 2.2 Séparation de l'intelligence et de l'exécution

Un modèle d'intelligence artificielle ne doit pas pouvoir exécuter directement n'importe quelle commande sur le système.

Le fonctionnement est séparé en plusieurs étapes :

1. Comprendre la demande.
2. Identifier les opérations nécessaires.
3. Organiser leur exécution.
4. Vérifier les actions autorisées.
5. Exécuter les opérations.
6. Retourner les résultats au système central.

Cette séparation permet de limiter les erreurs et de réduire les risques liés à l'autonomie de l'assistant.

### 2.3 Continuité conversationnelle

Une nouvelle phrase ne doit pas systématiquement être interprétée comme une nouvelle conversation.

NEXORA doit déterminer si l'utilisateur :

- Introduit une nouvelle tâche.
- Complète une demande précédente.
- Corrige une instruction.
- Demande l'annulation d'une opération.
- Fournit une information nécessaire à une tâche en cours.

### 2.4 Modularité

Chaque composant doit avoir une responsabilité précise.

Un agent peut être amélioré, remplacé ou supprimé sans nécessiter une réécriture complète du système.

---

## 3. Architecture générale

NEXORA repose sur une architecture composée de plusieurs couches fonctionnelles.

```text
                         UTILISATEUR
                              |
                              v
                    +-------------------+
                    |    AUDIO INPUT    |
                    | Capture microphone|
                    +-------------------+
                              |
                              v
                    +-------------------+
                    |    SEGMENTER      |
                    | Détection silence |
                    +-------------------+
                              |
                              v
                    +-------------------+
                    |  TRANSCRIPTION    |
                    | Audio -> Texte    |
                    +-------------------+
                              |
                              v
                    +-------------------+
                    |    CLASSIFIER     |
                    | Intention / tâches|
                    +-------------------+
                         /          \
                        /            \
                       v              v
             +----------------+  +----------------+
             |  LANGAGE / LLM |  |  CERVEAU       |
             | Communication  |  | Planification  |
             +----------------+  +----------------+
                       |              |
                       |              v
                       |       +--------------+
                       |       | SCHEDULER    |
                       |       | Distribution |
                       |       +--------------+
                       |              |
                       |       +------+------+
                       |       |      |      |
                       |       v      v      v
                       |     VISION APPAREILS AUTRES
                       |       |      |      |
                       |       +------+------+
                       |              |
                       |              v
                       |       +--------------+
                       |       |    GARDE     |
                       |       | Validation   |
                       |       +--------------+
                       |              |
                       |              v
                       |       +--------------+
                       |       |  EXECUTEUR   |
                       |       | Actions Linux|
                       |       +--------------+
                       |              |
                       |              v
                       |       +--------------+
                       |       |    RÉSULTAT  |
                       |       +--------------+
                       |              |
                       +--------------+
                              |
                              v
                    +-------------------+
                    |   SYNTHÈSE VOCALE |
                    +-------------------+
                              |
                              v
                          UTILISATEUR
```

Ce schéma représente les principales responsabilités. Les échanges réels sont asynchrones et peuvent suivre plusieurs chemins selon la nature de la demande.

---

## 4. Les agents de NEXORA

### 4.1 Audio Agent — Écoute permanente

**Responsabilité :** assurer la capture continue de la voix de l'utilisateur.

Fonctionnalités :

- Accès au microphone.
- Capture audio en continu.
- Détection des périodes de silence.
- Segmentation des phrases.
- Transmission des segments audio au module de transcription.
- Redémarrage immédiat de la capture après chaque segment.

Le système doit pouvoir continuer à écouter pendant que les autres agents traitent une demande.

**Comportement attendu :**

Lorsqu'un utilisateur prononce une phrase, le système détecte la fin de cette intervention après environ deux secondes de silence. Cette durée est un paramètre configurable, et non une limite absolue.

Le segment est transmis au traitement tandis que la capture reprend immédiatement.

### 4.2 Transcription Agent — Reconnaissance vocale

**Responsabilité :** transformer les segments audio en texte exploitable.

Fonctionnalités :

- Réception des segments audio.
- Transcription.
- Normalisation du texte lorsque nécessaire.
- Transmission du texte au classificateur.
- Gestion des erreurs de transcription.

La transcription doit conserver autant que possible le sens de la demande originale.

### 4.3 Classifier Agent — Classification des intentions

**Responsabilité :** analyser chaque nouvelle intervention et identifier sa nature.

Le classificateur reçoit :

- Le texte nouvellement transcrit.
- L'historique conversationnel pertinent.
- Le résumé de la dernière réponse.
- L'état des tâches en cours.
- Les informations nécessaires à l'interprétation de la demande.

Il doit notamment déterminer :

- S'il s'agit d'une demande ou d'une intervention conversationnelle.
- Si la demande contient une ou plusieurs tâches.
- Si elle dépend d'une opération précédente.
- Si elle corrige ou annule une instruction.
- Si une confirmation utilisateur est nécessaire.

Il peut produire une structure de données décrivant l'intention, les tâches identifiées, leurs dépendances et leur relation avec les opérations existantes.

**Important :** le classificateur ne doit pas exécuter les opérations. Il fournit une interprétation structurée aux composants responsables de l'orchestration.

### 4.4 Language Agent — Communication avec l'utilisateur

**Responsabilité :** produire les réponses naturelles de NEXORA.

Il est le seul composant chargé de formuler les réponses destinées à l'utilisateur.

Il peut :

- Répondre à une question.
- Expliquer une action.
- Présenter l'état d'une tâche.
- Reformuler une demande.
- Signaler une erreur.
- Demander une confirmation.
- Synthétiser les résultats de plusieurs agents.

Il reçoit les informations nécessaires depuis le contexte conversationnel et les résultats des tâches.

La génération d'une réponse et son émission vocale sont deux opérations distinctes.

### 4.5 Brain Agent — Cerveau central

**Responsabilité :** coordonner les différents composants et organiser le traitement des demandes.

Le cerveau central :

- Reçoit les intentions structurées.
- Consulte le journal des tâches.
- Analyse les dépendances.
- Détermine les agents nécessaires.
- Organise l'ordre d'exécution.
- Distribue les tâches au scheduler.
- Suit leur progression.
- Récupère les résultats.
- Transmet les informations utiles au Language Agent.

Le cerveau ne doit pas contourner le mécanisme de validation pour exécuter directement des actions système.

### 4.6 Vision Agent — Compréhension visuelle

**Responsabilité :** analyser l'environnement visuel de l'utilisateur.

Fonctionnalités envisagées :

- Capture de l'écran sur demande ou selon un besoin autorisé.
- Identification des fenêtres et éléments visuels.
- Lecture de textes à l'écran.
- Compréhension de certaines interfaces.
- Transmission d'informations visuelles au cerveau central.
- Assistance aux opérations nécessitant une compréhension de l'interface.

L'agent Vision peut être mobilisé lorsqu'une opération ne peut pas être réalisée efficacement par une API, D-Bus ou une interface d'accessibilité.

### 4.7 Device Agent — Interaction avec les appareils

**Responsabilité :** communiquer avec les ressources et services de l'environnement Linux.

Exemples :

- Gestion du volume.
- Contrôle de la lecture multimédia.
- Gestion des fenêtres.
- Ouverture d'applications.
- Accès à certains services système.
- Gestion de périphériques compatibles.

Les opérations doivent utiliser en priorité les interfaces système disponibles plutôt que des clics visuels fragiles.

### 4.8 Guard Agent — Sécurité et validation

**Responsabilité :** contrôler les opérations avant leur exécution.

Le Guard constitue une frontière de sécurité entre les décisions des agents intelligents et les opérations réelles du système.

Il doit notamment :

- Vérifier que l'opération existe dans le catalogue autorisé.
- Contrôler les paramètres.
- Vérifier les permissions.
- Détecter les opérations sensibles.
- Exiger une confirmation lorsque nécessaire.
- Bloquer les actions interdites.
- Enregistrer les décisions de validation.

Exemples :

| Opération | Politique envisagée |
|---|---|
| Ouvrir une application | Autorisée |
| Régler le volume | Autorisée |
| Lire un fichier autorisé | Selon permissions |
| Supprimer un fichier | Confirmation selon contexte |
| Modifier des paramètres système sensibles | Confirmation |
| Exécuter une commande arbitraire non autorisée | Bloquée |
| Obtenir des privilèges administrateur | Non autorisé par défaut |

Le Guard ne doit pas être une simple vérification textuelle réalisée par un modèle de langage. Les contrôles critiques doivent être déterministes.

### 4.9 Executor — Exécution des opérations

**Responsabilité :** exécuter uniquement les actions validées.

L'Executor reçoit une opération structurée et autorisée par le Guard.

Il ne doit pas interpréter librement une instruction en langage naturel.

Il travaille avec un catalogue d'opérations définies et contrôlées.

Exemples :

- Lancer une application.
- Fermer une fenêtre.
- Régler le volume.
- Déclencher une action clavier autorisée.
- Interagir avec une API système.
- Lire un état système autorisé.

---

## 5. Fonctionnement du système audio

L'audio constitue le principal moyen d'interaction avec NEXORA.

Le système doit éviter de bloquer l'écoute pendant les opérations de transcription, de classification, de génération ou d'exécution.

### 5.1 Cycle de capture

```text
MICROPHONE
    |
    v
CAPTURE CONTINUE
    |
    v
DÉTECTION DE SILENCE
    |
    v
SEGMENT AUDIO
    |
    +----> TRANSCRIPTION
    |          |
    |          v
    |      CLASSIFICATION
    |          |
    |          v
    |      TRAITEMENT
    |
    +----> REPRISE IMMÉDIATE DE LA CAPTURE
```

La capture et le traitement doivent fonctionner de manière indépendante.

### 5.2 Interruption de la synthèse vocale

Une caractéristique importante de NEXORA est la possibilité d'interrompre immédiatement une réponse vocale.

Exemple :

1. NEXORA commence à expliquer une opération.
2. L'utilisateur intervient avant la fin de la réponse.
3. La lecture vocale en cours est interrompue immédiatement.
4. Le nouvel audio est transcrit.
5. Le système analyse la nouvelle intervention.
6. La conversation reprend avec le nouveau contexte.

L'interruption audio ne doit pas automatiquement effacer le texte déjà généré ni supprimer l'historique de la réponse.

Le système doit distinguer :

- Le texte généré.
- Le texte effectivement prononcé.
- La partie restant à prononcer.

Cette séparation permet de conserver un historique fidèle et d'éviter les incohérences.

### 5.3 Interruption et annulation des tâches

Une interruption vocale n'est pas nécessairement une demande d'annulation.

Par exemple :

> « Ouvre Firefox. »

NEXORA commence à parler, puis l'utilisateur ajoute :

> « Et ouvre également mon terminal. »

La seconde intervention complète la première. Elle ne doit pas annuler l'ouverture de Firefox.

En revanche :

> « Annule l'ouverture de Firefox. »

constitue une instruction d'annulation qui doit être analysée et transmise au mécanisme de gestion des tâches.

La gestion audio et la gestion des tâches sont donc deux mécanismes distincts.

---

## 6. Gestion du contexte et de la mémoire opérationnelle

NEXORA doit éviter de confondre l'historique d'une conversation avec l'état réel des opérations.

Trois espaces de données distincts sont prévus.

### 6.1 Conversation History

Contient les informations nécessaires à la continuité du dialogue.

Exemples :

- Messages de l'utilisateur.
- Réponses de NEXORA.
- Résumés des échanges.
- Informations conversationnelles pertinentes.
- État de la réponse vocale.

### 6.2 Task Journal

Contient les informations relatives aux tâches.

Chaque tâche doit posséder notamment :

- Un identifiant unique.
- Une description.
- Un statut.
- Une date de création.
- Une date de mise à jour.
- Un agent responsable.
- Des dépendances éventuelles.
- Les résultats disponibles.
- Les erreurs rencontrées.
- Les informations d'annulation.

Exemples de statuts :

```text
PENDING
READY
RUNNING
WAITING_CONFIRMATION
COMPLETED
FAILED
CANCEL_REQUESTED
CANCELLED
BLOCKED
```

### 6.3 Shared Operational State

Contient les informations opérationnelles nécessaires aux agents.

Exemples :

- Application actuellement active.
- Fenêtre sélectionnée.
- Ressources actuellement utilisées.
- Opérations en cours.
- Confirmation en attente.
- État de la lecture vocale.
- Verrous sur les ressources système.

Cette séparation permet d'assurer une meilleure cohérence entre les différents agents.

---

## 7. Orchestration et exécution parallèle

Le scheduler est chargé de distribuer les tâches aux agents spécialisés.

### 7.1 Tâches indépendantes

Les opérations indépendantes peuvent être exécutées simultanément.

Exemple :

> « Ouvre Firefox, lance mon lecteur audio et vérifie l'espace disque. »

Les trois opérations peuvent être distribuées séparément.

### 7.2 Tâches dépendantes

Certaines opérations doivent attendre le résultat d'une autre.

Exemple :

> « Télécharge ce fichier, puis ouvre-le. »

L'ouverture dépend de la réussite du téléchargement.

Le scheduler doit donc respecter les dépendances entre les tâches.

### 7.3 Ressources partagées

Deux opérations peuvent être indépendantes sur le plan logique, mais nécessiter la même ressource.

Par exemple, deux agents ne doivent pas manipuler simultanément le clavier ou la souris sans coordination.

Les ressources suivantes doivent pouvoir être protégées par des mécanismes de synchronisation :

- Clavier.
- Souris.
- Fenêtre active.
- Capture d'écran.
- Sortie audio.
- Certains périphériques système.

Le scheduler doit pouvoir paralléliser les opérations qui ne se gênent pas et sérialiser celles qui utilisent une ressource exclusive.

---

## 8. Architecture technique : Python et Rust

NEXORA utilise deux langages complémentaires.

### 8.1 Python : intelligence et orchestration

Python est utilisé pour les composants nécessitant une forte intégration avec l'écosystème de l'intelligence artificielle.

Responsabilités :

- Capture et traitement audio de haut niveau.
- Transcription.
- Classification.
- Modèles de langage.
- Vision par ordinateur.
- Orchestration.
- Gestion des fournisseurs d'IA.
- Gestion du contexte conversationnel.
- Communication avec les agents.
- Synthèse vocale.

### 8.2 Rust : système et composants critiques

Rust est utilisé pour les composants nécessitant un contrôle strict des ressources et une exécution fiable.

Responsabilités :

- Guard.
- Executor.
- Task Journal.
- Gestion des interruptions.
- Synchronisation.
- Gestion des ressources partagées.
- Adaptateurs système Linux.
- Contrôle des opérations autorisées.

### 8.3 Communication entre Python et Rust

La communication initiale sera basée sur des **Unix Domain Sockets**.

Cette approche permet de séparer les processus et de conserver une architecture modulaire.

Les messages échangés devront suivre des formats structurés et documentés.

Une intégration directe avec PyO3/Maturin pourra être envisagée pour les composants qui nécessitent des appels natifs fréquents.

---

## 9. Arborescence du projet

Organisation initiale proposée :

```text
nexora/
│
├── README.md
├── LICENSE
├── .gitignore
├── .env.example
├── pyproject.toml
├── Cargo.toml
│
├── config/
│   ├── settings.toml
│   ├── models.toml
│   └── commands.toml
│
├── protocols/
│   ├── messages.schema.json
│   ├── task.schema.json
│   └── events.schema.json
│
├── python/
│   └── nexora/
│       ├── main.py
│       │
│       ├── audio/
│       │   ├── capture.py
│       │   ├── segmenter.py
│       │   └── transcription.py
│       │
│       ├── agents/
│       │   ├── classifier.py
│       │   ├── language.py
│       │   ├── brain.py
│       │   └── vision.py
│       │
│       ├── orchestration/
│       │   ├── router.py
│       │   ├── scheduler_client.py
│       │   └── provider_fallback.py
│       │
│       ├── context/
│       │   ├── conversation_history.py
│       │   ├── task_client.py
│       │   └── shared_state.py
│       │
│       └── speech/
│           ├── response_queue.py
│           └── playback_client.py
│
├── rust/
│   ├── Cargo.toml
│   │
│   └── crates/
│       ├── nexora-core/
│       ├── nexora-guard/
│       ├── nexora-executor/
│       ├── nexora-journal/
│       ├── nexora-interrupt/
│       ├── nexora-audio/
│       └── nexora-linux/
│
├── system/
│   ├── systemd/
│   ├── desktop/
│   └── packaging/
│
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── security/
│   └── scenarios/
│
└── docs/
    ├── architecture.md
    ├── threat-model.md
    └── decisions/
```

### 9.1 Description des principaux répertoires

| Répertoire | Responsabilité |
|---|---|
| `config/` | Configuration générale et paramètres des modèles |
| `protocols/` | Contrats des messages échangés |
| `python/` | Intelligence artificielle et orchestration |
| `rust/` | Exécution, sécurité et composants système |
| `system/` | Intégration avec l'environnement Linux |
| `tests/` | Tests unitaires, intégration et sécurité |
| `docs/` | Documentation technique |

Cette arborescence constitue une structure cible. Les modules seront créés progressivement en fonction de l'avancement du développement.

---

## 10. Sécurité

La sécurité est un élément central de NEXORA.

L'assistant doit disposer d'un accès contrôlé à l'environnement de l'utilisateur.

Principes :

1. Aucun agent IA ne doit disposer d'un accès illimité au système.
2. Les opérations doivent appartenir à un catalogue autorisé.
3. Les paramètres doivent être validés avant exécution.
4. Les actions sensibles doivent pouvoir exiger une confirmation.
5. Les opérations dangereuses ou non autorisées doivent être bloquées.
6. Les actions exécutées doivent être enregistrées.
7. Le système doit fonctionner dans la session utilisateur normale.
8. Aucun service privilégié permanent n'est nécessaire à l'architecture initiale.

NEXORA ne doit pas devenir un mécanisme permettant à un modèle de langage d'exécuter arbitrairement des commandes système.

### 10.1 Protection des données

Par défaut :

- Les captures audio ne sont pas conservées après leur traitement.
- Les données conversationnelles doivent être gérées séparément des journaux techniques.
- Les secrets et clés API doivent être stockés hors du dépôt.
- Les permissions des fichiers doivent être contrôlées.
- Les données sensibles ne doivent pas être envoyées à un fournisseur externe sans politique explicite.

---

## 11. Fournisseurs d'intelligence artificielle

L'architecture doit permettre de remplacer un fournisseur sans modifier profondément le fonctionnement interne.

Un système de passerelle (`AI Provider Gateway`) permettra de gérer les différents services.

Responsabilités envisagées :

- Gestion des connexions.
- Configuration des modèles.
- Gestion des erreurs.
- Délais d'attente.
- Changement de fournisseur.
- Mécanisme de secours.
- Uniformisation des réponses.

Les fournisseurs et modèles ne sont pas encore figés.

Le choix dépendra des performances, du coût, de la latence, de la confidentialité et des possibilités d'exécution locale.

---

## 12. Exemple de fonctionnement complet

### Scénario : ouverture de plusieurs applications

L'utilisateur dit :

> « NEXORA, ouvre Firefox et mon terminal, puis vérifie si j'ai suffisamment d'espace disque. »

**Étape 1 — Écoute**

Audio Agent capture la phrase.

**Étape 2 — Transcription**

La phrase est convertie en texte.

**Étape 3 — Classification**

Classifier Agent identifie trois tâches :

- Ouvrir Firefox.
- Ouvrir le terminal.
- Vérifier l'espace disque.

**Étape 4 — Planification**

Brain Agent identifie les trois opérations comme indépendantes.

**Étape 5 — Distribution**

Le scheduler distribue les opérations aux composants compétents.

**Étape 6 — Validation**

Guard vérifie que les trois opérations sont autorisées.

**Étape 7 — Exécution**

Executor réalise les actions validées.

**Étape 8 — Résultats**

Les résultats sont enregistrés dans le Task Journal.

**Étape 9 — Synthèse**

Language Agent reçoit les résultats et formule une réponse.

**Étape 10 — Communication**

NEXORA annonce les résultats à l'utilisateur.

---

## 13. Feuille de route

Le développement sera progressif. Chaque étape doit produire un ensemble de fonctionnalités testables avant de passer à la suivante.

### Phase 1 — Fondations

- [ ] Initialisation du dépôt.
- [ ] Mise en place de Python.
- [ ] Mise en place du workspace Rust.
- [ ] Définition des protocoles de communication.
- [ ] Configuration des journaux.
- [ ] Mise en place des tests.

### Phase 2 — Système audio

- [ ] Capture microphone.
- [ ] Détection du silence.
- [ ] Segmentation audio.
- [ ] Transcription.
- [ ] Capture continue pendant le traitement.
- [ ] Tests de latence.

### Phase 3 — Intelligence conversationnelle

- [ ] Intégration du Language Agent.
- [ ] Intégration du Classifier Agent.
- [ ] Gestion de l'historique.
- [ ] Détection des corrections.
- [ ] Détection des annulations.
- [ ] Gestion du contexte.

### Phase 4 — Cerveau central

- [ ] Développement du Brain Agent.
- [ ] Gestion du Task Journal.
- [ ] Gestion des dépendances.
- [ ] Scheduler.
- [ ] Exécution parallèle.
- [ ] Synchronisation des ressources.

### Phase 5 — Sécurité et exécution

- [ ] Catalogue des opérations.
- [ ] Développement du Guard.
- [ ] Développement de l'Executor.
- [ ] Validation des paramètres.
- [ ] Gestion des confirmations.
- [ ] Journalisation des opérations.

### Phase 6 — Interaction avec Linux

- [ ] Ouverture d'applications.
- [ ] Gestion des fenêtres.
- [ ] Contrôle du volume.
- [ ] Gestion du clavier et de la souris.
- [ ] Intégration D-Bus.
- [ ] Intégration des interfaces d'accessibilité.

### Phase 7 — Vision

- [ ] Capture d'écran.
- [ ] Analyse visuelle.
- [ ] Extraction de texte.
- [ ] Identification des éléments d'interface.
- [ ] Coordination avec les autres agents.

### Phase 8 — Stabilisation

- [ ] Tests de charge.
- [ ] Tests de sécurité.
- [ ] Tests d'interruption.
- [ ] Tests de concurrence.
- [ ] Optimisation de la latence.
- [ ] Documentation.
- [ ] Packaging Linux.

---

## 14. Tests et critères de validation

Le projet ne sera pas considéré comme fonctionnel simplement parce qu'il peut reconnaître une phrase et ouvrir une application.

Les tests doivent porter sur l'ensemble du système.

| Domaine | Critère de validation |
|---|---|
| Audio | Capture continue sans blocage |
| Transcription | Texte suffisamment fidèle |
| Classification | Bonne identification des intentions |
| Contexte | Conservation du lien entre les interventions |
| Interruption | Arrêt immédiat de la lecture vocale |
| Scheduler | Respect des dépendances |
| Parallélisme | Absence de conflits sur les ressources |
| Guard | Blocage des actions non autorisées |
| Executor | Exécution conforme aux opérations validées |
| Journal | Traçabilité des tâches |
| Robustesse | Gestion des erreurs et des déconnexions |

Les seuils de performance et de précision seront définis à partir des premiers tests expérimentaux.

---

## 15. Technologies envisagées

Les technologies définitives seront sélectionnées au fur et à mesure du développement.

| Domaine | Technologies envisagées |
|---|---|
| Intelligence artificielle | Python |
| Système et sécurité | Rust |
| Communication interne | Unix Domain Sockets |
| Sérialisation | JSON / JSON Schema |
| Persistance | SQLite |
| Intégration Linux | D-Bus |
| Accessibilité | AT-SPI |
| Gestion des processus | Systemd utilisateur |
| Tests Python | pytest |
| Tests Rust | cargo test |

---

## 16. État actuel du projet

**Statut : conception et architecture.**

NEXORA est actuellement au stade de la définition fonctionnelle et technique.

L'architecture, les responsabilités des agents, les interactions entre les composants et l'organisation du dépôt constituent la base de travail.

Les fonctionnalités décrites dans ce document représentent les objectifs de conception. Elles ne doivent pas être considérées comme déjà implémentées.

Le développement commencera par les fondations techniques, puis progressera vers un premier prototype vocal capable de comprendre et d'exécuter des opérations Linux simples.

---

## 17. Principes de contribution

Toute nouvelle fonctionnalité doit respecter les principes suivants :

- Une responsabilité claire par module.
- Une communication structurée entre composants.
- Une séparation entre intelligence et exécution.
- Une validation des opérations système.
- Une gestion explicite des erreurs.
- Des tests associés aux nouvelles fonctionnalités.
- Une documentation des changements architecturaux.

Les décisions techniques importantes doivent être documentées dans `docs/decisions/`.

---

## 18. Vision à long terme

L'objectif final est de faire évoluer NEXORA vers un véritable environnement d'assistance informatique intelligent.

À terme, le système pourra :

- Comprendre des demandes complexes.
- Coordonner plusieurs agents spécialisés.
- Utiliser la voix et la vision.
- Automatiser des opérations répétitives.
- Gérer des applications et des ressources système.
- Maintenir un contexte opérationnel cohérent.
- S'adapter à différents fournisseurs d'intelligence artificielle.
- Étendre progressivement ses capacités à d'autres environnements.

**NEXORA n'est pas simplement un chatbot qui contrôle un ordinateur. C'est une architecture d'agents intelligents conçue pour comprendre, planifier, agir et communiquer dans un environnement informatique réel.**

---

<p align="center">
  <strong>NEXORA — Understand. Coordinate. Execute.</strong>
</p>
