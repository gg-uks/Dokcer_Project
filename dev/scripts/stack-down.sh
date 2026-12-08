#!/usr/bin/env bash
# 개발 stack 내리기. PURGE=1 이면 볼륨(DB 데이터)까지 삭제 → 다음에 올리면 덤프부터 다시 들어감
set -euo pipefail
docker stack rm gamenuri-dev-stack
if [[ "${PURGE:-0}" == 1 ]]; then
  sleep 15
  docker volume ls -q --filter label=com.docker.stack.namespace=gamenuri-dev-stack | xargs -r docker volume rm
  echo "✔ 볼륨 삭제"
fi
