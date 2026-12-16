#!/usr/bin/env bash
# 장애 시연 — 일부러 장애를 내고 "감지 → Slack AI 판단 → 조치 → 복구 → 장애 보고서" 를 보여 준다.
# (dev compose + --profile monitoring 이 떠 있어야 함. 화면: Grafana '00 관제 현황판' · Slack 채널)
#
#   ./dev/scripts/demo.sh api-down   # ① 백엔드(api) 중지 → 약 3초 안에 🔴 (AI 해석은 몇 초 뒤 같은 메시지에) 경보 + '재시작' 체크박스 → 눌러서 복구
#   ./dev/scripts/demo.sh errors     # ② 에러 로그 폭주(시연용 문구) → 약 1분 뒤 '에러 로그 급증' (Loki 로그 경보)
#   ./dev/scripts/demo.sh crash      # ③ Traceback 로그 → 15~30초 뒤 🚨 '비정상 종료 로그' (critical)
#   ./dev/scripts/demo.sh cpu        # ④ CPU 과부하 → 1~2분 뒤 'CPU 과부하 · 가장 많이 쓰는 컨테이너 api'
#   ./dev/scripts/demo.sh valkey-down # ⑤ 캐시(Valkey) 중지 → 약 30초 뒤 'Valkey 다운' (07 데이터베이스)
#   ./dev/scripts/demo.sh backup-fail # ⑥ 백업 실패 결과를 보냄 → 바로 '백업 실패' 🚨 (backup-ok 로 되돌림)
#   ./dev/scripts/demo.sh watchdog   # ⑦ Alertmanager 중지 → 감시 신호가 끊겨 '감시 시스템 응답 없음' (WATCHDOG_TIMEOUT_SEC 뒤)
#   ./dev/scripts/demo.sh status     # 지금 울리는 경보 · 장애 현황 표
#   ./dev/scripts/demo.sh stop       # 시연 정리 (부하 멈춤 · api 다시 켬) — 조치 버튼을 안 눌렀을 때
#
# 실제 데이터는 건드리지 않는다: 컨테이너 중지/시작 · 로그 줄 쓰기 · CPU 계산만 한다.
set -euo pipefail
cd "$(dirname "$0")/../.."
C="docker compose -f dev/docker-compose.yml --env-file dev/.env --profile monitoring"
SVC=${SVC:-api}                       # 장애를 낼 서비스 (compose 서비스 이름)
CPU_SEC=${CPU_SEC:-180}               # cpu 시나리오 길이(초). 판정이 1분 평균

say() { printf '\n\033[1m▶ %s\033[0m\n' "$*"; }
# 앱(PID 1)의 표준 출력에 직접 쓴다 → docker 로그 → Alloy → Loki 에 그 서비스 로그로 들어간다
emit() { $C exec -T "$SVC" sh -c "$1" ; }

case "${1:-}" in
  api-down)
    say "① $SVC 중지 — 요청 경로 ② 백엔드가 응답하지 않게 만든다"
    $C stop "$SVC"
    cat <<EOF
  지켜볼 곳
   - Slack: 15~30초 뒤 / Grafana 관제 현황판: 10초마다 새로고침 → 배너 빨강 · 장애 현황 '처리 중'
   - Slack: 🔴 이상 감지 — AI 원인 판단 + '$SVC 재시작' 체크박스
  복구: Slack 에서 체크 → [선택한 조치 실행]  (안 누르면: ./dev/scripts/demo.sh stop)
   → 15~30초 뒤 ✅ 복구 알림 + 장애 보고서(스레드) · 현황판 '처리 완료'
EOF
    ;;
  errors)
    say "② $SVC 에 에러 로그 40줄 (1초 간격, 시연용 문구)"
    emit 'for i in $(seq 40); do
            echo "level=error msg=\"[시연] 주문 DB 연결 실패: connection refused (retry $i)\"" > /proc/1/fd/1
            sleep 1
          done' &
    cat <<EOF
  지켜볼 곳 (기준: 1분에 10줄 넘는 상태가 30초 계속)
   - Grafana '05 로그 · 에러': 바로 빨간 줄이 쌓임
   - 약 1분 뒤 Slack ⚠️ '에러 로그 급증' — AI 가 최근 에러 로그(가림 처리)를 읽고 원인 추정
   - 로그가 멈추고 1~2분 지나면 자동 복구 알림
EOF
    wait
    ;;
  crash)
    say "③ $SVC 에 Python Traceback 5번 (비정상 종료처럼 보이는 로그)"
    emit 'for i in 1 2 3 4 5; do
            printf "Traceback (most recent call last):\n  File \"/app/demo.py\", line %s, in handler\nRuntimeError: [시연] 메모리 부족으로 작업자 종료\n" $i > /proc/1/fd/1
            sleep 2
          done'
    cat <<EOF
  지켜볼 곳 (기준: 한 번이라도 · critical · Loki 15초마다 계산)
   - 15~30초 뒤 Slack 🚨 '비정상 종료 로그' + '$SVC 재시작' 체크박스
EOF
    ;;
  cpu)
    N=$($C exec -T "$SVC" nproc | tr -d '\r')
    say "④ $SVC 안에서 CPU ${N}코어를 ${CPU_SEC}초 동안 100% 사용"
    $C exec -T -d "$SVC" sh -c "for i in \$(seq $N); do timeout $CPU_SEC python -c 'while True: pass' & done; wait"
    cat <<EOF
  지켜볼 곳 (판정: 노드 CPU 1분 평균 75% 경고 · 90% 위험)
   - Grafana '03 노드 · 컨테이너': CPU 그래프가 바로 오름
   - 1~2분 뒤 Slack '주의 필요 — CPU' · '가장 많이 쓰는 컨테이너 $SVC' + 재시작 제안
   - ${CPU_SEC}초 뒤 저절로 멈추고 1~2분 뒤 복구 알림 (바로 멈추기: ./dev/scripts/demo.sh stop)
EOF
    ;;
  valkey-down)
    say "⑤ Valkey(캐시 · 세션) 중지"
    $C stop valkey
    cat <<EOF2
  지켜볼 곳
   - Grafana '07 데이터베이스': Valkey '멈춤' · 30초 뒤 Slack 🚨 'Valkey 다운'
  복구: $C start valkey   (또는 ./dev/scripts/demo.sh stop)
EOF2
    ;;
  backup-ok|backup-fail)
    OK=$([ "$1" = backup-ok ] && echo 1 || echo 0)
    say "⑥ 백업 결과 보내기 (성공=$OK) — 운영에서는 매일 03시 backup 이 직접 보낸다"
    NOW=$(date +%s)
    {
      echo "gamenuri_backup_last_run_timestamp_seconds $NOW"
      echo "gamenuri_backup_last_run_success $OK"
      echo "gamenuri_backup_last_run_duration_seconds 42"
      if [ "$OK" = 1 ]; then
        echo "gamenuri_backup_last_success_timestamp_seconds $NOW"
        echo 'gamenuri_backup_size_bytes{target="mariadb"} 1048576'
        echo 'gamenuri_backup_size_bytes{target="mongo"} 5242880'
      fi
    } | $C exec -T ai-monitor python -c 'import sys, urllib.request as u
u.urlopen(u.Request("http://pushgateway:9091/metrics/job/gamenuri_backup", sys.stdin.buffer.read(), method="POST"), timeout=5)'
    echo "  → Grafana '07 데이터베이스' 백업 칸 · 실패면 몇 초 뒤 Slack 🚨 '백업 실패'"
    ;;
  watchdog)
    T=$($C exec -T ai-monitor python -c "from ai_monitor.config import get_settings as g; print(g().watchdog_timeout_sec)" | tr -d '\r')
    say "⑦ Alertmanager 중지 — 감시 시스템이 죽으면 다른 경보도 안 온다 (조용함 ≠ 정상)"
    $C stop alertmanager
    cat <<EOF2
  지켜볼 곳
   - 약 ${T}초 뒤 Slack 🚨 '감시 시스템 응답 없음' — ai-monitor 가 Alertmanager 를 거치지 않고 직접 보냄
  복구: ./dev/scripts/demo.sh stop  → 1~2분 뒤 ✅ '감시 시스템 복구'
EOF2
    ;;
  status)
    say "울리는 경보 (Alertmanager)"
    $C exec -T alertmanager wget -qO- http://localhost:9093/api/v2/alerts | python3 -c "
import json, sys
a = [x for x in json.load(sys.stdin) if x['status']['state'] == 'active']
print('\n'.join(f\"  {x['labels']['alertname']} · {x['labels'].get('service', '')} — {x['annotations'].get('summary', '')}\" for x in a) or '  (없음)')"
    say "장애 현황 (ai-monitor — 관제 현황판 표와 같음)"
    $C exec -T ai-monitor python -c "
import json, urllib.request as u
for r in json.load(u.urlopen('http://127.0.0.1:8000/incidents/board'))[:6]:
    print(f\"  {r['ago']:>7} | {r['state']} | {r['service']} — {r['title']} ({r['minutes']}분) · id {r['id']}\")"
    echo "  보고서 보기: $C exec -T ai-monitor python -c \"import urllib.request as u;print(u.urlopen('http://127.0.0.1:8000/incidents/<id>').read().decode())\""
    ;;
  stop)
    say "시연 정리"
    # python:slim 에는 pkill 이 없어 /proc 에서 부하 프로세스를 찾아 끈다
    $C exec -T "$SVC" python -c "
import os, signal
for p in filter(str.isdigit, os.listdir('/proc')):
    try:
        if b'while True' + b': pass' in open(f'/proc/{p}/cmdline', 'rb').read():
            os.kill(int(p), signal.SIGKILL)
    except OSError:
        pass" 2>/dev/null || true
    $C start "$SVC" valkey alertmanager >/dev/null \
      && echo "  ✔ $SVC · valkey · alertmanager 켜짐 · CPU 부하 멈춤 → 몇 초 뒤 복구 알림"
    ;;
  *)
    sed -n '2,12p' "$0"; exit 1 ;;
esac
