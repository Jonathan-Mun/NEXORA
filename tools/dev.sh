#!/usr/bin/env bash
set -e
cd "$(dirname "$0")/.."
case "${1:-}" in
  check)       (cd rust && cargo test -q) && python -m pytest -q && python tools/validate_examples.py ;;
  test-rust)   (cd rust && cargo test) ;;
  test-py)     python -m pytest -q ;;
  schemas)     python tools/validate_examples.py ;;
  engine)      ./rust/target/debug/pilote-engine config/commands.toml ;;
  engine-exec) ./rust/target/debug/pilote-engine config/commands.toml --execute ;;
  chat)        python -m pilote.main ;;
  *) echo "usage: tools/dev.sh {check|test-rust|test-py|schemas|engine|engine-exec|chat}" ;;
esac
