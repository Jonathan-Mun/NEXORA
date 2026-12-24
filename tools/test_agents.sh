#!/usr/bin/env bash
# Lance chaque agents/<nom>/test_agent.py dans son propre processus
# (chaque agent s'appelle "agent.py" : ils ne peuvent pas partager un process pytest).
cd "$(dirname "$0")/.." || exit 1
export PYTHONPATH="python/src:intelligence-python/src:${PYTHONPATH:-}"
rc=0
for t in agents/*/test_agent.py; do
  echo "== $t"; python -m pytest -q "$t" || rc=1
done
exit $rc
