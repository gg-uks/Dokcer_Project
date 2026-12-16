#!/usr/bin/env bash
# 로컬 스택 정리.  ./deploy/local/local-down.sh          스택만 내림 (데이터 볼륨 · secret 유지 → 다시 올리면 이어서)
#                  PURGE=1 ./deploy/local/local-down.sh  볼륨 · secret · 이미지까지 전부 삭제 (처음부터)
set -euo pipefail
cd "$(dirname "$0")/.."
docker stack rm gamenuri
echo "스택 삭제 요청 · 정리 대기..."; for i in $(seq 90); do docker network ls -q --filter label=com.docker.stack.namespace=gamenuri | grep -q . || break; sleep 2; done
if [[ "${PURGE:-0}" == 1 ]]; then
  docker volume ls -q --filter label=com.docker.stack.namespace=gamenuri | xargs -r docker volume rm
  docker secret ls -q | xargs -r docker secret rm >/dev/null
  docker images -q 'local/gamenuri/*' | xargs -r docker rmi -f >/dev/null
  rm -rf ./.secrets
  echo "볼륨 · secret · 이미지 삭제 완료 (swarm 자체는 docker swarm leave --force 로 해제)"
fi
