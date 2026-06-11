#!/bin/zsh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$PROJECT_ROOT"
export PATH="$HOME/.local/bin:/Applications/Codex.app/Contents/Resources:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"

resolve_python() {
  if [ -n "${PYTHON_BIN:-}" ]; then
    if "$PYTHON_BIN" - <<'PY' >/dev/null 2>&1; then
import sys
raise SystemExit(0 if sys.version_info >= (3, 11) else 1)
PY
      echo "$PYTHON_BIN"
      return
    fi

    echo "PYTHON_BIN must point to Python 3.11+." >&2
    exit 1
  fi

  for candidate in python3.13 python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" - <<'PY' >/dev/null 2>&1; then
import sys
raise SystemExit(0 if sys.version_info >= (3, 11) else 1)
PY
      echo "$candidate"
      return
    fi
  done

  echo "Python 3.11+ is required. Set PYTHON_BIN=/path/to/python3.11 if needed." >&2
  exit 1
}

PYTHON_BIN_RESOLVED="$(resolve_python)"

PYTHON_VERSION="$("$PYTHON_BIN_RESOLVED" - <<'PY'
import sys
print(f"{sys.version_info.major}.{sys.version_info.minor}")
PY
)"

"$PYTHON_BIN_RESOLVED" - <<'PY'
import sys
if sys.version_info < (3, 11):
    raise SystemExit("Python 3.11+ is required.")
PY

mkdir -p config chats logs web_inputs debates

if [ ! -f .env.local ] && [ -f .env.example ]; then
  cp .env.example .env.local
  echo "Created .env.local from .env.example"
fi

if [ ! -f config/models.local.toml ] && [ -f config/models.example.toml ]; then
  cp config/models.example.toml config/models.local.toml
  echo "Created config/models.local.toml from config/models.example.toml"
fi

chmod +x scripts/start-web.sh scripts/doctor.sh

echo "Bootstrap complete with Python $PYTHON_VERSION"
echo "Next: edit .env.local and config/models.local.toml if you want API models."
echo "Then run: ./scripts/doctor.sh"
