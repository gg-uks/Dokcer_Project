#!/usr/bin/env bash
# ai-monitor AI 기능 시험 (ai-monitor/README.md ①~⑥)
#   ./dev/scripts/ai.sh incidents          ① 장애 기록 목록
#   ./dev/scripts/ai.sh incident <id>      ① 장애 보고서 마크다운
#   ./dev/scripts/ai.sh pipeline           ③ 파이프라인 점검 결과 (화면만)
#   ./dev/scripts/ai.sh pipeline-report    ③ 파이프라인 점검 → Slack
#   ./dev/scripts/ai.sh ask "질문"          ④ 질문 응답 (화면)
#   ./dev/scripts/ai.sh deploy <서비스> [버전]  ⑤ 배포 기록 → DEPLOY_COMPARE_MIN 분 뒤 Slack
#   ./dev/scripts/ai.sh capacity           ⑥ 주간 용량 보고 → Slack
set -euo pipefail
cd "$(dirname "$0")/../.."
C="docker compose -f dev/docker-compose.yml --env-file dev/.env --profile monitoring exec -T ai-monitor"
call() {  # call METHOD PATH [JSON]
  $C python - "$@" <<'PY'
import json, sys, urllib.request as u
method, path = sys.argv[1], sys.argv[2]
data = sys.argv[3].encode() if len(sys.argv) > 3 else (b"" if method == "POST" else None)
req = u.Request("http://127.0.0.1:8000" + path, data, {"Content-Type": "application/json"}, method=method)
body = u.urlopen(req, timeout=120).read().decode()
try:
    print(json.dumps(json.loads(body), ensure_ascii=False, indent=2))
except ValueError:
    print(body)
PY
}
case "${1:-}" in
  incidents)       call GET /incidents ;;
  incident)        call GET "/incidents/${2:?장애 id}" ;;
  pipeline)        call GET /pipeline ;;
  pipeline-report) call POST /pipeline/report ;;
  ask)             call POST /ask "$(python3 -c 'import json,sys;print(json.dumps({"question":sys.argv[1]}))' "${2:?질문}")" ;;
  deploy)          call POST /deploys "{\"service\":\"${2:?서비스}\",\"version\":\"${3:-manual}\"}" ;;
  capacity)        call POST /capacity/report ;;
  *) sed -n '2,9p' "$0"; exit 1 ;;
esac
