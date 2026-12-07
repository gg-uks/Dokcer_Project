#!/usr/bin/env bash
# pipeline/connect/apply.sh 를 컨테이너 안에서 그대로 쓰기 위한 감싸개.
# apply.sh 는 ../../.env 를 읽으므로, secrets-env 가 올려 준 환경 변수로 그 파일을 만들어 준다.
#   실행: docker service scale gamenuri_connect-apply=1   (끝나면 자동으로 멈춤)
set -euo pipefail
cd /app
umask 077
{
  echo "KAFKA_CONNECT_URL=${KAFKA_CONNECT_URL:-http://kafka-connect:8083}"
  for v in MARIADB_USER MARIADB_PASSWORD MONGO_URI ES_USER ES_PASSWORD; do
    printf '%s=%q\n' "$v" "${!v:-}"
  done
} > /app/.env
# Connect REST 가 뜰 때까지 기다린다 (최대 3분)
for _ in $(seq 36); do curl -fs "${KAFKA_CONNECT_URL:-http://kafka-connect:8083}/" >/dev/null && break; sleep 5; done
cd /app/pipeline/connect
exec bash apply.sh "$@"
