#!/bin/zsh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$PROJECT_ROOT"

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required." >&2
  exit 1
fi

PYTHON_VERSION="$(python3 - <<'PY'
import sys
print(f"{sys.version_info.major}.{sys.version_info.minor}")
PY
)"

python3 - <<'PY'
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

