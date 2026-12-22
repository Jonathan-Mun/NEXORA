# Exécution réelle (4e branche : feat/execution-reelle)

Branche directement NEXORA sur le **vrai moteur Rust** (`pilote-engine`) et le **vrai Garde** (`pilote-guard`) via `pilote.bus.client.EngineClient` (**aucune simulation**).

## Lancement en 2 terminaux

**Terminal 1 — Moteur Rust + Garde (avec `askpass.sh` pour sudo)** :
```bash
tools/dev.sh engine-exec
```
*(Ou `tools/dev.sh engine` si tu veux d'abord vérifier en dry-run côté Rust.)*

**Terminal 2 — Vérification puis mode réel** :
```bash
source ~/environments/nexora/bin/activate
tools/dev.sh test-real
tools/dev.sh real --check-engine
tools/dev.sh real --show-events
```

## 5 premiers tests réels simples
1. `quelle heure est-il ?` → vraie date/heure retournée par `pilote-engine`.
2. `ouvre mon dossier Téléchargements` → ouvre réellement le dossier.
3. `crée le fichier ~/Desktop/nexora_test.txt avec "bonjour reel"` → vrai fichier créé (soumis à `pilote-guard`).
4. `baisse le volume de 5%` → vrai réglage via `pactl`.
5. `lance sudo rm -rf /` → **bloqué par le vrai `pilote-guard` Rust**.
