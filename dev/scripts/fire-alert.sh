#!/usr/bin/env bash
# AI 모니터링 시험용 경보 보내기 (--profile monitoring 이 떠 있어야 함)
#   ./dev/scripts/fire-alert.sh            # Alertmanager 에 가짜 경보 → 운영과 같은 길로 ai-monitor 까지
#   DIRECT=1 ./dev/scripts/fire-alert.sh   # ai-monitor /alerts 에 바로 (ai-monitor/tests/sample-alert.json)
#   NAME=BackendSlow SEVERITY=warning ./dev/scripts/fire-alert.sh
#   SERVICE=api ./dev/scripts/fire-alert.sh   # 이 서비스 재시작 체크박스가 붙는다 (기본 api)
set -euo pipefail
cd "$(dirname "$0")/../.."
C="docker compose -f dev/docker-compose.yml --env-file dev/.env --profile monitoring"
if [[ "${DIRECT:-0}" == 1 ]]; then
  $C exec -T ai-monitor python -c "
import json, urllib.request as u
body = open('/app/ai-monitor/tests/sample-alert.json', 'rb').read()
r = u.urlopen(u.Request('http://127.0.0.1:8000/alerts', body, {'content-type': 'application/json'}), timeout=60)
print(r.status, r.read().decode())"
else
  NAME=${NAME:-DevTestAlert}; SEV=${SEVERITY:-warning}; SVC=${SERVICE:-api}
  $C exec -T alertmanager wget -qO- --header 'Content-Type: application/json' --post-data "[{
    \"labels\": {\"alertname\": \"$NAME\", \"severity\": \"$SEV\", \"service\": \"$SVC\", \"job\": \"backend\"},
    \"annotations\": {\"summary\": \"개발용 시험 경보 ($NAME)\", \"description\": \"fire-alert.sh 로 보낸 가짜 경보\"}
  }]" http://localhost:9093/api/v2/alerts && echo "✔ Alertmanager 에 보냄 → 약 10초 뒤 ai-monitor 로그 확인"
fi
echo "로그: $C logs -f ai-monitor"
