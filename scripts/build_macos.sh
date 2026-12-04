#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "==> 1/3 Building React frontend..."
cd "$ROOT/frontend"
npm install
npm run build

echo "==> 2/3 Preparing Python venv & building macOS sidecar..."
cd "$ROOT/backend"
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install --quiet -r requirements.txt pyinstaller
.venv/bin/python "$ROOT/scripts/build_sidecar.py"

echo "==> 3/3 Building Tauri v2 Desktop App (.app & .dmg)..."
cd "$ROOT/desktop"
npm install
npm run build

echo ""
echo "Done! macOS app bundle & DMG located under desktop/src-tauri/target/release/bundle/"
