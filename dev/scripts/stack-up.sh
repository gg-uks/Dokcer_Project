#!/usr/bin/env bash
# 개발 환경을 단일 노드 Swarm stack 으로 띄운다 (compose 로 이미지 빌드 → swarm init → stack deploy).
#   ./dev/scripts/stack-up.sh        전체
#   LITE=1 ./dev/scripts/stack-up.sh 가볍게 (ES · Kibana · Mongo · Kafka · Connect 제외)
set -euo pipefail
cd "$(dirname "$0")/.."
DEV_DIR=$(pwd); REPO_DIR=$(cd .. && pwd); export DEV_DIR REPO_DIR
[[ -f .env ]] || { cp .env.example .env; echo "+ dev/.env 생성 (.env.example 복사)"; }
set -a; source .env; set +a

echo "▶ 1. 이미지 빌드 (compose 와 같은 이미지)"
docker compose -f docker-compose.yml --env-file .env --profile search --profile pipeline --profile tools build

echo "▶ 2. swarm (없으면 1대짜리로 만든다 · overlay 풀은 사설 대역과 겹치지 않게)"
if [[ "$(docker info -f '{{.Swarm.LocalNodeState}}')" != active ]]; then
  docker swarm init --default-addr-pool 10.21.0.0/16 --default-addr-pool-mask-length 24 >/dev/null
  echo "+ swarm init"
fi

echo "▶ 3. stack deploy (gamenuri-dev-stack)"
docker stack deploy -c docker-stack.yml --resolve-image never gamenuri-dev-stack
if [[ "${LITE:-0}" == 1 ]]; then
  for s in elasticsearch es-init kibana mongo mongo-init kafka kafka-init refiner kafka-connect connect-apply; do
    docker service scale --detach "gamenuri-dev-stack_$s=0" >/dev/null
  done
  echo "= LITE: 검색 · 파이프라인 끔"
fi

echo "▶ 4. DB 준비 기다리는 중 (처음엔 덤프 넣느라 몇 분 걸릴 수 있음)"
for _ in $(seq 120); do
  c=$(docker ps -qf label=com.docker.swarm.service.name=gamenuri-dev-stack_mariadb | head -1)
  [[ -n "$c" ]] && docker exec "$c" healthcheck.sh --connect --innodb_initialized >/dev/null 2>&1 && break
  sleep 5
done
docker stack services gamenuri-dev-stack --format 'table {{.Name}}\t{{.Replicas}}\t{{.Image}}'
echo "✔ http://localhost:${STACK_WEB_PORT:-8090}  (API 문서 http://localhost:${STACK_API_PORT:-8010}/docs · DB localhost:${STACK_DB_PORT:-3307})"
