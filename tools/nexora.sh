#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export NEXORA_ROOT="$ROOT"

case "${1:-help}" in
  build)
    (cd "$ROOT/core-rust" && cargo build --workspace)
    ;;
  test)
    echo "--- Tests Python V1 ---"
    PYTHONPATH="$ROOT/intelligence-python/src" python3 "$ROOT/tests/python/test_v1_core.py"
    echo "--- Tests Rust (core-rust + pilote-guard) ---"
    (cd "$ROOT/core-rust" && cargo test --workspace)
    ;;
  run)
    shift || true
    "$ROOT/core-rust/target/debug/nexora-core" --show-events "$@"
    ;;
  run-real)
    shift || true
    "$ROOT/core-rust/target/debug/nexora-core" --execute --show-events "$@"
    ;;
  # NEXORA_V4_CLI
  v4|run-v4)
    shift || true
    PYTHONPATH="$ROOT/intelligence-python/src" "${NEXORA_PYTHON:-python3}" -m nexora_intelligence.engine.cli --execute --show-events "$@"
    ;;
  v4-dry)
    shift || true
    PYTHONPATH="$ROOT/intelligence-python/src" "${NEXORA_PYTHON:-python3}" -m nexora_intelligence.engine.cli --show-events "$@"
    ;;
  v4-json)
    shift || true
    PYTHONPATH="$ROOT/intelligence-python/src" "${NEXORA_PYTHON:-python3}" -m nexora_intelligence.engine.cli --execute --json "$@"
    ;;
  plan)
    shift || true
    "$ROOT/core-rust/target/debug/nexora-core" --plan-only "$@"
    ;;
  *)
    echo "Usage: tools/nexora.sh {build|test|run|run-real|plan}"
    ;;
esac
