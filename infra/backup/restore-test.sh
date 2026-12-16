#!/usr/bin/env bash
# 자동 복구 시험 — "복구해 보지 않은 백업은 백업이 아니다" (infra/backup/README.md 7장).
#   최신 node0 백업을 **버리는 컨테이너**(네트워크 없음 · 운영 DB 와 무관)에 실제로 되살리고,
#   건수 · 최신 시각을 확인한 뒤 컨테이너를 지운다. 걸린 시간 = 데이터 복구 시간(RTO 의 일부) 실측.
#   node0 gamenuri-restore-test.timer 가 매주 일 01:40 KST 에 부른다 (root). 손으로: sudo bash 이 파일
#
#   운영 DB 는 건드리지 않는다: deploy/restore.sh(임시 DB 도 운영 DB 서버 안)와 달리 서버 자체가 따로다.
#   이미지는 지금 돌고 있는 mariadb-pr · mongodb-pr 와 같은 것 (같은 버전에서 되살아나야 의미가 있다)
#   결과: 로그 + $STORE/.restore-test (마지막 결과 한 줄 · 사람이 볼 때)
#   --drill : 부분 복구 훈련(README 8.6 B1)도 한다 — 같은 버리는 DB 안에서 찜 테이블을 지우고(사고 흉내)
#             Runbook 대로 임시 DB(gamenuri_restore) → 그 테이블만 INSERT … SELECT 로 되돌려 체크섬이 같은지 본다
set -euo pipefail
DRILL=0; [[ ${1:-} == --drill ]] && DRILL=1
STORE=${BACKUP_STORE:-/srv/gamenuri/backup}
PROJECT=${COMPOSE_PROJECT:-gamenuri-compose}
MAX_LAG_DAYS=${MAX_LAG_DAYS:-2}     # 마지막 가격 수집이 백업 시각보다 이만큼 넘게 오래되면 경고
NAME=gamenuri-restore-test
T0=$SECONDS
DIR=""

img_of() {   # 돌고 있는 compose 서비스의 이미지. 없으면 환경 변수로 받는다
  local id
  id=$(docker ps -q --filter "label=com.docker.compose.project=$PROJECT" \
                    --filter "label=com.docker.compose.service=$1" | head -1)
  [[ -n $id ]] && docker inspect -f '{{.Config.Image}}' "$id"
}
MARIADB_IMAGE=${MARIADB_IMAGE:-$(img_of mariadb-pr || true)}
MONGO_IMAGE=${MONGO_IMAGE:-$(img_of mongodb-pr || true)}
[[ -n $MARIADB_IMAGE && -n $MONGO_IMAGE ]] \
  || { echo "restore-test FAILED: mariadb-pr · mongodb-pr 이미지를 모른다 (MARIADB_IMAGE · MONGO_IMAGE 로 지정)" >&2; exit 1; }

result() {   # 마지막 결과를 남긴다 (성공 · 실패 모두)
  echo "$(date -Is) $1 ${DIR##*/} ${2:-}" > "$STORE/.restore-test" 2>/dev/null || true
}
cleanup() { docker rm -f -v "$NAME-mariadb" "$NAME-mongo" >/dev/null 2>&1 || true; }
trap 'rc=$?; cleanup; [[ $rc == 0 ]] || result FAILED "rc=$rc"; exit $rc' EXIT
cleanup   # 지난번에 남은 것이 있으면

# 1) 최신 백업 폴더 + 체크섬
DIR=$(ls -1d "$STORE"/20??-??-?? 2>/dev/null | tail -1)
[[ -n $DIR && -f $DIR/SHA256SUMS ]] || { echo "restore-test FAILED: $STORE 에 백업이 없다" >&2; exit 1; }
(cd "$DIR" && sha256sum --quiet -c SHA256SUMS)
SNAP=$(cat "$DIR/SNAPSHOT_AT" 2>/dev/null || echo "?")
echo "▶ 대상 ${DIR##*/} (스냅샷 $SNAP) · $MARIADB_IMAGE · $MONGO_IMAGE"

# 2) 버리는 DB 두 개 — 네트워크 없음(--network none), 비밀번호 없음(밖에서 닿을 수 없다), 데이터는 익명 볼륨(-v 로 같이 지움)
#    메모리를 묶어 운영 컨테이너와 다투지 않게 한다
docker run -d --name "$NAME-mariadb" --network none --memory 1g \
  -e MARIADB_ALLOW_EMPTY_ROOT_PASSWORD=1 -e MARIADB_DATABASE=gamenuri \
  "$MARIADB_IMAGE" --innodb-buffer-pool-size=256M >/dev/null
docker run -d --name "$NAME-mongo" --network none --memory 2g \
  "$MONGO_IMAGE" mongod --wiredTigerCacheSizeGB 0.5 >/dev/null
for i in $(seq 60); do
  # TCP 로 확인: 이미지의 첫 기동은 네트워크 없는 임시 서버로 초기화한 뒤 다시 뜬다 → 소켓만 보면 너무 일찍 시작한다
  docker exec "$NAME-mariadb" mariadb -h 127.0.0.1 -e 'SELECT 1' gamenuri >/dev/null 2>&1 \
    && docker exec "$NAME-mongo" mongosh --quiet --eval 'db.runCommand({ping:1}).ok' >/dev/null 2>&1 && break
  [[ $i == 60 ]] && { echo "restore-test FAILED: 시험 DB 가 2분 안에 뜨지 않았다" >&2; exit 1; }
  sleep 2
done

# 3) 되살리기 (시간을 따로 잰다)
t=$SECONDS
gzip -dc "$DIR/mariadb.sql.gz" | docker exec -i "$NAME-mariadb" mariadb gamenuri
T_MARIADB=$((SECONDS - t)); t=$SECONDS
docker exec -i "$NAME-mongo" mongorestore --quiet --gzip --archive --nsInclude 'gamenuri_raw.*' \
  < "$DIR/mongo.archive.gz"
T_MONGO=$((SECONDS - t))

# 4) 확인 — 핵심 테이블이 비어 있지 않은가, 마지막 가격이 백업 시각 근처인가
q() { docker exec "$NAME-mariadb" mariadb -N -B gamenuri -e "$1"; }
TABLES=$(q "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='gamenuri'")
GAMES=$(q "SELECT COUNT(*) FROM games")
USERS=$(q "SELECT COUNT(*) FROM users")
PH=$(q "SELECT COUNT(*) FROM price_history")
LAST_PRICE=$(q "SELECT DATE_FORMAT(MAX(collected_at),'%Y-%m-%dT%H:%i:%sZ') FROM price_history")
MONGO_DOCS=$(docker exec "$NAME-mongo" mongosh --quiet --eval '
  const d = db.getSiblingDB("gamenuri_raw"); let n = 0;
  d.getCollectionNames().forEach(c => { n += d[c].estimatedDocumentCount(); }); print(n)')
echo "  MariaDB  테이블 $TABLES · games $GAMES · users $USERS · price_history $PH (마지막 $LAST_PRICE) — ${T_MARIADB}초"
echo "  MongoDB  gamenuri_raw 문서 $MONGO_DOCS — ${T_MONGO}초"

fail=()
(( TABLES >= 10 ))    || fail+=("MariaDB 테이블 $TABLES 개")
(( GAMES > 0 ))       || fail+=("games 0건")
(( PH > 0 ))          || fail+=("price_history 0건")
(( MONGO_DOCS > 0 ))  || fail+=("MongoDB 0건")
if (( ${#fail[@]} )); then
  echo "restore-test FAILED: ${fail[*]}" >&2; exit 1
fi
if [[ $SNAP != "?" && -n $LAST_PRICE && $LAST_PRICE != NULL ]]; then
  lag=$(( ($(date -d "$SNAP" +%s) - $(date -d "$LAST_PRICE" +%s)) / 86400 ))
  (( lag <= MAX_LAG_DAYS )) || echo "  ⚠ 마지막 가격이 백업 시각보다 ${lag}일 이르다 — 수집이 멈췄는지 확인 (복구 자체는 성공)"
fi

DRILL_MSG=""
if [[ $DRILL == 1 ]]; then
  # 부분 복구 훈련 (B1) — 모두 버리는 컨테이너 안. 운영 DB 와 무관
  echo "▶ 부분 복구 훈련: 찜(wishlists) 테이블을 지웠다고 치고 그 테이블만 되돌린다"
  N0=$(q "SELECT COUNT(*) FROM wishlists"); C0=$(q "CHECKSUM TABLE wishlists" | cut -f2)
  (( N0 > 0 )) || echo "  ⚠ wishlists 가 0건이라 훈련 의미가 작다 (절차 · 시간만 확인)"
  q "DELETE FROM wishlists"                                    # 사고
  echo "  사고: wishlists $N0 → $(q "SELECT COUNT(*) FROM wishlists")건"
  t=$SECONDS
  docker exec "$NAME-mariadb" mariadb -e "CREATE DATABASE gamenuri_restore"
  gzip -dc "$DIR/mariadb.sql.gz" | docker exec -i "$NAME-mariadb" mariadb gamenuri_restore   # Runbook 3장 (임시 DB)
  q "INSERT IGNORE INTO gamenuri.wishlists SELECT * FROM gamenuri_restore.wishlists"         # Runbook 3장 (R3)
  T_DRILL=$((SECONDS - t))
  N1=$(q "SELECT COUNT(*) FROM wishlists"); C1=$(q "CHECKSUM TABLE wishlists" | cut -f2)
  [[ $N1 == "$N0" && $C1 == "$C0" ]] \
    || { echo "restore-test FAILED: 부분 복구 뒤 wishlists 가 다르다 ($N0 → $N1, 체크섬 $C0 → $C1)" >&2; exit 1; }
  echo "  되돌림: wishlists $N1건 · 체크섬 같음 — ${T_DRILL}초 (임시 DB 복원 포함)"
  DRILL_MSG=" drill_wishlists $N1 drill ${T_DRILL}s"
fi

TOTAL=$((SECONDS - T0))
result OK "mariadb ${T_MARIADB}s mongo ${T_MONGO}s total ${TOTAL}s games $GAMES users $USERS mongo_docs $MONGO_DOCS$DRILL_MSG"
echo "restore-test ok ${DIR##*/} — 데이터 복구 MariaDB ${T_MARIADB}초 · MongoDB ${T_MONGO}초 · 전체 ${TOTAL}초 (시험 DB 기동 포함)"
