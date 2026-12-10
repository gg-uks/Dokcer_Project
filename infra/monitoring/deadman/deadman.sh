#!/usr/bin/env bash
# 바깥 감시 (dead man's switch) — 모니터링 노드(mon1)가 통째로 죽어도 알 수 있게.
#
# Prometheus · Alertmanager · ai-monitor 가 모두 mon1 에 있어서, mon1 이 꺼지면 '알릴 주체'도 같이 죽는다.
# 이 스크립트는 Swarm 밖의 VM(devops)에서 1분마다 돌며 mon1 을 바깥에서 확인하고,
# 3번 연속 실패하면 Slack 에 직접 알린다 (복구되면 한 번 더 알림).
#
# 설정: /etc/gamenuri/deadman.env (권한 600, 레포에 넣지 않음)
#   SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...   # 필수
#   MON_HOST=192.168.56.41                                    # mon1
#   CHECKS="node:9100/metrics grafana:3000/api/health"        # 이름:포트/경로 (공백으로 여러 개)
#   FAIL_LIMIT=3
set -uo pipefail

ENV_FILE="${DEADMAN_ENV:-/etc/gamenuri/deadman.env}"
# shellcheck disable=SC1090
[[ -r "$ENV_FILE" ]] && source "$ENV_FILE"
: "${SLACK_WEBHOOK_URL:?SLACK_WEBHOOK_URL 이 없음 ($ENV_FILE)}"
MON_HOST="${MON_HOST:-192.168.56.41}"
CHECKS="${CHECKS:-node:9100/metrics grafana:3000/api/health}"
FAIL_LIMIT="${FAIL_LIMIT:-3}"
STATE_DIR="${STATE_DIR:-/var/lib/gamenuri-deadman}"
mkdir -p "$STATE_DIR"

failed=()
for c in $CHECKS; do
  name="${c%%:*}"; rest="${c#*:}"
  if ! curl -fsS -o /dev/null --max-time 5 "http://${MON_HOST}:${rest}" 2>/dev/null; then
    failed+=("$name(:${rest%%/*})")
  fi
done

count_file="$STATE_DIR/fail_count"; alerted_file="$STATE_DIR/alerted"
count=$(cat "$count_file" 2>/dev/null || echo 0)

slack() {
  local text="$1"
  curl -fsS -o /dev/null --max-time 10 -H 'Content-Type: application/json' \
    --data "$(printf '{"text": "%s"}' "$text")" "$SLACK_WEBHOOK_URL" \
    || logger -t gamenuri-deadman "Slack 전송 실패"
}

if ((${#failed[@]})); then
  count=$((count + 1)); echo "$count" > "$count_file"
  logger -t gamenuri-deadman "mon1 확인 실패 ${count}회: ${failed[*]}"
  if ((count >= FAIL_LIMIT)) && [[ ! -e "$alerted_file" ]]; then
    slack ":rotating_light: *모니터링 노드 응답 없음* (바깥 감시)\n${MON_HOST} 에서 ${failed[*]} 가 ${count}분째 응답하지 않습니다.\nPrometheus · Alertmanager · ai-monitor 가 같이 멈췄을 수 있어 *다른 경보가 오지 않습니다*.\n확인: mon1 VM 이 켜져 있는지 · docker service ps gamenuri_prometheus"
    date +%s > "$alerted_file"
  fi
else
  if [[ -e "$alerted_file" ]]; then
    slack ":white_check_mark: *모니터링 노드 복구* (바깥 감시) — ${MON_HOST} 다시 응답"
    rm -f "$alerted_file"
  fi
  echo 0 > "$count_file"
fi
