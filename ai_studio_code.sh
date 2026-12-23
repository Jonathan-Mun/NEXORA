cat <<'SCRIPT' > /tmp/install_nexora_deps.sh
#!/usr/bin/env bash
set -euo pipefail

REPO="${1:-$PWD}"

echo "[1/4] Installation des paquets système (Ubuntu/Debian) ..."
if command -v apt-get >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y \
    build-essential \
    pkg-config \
    curl \
    git \
    python3 \
    python3-venv \
    python3-pip \
    xdg-utils \
    libglib2.0-bin \
    wireplumber \
    pulseaudio-utils \
    alsa-utils
else
  echo "  [INFO] apt-get absent : installez manuellement gcc, pkg-config, curl, git, python3 (>=3.11), xdg-utils, gsettings et wpctl/pactl/amixer."
fi

echo "[2/4] Installation / vérification de Rust (rustup + cargo) ..."
if ! command -v cargo >/dev/null 2>&1; then
  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y
fi
# Charger cargo dans la session courante si fraîchement installé
[[ -f "$HOME/.cargo/env" ]] && source "$HOME/.cargo/env"
rustc --version
cargo --version

echo "[3/4] Installation des dépendances Python dans .venv (ou venv actif) ..."
if [[ -z "${VIRTUAL_ENV:-}" ]]; then
  if [[ ! -d "$REPO/.venv" ]]; then
    python3 -m venv "$REPO/.venv"
  fi
  # shellcheck disable=SC1091
  source "$REPO/.venv/bin/activate"
fi
python3 -m pip install --upgrade pip setuptools wheel
if [[ -f "$REPO/intelligence-python/pyproject.toml" ]]; then
  python3 -m pip install -e "$REPO/intelligence-python[dev]"
else
  python3 -m pip install "httpx>=0.27" "python-dotenv>=1.0" "pytest>=8"
fi

echo "[4/4] Téléchargement des crates Rust et compilation de core-rust ..."
if [[ -d "$REPO/core-rust" ]]; then
  (cd "$REPO/core-rust" && cargo fetch && cargo build --workspace)
else
  echo "  [INFO] Dossier $REPO/core-rust introuvable (installation des dépendances terminée)."
fi

echo "=== INSTALLATION NEXORA V1 TERMINÉE ==="
echo "Lancez ensuite : cd \"$REPO\" && tools/nexora.sh test && tools/nexora.sh run-real"
SCRIPT
chmod +x /tmp/install_nexora_deps.sh && bash /tmp/install_nexora_deps.sh ~/Téléchargements/NEXORA