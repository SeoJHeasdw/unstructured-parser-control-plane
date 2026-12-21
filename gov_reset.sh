#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
for python in backend/.venv/bin/python backend/.venv/Scripts/python.exe; do
  if [ -x "$python" ]; then exec "$python" scripts/console.py gov-reset "$@"; fi
done
echo "[error] 아직 설치되지 않았습니다. 먼저 ./setup.sh 를 실행하세요." >&2
exit 1
