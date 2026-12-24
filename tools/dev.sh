#!/usr/bin/env bash
set -e
cd "$(dirname "$0")/.."
case "${1:-}" in
  check)       (cd rust && cargo test -q) && (cd core-rust && cargo test -q) && PYTHONPATH=python/src:intelligence-python/src python -m pytest -q && tools/test_agents.sh && python tools/validate_examples.py ;;
  test-rust)   (cd rust && cargo test) ;;
  test-py)     python -m pytest -q ;;
  test-agents) tools/test_agents.sh ;;
  schemas)     python tools/validate_examples.py ;;
  agents)      python -m pilote.agents.standalone --list ;;
  test-agent)     python -m pytest "agents/${2:?usage: tools/dev.sh test-agent <nom>}/test_agent.py" -q ;;
  chat-agent)     python -m pilote.agents.standalone --agent "${2:?usage: tools/dev.sh chat-agent <nom>}" --interactive "${@:3}" ;;
  ecosystem)      python -m pilote.agents.orchestrator_cli "${@:2}" ;;
  test-ecosystem) python -m pytest tests/unit/test_orchestrator.py -q ;;
  real)           python -m pilote.agents.real_runner "${@:2}" ;;
  test-real)      python -m pytest tests/unit/test_real_runner.py -q ;;
  test-phase3)    python -m pytest tests/unit/test_phase3.py -q ;;
  phase3-status)  python -m pilote.integrations.cli --status ;;
  phase3-caps)    python -m pilote.integrations.cli --capabilities ;;
  test-engine)    python -m pilote.integrations.cli --engine "${2:?usage: tools/dev.sh test-engine <nom> --task <op>}" "${@:3}" ;;
  brave-cdp)
      BRAVE_BIN="$(command -v brave-browser || command -v brave-browser-stable || command -v brave || true)"
      if [ -z "$BRAVE_BIN" ]; then
        echo "ERREUR : Brave introuvable (essayé : brave-browser, brave-browser-stable, brave)." >&2
        exit 1
      fi
      case "$BRAVE_BIN" in
        /snap/*) BRAVE_PROFILE="$HOME/snap/brave/common/nexora-brave" ;;
        *)       BRAVE_PROFILE="$HOME/.config/nexora-brave" ;;
      esac
      mkdir -p "$BRAVE_PROFILE"
      nohup "$BRAVE_BIN" --remote-debugging-port=9222 --remote-debugging-address=127.0.0.1 --user-data-dir="$BRAVE_PROFILE" >/tmp/nexora-brave-cdp.log 2>&1 &
      for _ in $(seq 1 15); do
        if curl -fsS http://127.0.0.1:9222/json/version >/dev/null 2>&1; then
          echo "OK Brave CDP prêt sur http://127.0.0.1:9222 ($BRAVE_BIN, profil $BRAVE_PROFILE)"
          exit 0
        fi
        sleep 0.5
      done
      echo "ERREUR : Brave ($BRAVE_BIN) n'a pas ouvert le port 9222. Voir /tmp/nexora-brave-cdp.log" >&2
      tail -n 15 /tmp/nexora-brave-cdp.log >&2 || true
      exit 1 ;;
  new-agent)      python tools/new_agent.py "${2:?usage: tools/dev.sh new-agent <nom>}" "${@:3}" ;;
  engine)         ./rust/target/debug/pilote-engine config/commands.toml ;;
  engine-exec)    ./rust/target/debug/pilote-engine config/commands.toml --execute ;;
  chat)           python -m pilote.main ;;
  *) echo "usage: tools/dev.sh {check|test-rust|test-py|schemas|agents|test-agent <nom>|chat-agent <nom>|ecosystem|test-ecosystem|real|test-real|test-phase3|phase3-status|phase3-caps|test-engine <nom>|brave-cdp|new-agent <nom>|engine|engine-exec|chat}" ;;
esac
