#!/bin/bash
# Prepare an isolated development environment; no system Python modifications.
set -euo pipefail
PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD_VENV="${BULLET_AI_VENV:-$PROJECT_ROOT/.venv}"
PYTHON_BIN="${BULLET_AI_PYTHON:-python3.14}"
test "$(uname -s)" = Darwin
command -v "$PYTHON_BIN" >/dev/null
brew --prefix libusb >/dev/null || { echo 'Install libusb first: brew install libusb' >&2; exit 1; }
"$PYTHON_BIN" -c 'import sys; assert sys.version_info[:2] == (3, 14), "Python 3.14 is required"'
"$PYTHON_BIN" -m venv "$BUILD_VENV"
"$BUILD_VENV/bin/python" -m pip install --upgrade pip
"$BUILD_VENV/bin/python" -m pip install -r "$PROJECT_ROOT/src/requirements.txt"
"$BUILD_VENV/bin/python" -m pip check
echo "Development Python: $BUILD_VENV/bin/python"
echo 'Run the application from src with this Python, or run bash .ci/build-bullet-ai-macos.sh.'
