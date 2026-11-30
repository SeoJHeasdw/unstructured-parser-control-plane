#!/usr/bin/env bash
# 비정형 관리 콘솔 데이터 초기화 (macOS·Linux·Git Bash): 문서·파싱 결과·검수 요청·에이전트 작업 이력을 지운다.
#   ./reset.sh [--yes]       자세한 옵션: ./reset.sh --help
# 설치·.env·모델 연결 설정·원래 문서 폴더는 남긴다. 로직은 모두 scripts/console.py 에 있다.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
for python in backend/.venv/bin/python backend/.venv/Scripts/python.exe; do
  if [ -x "$python" ]; then exec "$python" scripts/console.py reset "$@"; fi
done
echo "[error] 아직 설치되지 않았습니다. 먼저 ./setup.sh 를 실행하세요." >&2
exit 1
