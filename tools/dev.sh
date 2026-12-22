#!/usr/bin/env bash
set -e
cd "$(dirname "$0")/.."
case "${1:-}" in
  check)       (cd rust && cargo test -q) && python -m pytest -q && python tools/validate_examples.py ;;
  test-rust)   (cd rust && cargo test) ;;
  test-py)     python -m pytest -q ;;
  schemas)     python tools/validate_examples.py ;;
  agents)      python -m pilote.agents.standalone --list ;;
  test-agent)     python -m pytest "agents/${2:?usage: tools/dev.sh test-agent <nom>}/test_agent.py" -q ;;
  chat-agent)     python -m pilote.agents.standalone --agent "${2:?usage: tools/dev.sh chat-agent <nom>}" --interactive "${@:3}" ;;
  ecosystem)      python -m pilote.agents.orchestrator_cli "${@:2}" ;;
  test-ecosystem) python -m pytest tests/unit/test_orchestrator.py -q ;;
  real)           python -m pilote.agents.real_runner "${@:2}" ;;
  test-real)      python -m pytest tests/unit/test_real_runner.py -q ;;
  new-agent)      python tools/new_agent.py "${2:?usage: tools/dev.sh new-agent <nom>}" "${@:3}" ;;
  engine)         ./rust/target/debug/pilote-engine config/commands.toml ;;
  engine-exec)    ./rust/target/debug/pilote-engine config/commands.toml --execute ;;
  chat)           python -m pilote.main ;;
  *) echo "usage: tools/dev.sh {check|test-rust|test-py|schemas|agents|test-agent <nom>|chat-agent <nom>|ecosystem|test-ecosystem|real|test-real|new-agent <nom>|engine|engine-exec|chat}" ;;
esac
