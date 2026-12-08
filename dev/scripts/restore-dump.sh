#!/usr/bin/env bash
# dev/dump/ 의 덤프를 지금 떠 있는 개발 DB 에 다시 넣는다 (기존 gamenuri 데이터는 지워짐).
#   ./dev/scripts/restore-dump.sh            # compose 환경
#   MODE=stack ./dev/scripts/restore-dump.sh # stack(단일 노드 swarm) 환경
#   ONLY=mariadb | ONLY=mongo                # 한쪽만
set -euo pipefail
cd "$(dirname "$0")/../.."
MODE=${MODE:-compose}
ONLY=${ONLY:-all}

cid() {   # 서비스 이름 → 컨테이너 ID
  if [[ "$MODE" == stack ]]; then
    docker ps -qf "label=com.docker.swarm.service.name=gamenuri-dev-stack_$1" | head -1
  else
    docker compose -f dev/docker-compose.yml --env-file dev/.env ps -q "$1" | head -1
  fi
}

find dev/dump -type f \( -iname '*.sql' -o -iname '*.sql.gz' -o -iname '*.archive' -o -iname '*.archive.gz' \) | grep -q . \
  || { echo "✗ dev/dump/ 아래에 덤프(*.sql · *.sql.gz · *.archive(.gz))가 없다"; exit 1; }

if [[ "$ONLY" != mongo ]]; then
  c=$(cid mariadb); [[ -n "$c" ]] || { echo "✗ mariadb 컨테이너 없음 (먼저 up)"; exit 1; }
  read -r -p "gamenuri DB 를 지우고 덤프로 다시 채운다. 계속할까? [y/N] " ok; [[ "$ok" == y ]] || exit 1
  docker exec -i "$c" bash -c 'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" -e "DROP DATABASE IF EXISTS gamenuri; CREATE DATABASE gamenuri DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;" \
    && bash /docker-entrypoint-initdb.d/10-load.sh'
fi

if [[ "$ONLY" != mariadb ]]; then
  if [[ "$MODE" == stack ]]; then
    c=$(cid mongo)
    [[ -n "$c" ]] && docker exec -i -e FORCE=1 -e MONGO_HOST=localhost:27017 "$c" bash /scripts/init-mongo.sh || echo "= mongo 없음 (건너뜀)"
  elif [[ -n "$(cid mongo)" ]]; then
    docker compose -f dev/docker-compose.yml --env-file dev/.env --profile pipeline run --rm -e FORCE=1 mongo-init
  else
    echo "= mongo 가 안 떠 있음 (--profile pipeline) → Mongo 덤프는 건너뜀"
  fi
fi
echo "✔ 복원 끝"
