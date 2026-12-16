#!/usr/bin/env bash
# 종합 점검 (4대 리소스 · 요청 경로 · 데이터 경로 · 판단 · 추천 조치)
#   ./dev/scripts/status.sh          # Slack 으로 보냄
#   JSON=1 ./dev/scripts/status.sh   # 화면에 JSON 만 (Slack 안 보냄)
set -euo pipefail
cd "$(dirname "$0")/../.."
C="docker compose -f dev/docker-compose.yml --env-file dev/.env --profile monitoring"
# ai-monitor 를 막 재시작했으면 뜰 때까지 기다린다 (최대 30초)
$C exec -T ai-monitor python -c "
import time, urllib.request as u
for _ in range(30):
    try:
        u.urlopen('http://127.0.0.1:8000/health', timeout=2); break
    except OSError:
        time.sleep(1)
else:
    raise SystemExit('ai-monitor 가 30초 안에 뜨지 않음 → logs ai-monitor 확인')"
if [[ "${JSON:-0}" == 1 ]]; then
  $C exec -T ai-monitor python -c "
import json, urllib.request as u
print(json.dumps(json.load(u.urlopen('http://127.0.0.1:8000/status', timeout=60)), ensure_ascii=False, indent=2))"
else
  $C exec -T ai-monitor python -c "
import urllib.request as u
r = u.urlopen(u.Request('http://127.0.0.1:8000/status/report', b'', method='POST'), timeout=90)
print(r.status, r.read().decode())" && echo "✔ Slack 으로 보냄"
fi
