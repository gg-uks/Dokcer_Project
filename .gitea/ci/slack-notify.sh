#!/usr/bin/env bash
# Slack #ci-cd 로 한 줄 알림을 보낸다 — release.yml(배포 결과) · ci.yml(main 빌드 실패) · zap.yml(매일 검사 실패)
#   사용: bash .gitea/ci/slack-notify.sh "<메시지>"     (Slack mrkdwn: *굵게* · <주소|글자>)
#   환경 변수: SLACK_WEBHOOK_URL (Gitea Actions Secret — Slack Incoming Webhook, #ci-cd 채널. 레포에 넣지 않는다)
#             GITHUB_SERVER_URL · GITHUB_REPOSITORY · GITHUB_RUN_NUMBER (러너가 채움 → 메시지 끝에 실행 링크)
#             NO_RUN_LINK=1 이면 실행 링크를 붙이지 않는다 (PR 알림처럼 실행 자체가 볼 거리가 아닐 때)
#   알림은 부가 기능이다: 주소가 없거나 보내기에 실패해도 job 을 실패시키지 않는다 (exit 0).
#   PR 이벤트에서는 부르지 않는다 (워크플로의 if 가 막는다).
set -uo pipefail
REGISTRY=${REGISTRY:-harbor.gamenuri.internal:8443}
text=${1:?메시지가 필요하다}

if [[ -z "${SLACK_WEBHOOK_URL:-}" ]]; then
  echo "(Slack 알림 건너뜀: SLACK_WEBHOOK_URL 시크릿이 없다) $text"
  exit 0
fi

if [[ -z "${NO_RUN_LINK:-}" && -n "${GITHUB_SERVER_URL:-}" && -n "${GITHUB_REPOSITORY:-}" && -n "${GITHUB_RUN_NUMBER:-}" ]]; then
  text+=" · <${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_NUMBER}|실행 #${GITHUB_RUN_NUMBER}>"
fi

# JSON 문자열로 (러너에 jq · python 이 있다고 기대하지 않는다)
esc() {
  local s=$1
  s=${s//\\/\\\\}; s=${s//\"/\\\"}
  s=${s//$'\r'/}; s=${s//$'\n'/\\n}; s=${s//$'\t'/\\t}
  printf '%s' "$s"
}
payload="{\"text\":\"$(esc "$text")\"}"

# 주소는 명령줄에 올리지 않는다 (ps 로 보임) — curl 은 설정 파일(stdin), python 은 환경 변수로
if command -v curl >/dev/null; then
  printf 'url = "%s"\n' "$SLACK_WEBHOOK_URL" \
    | curl -fsS -m 10 -K - -H 'Content-Type: application/json' --data-binary "$payload" -o /dev/null
  rc=$?
else
  printf '%s' "$payload" | docker run --rm -i -e SLACK_WEBHOOK_URL "$REGISTRY/dockerhub/library/python:3.12-slim" python -c '
import os, sys, urllib.request
req = urllib.request.Request(os.environ["SLACK_WEBHOOK_URL"], sys.stdin.buffer.read(),
                             {"Content-Type": "application/json"})
urllib.request.urlopen(req, timeout=10)'
  rc=$?
fi
if [[ $rc -eq 0 ]]; then echo "Slack 알림 보냄: $text"; else echo "Slack 알림 실패 (rc=$rc) — job 결과와는 무관: $text"; fi
exit 0
