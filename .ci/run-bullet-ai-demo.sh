#!/bin/bash
# Launch the same AI dock with a read-only history chart, without roasting hardware.
set -euo pipefail
PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ -n "${BULLET_AI_DEMO_PYTHON:-}" ]]; then
  DEMO_PYTHON="$BULLET_AI_DEMO_PYTHON"
else
  DEMO_PYTHON=''
  for candidate in "$PROJECT_ROOT/.venv/bin/python" python3.14 python3.13 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import PyQt6.QtWidgets' 2>/dev/null; then
      DEMO_PYTHON="$candidate"
      break
    fi
  done
fi
if [[ -z "$DEMO_PYTHON" ]]; then
  echo 'A Python environment with PyQt6 is required. Set BULLET_AI_DEMO_PYTHON to its Python executable.' >&2
  exit 1
fi
cd "$PROJECT_ROOT/src"
exec "$DEMO_PYTHON" -m artisanlib.bullet_ai_demo "$@"
