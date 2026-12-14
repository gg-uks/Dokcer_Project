#!/usr/bin/env bash
# =====================================================================
#  처음 배포 후 1번 — DB 계정 · Mongo 복제 셋 · ES 계정/인덱스 · Kafka 토픽 · Connect 커넥터
#  manager(app1)에서 실행. 각 단계는 그 컨테이너가 떠 있는 노드로 ssh 해서 docker exec 한다.
#  (overlay 는 swarm 밖에서 못 들어가므로 컨테이너 안에서 실행하는 것이 표준)
#  여러 번 실행해도 결과가 같다 (IF NOT EXISTS · --if-not-exists · 있으면 건너뜀)
#  비밀번호는 명령줄 인자로 넘기지 않는다 (ps 에 보인다). DB 관리자 비밀번호는 컨테이너 안
#  /run/secrets 에서 읽고, 새로 만드는 계정의 비밀번호는 표준 입력으로만 넘긴다.
# =====================================================================
set -euo pipefail
exec </dev/null       # docker exec -i 가 터미널 입력을 기다리며 멈추지 않게 (12/14 node0). 필요한 곳은 따로 넘긴다
cd "$(dirname "$0")"
V=./.secrets; R=..    # R = 레포 루트
DB_HOST_PATTERN="10.20.%"
if [[ "${COMPOSE:-0}" == 1 ]]; then V=./.secrets-compose; DB_HOST_PATTERN="172.20.3.%"; fi
if [[ "${TARGET_V2:-0}" == 1 ]]; then DB_HOST_PATTERN="10.11.3.%"; fi
x() {                  # x <서비스> <명령...>  : 그 서비스 task 가 있는 노드에서 docker exec
  local svc="gamenuri_$1"; shift
  local node cid
  if [[ "${COMPOSE:-0}" == 1 ]]; then
    cid=$(docker compose -p gamenuri-compose --env-file .env.compose -f targets/compose.generated.yml ps -q "${svc#gamenuri_}" | head -1)
    [[ -n "$cid" ]] || return 1
    docker exec -i "$cid" "$@"; return
  fi
  if [[ "${LOCAL:-0}" == 1 ]]; then      # 로컬 테스트(노드 1대): ssh 없이 바로
    cid=$(docker ps -qf "label=com.docker.swarm.service.name=$svc" | head -1)
    [[ -n "$cid" ]] || { echo "✗ $svc 실행 중 아님" >&2; return 1; }
    docker exec -i "$cid" "$@"; return
  fi
  node=$(docker service ps "$svc" -f desired-state=running --format '{{.Node}}' | head -1)
  [[ -n "$node" ]] || { echo "✗ $svc 실행 중 아님" >&2; return 1; }
  cid=$(ssh "$node" "docker ps -qf label=com.docker.swarm.service.name=$svc | head -1")
  ssh "$node" "docker exec -i $cid $(printf '%q ' "$@")"   # 원격 셸이 다시 쪼개지 않게 인용
}
g() { cat "$V/$1"; }
# MongoDB: 표준 입력의 JS 를 mongodb-pr 안에서 root 로 실행 (root 비밀번호는 컨테이너의 secret 파일에서)
mjs() {
  { echo "db = new Mongo('mongodb://localhost:27017/?directConnection=true').getDB('admin');"
    echo "db.auth('root', require('fs').readFileSync('/run/secrets/mongo_root_password', 'utf8').trim());"
    cat; } | x mongodb-pr sh -c 'umask 077; cat > /tmp/.post-deploy.js'
  local rc=0
  x mongodb-pr mongosh --quiet --nodb --file /tmp/.post-deploy.js || rc=$?
  x mongodb-pr rm -f /tmp/.post-deploy.js
  return $rc
}
# MariaDB: root 로 접속 (비밀번호는 컨테이너 안에서 환경 변수로만 — ps 에 안 보인다)
mdb() { x mariadb-pr sh -c 'MYSQL_PWD=$(cat /run/secrets/mariadb_root_password) exec mariadb -uroot "$@"' mdb "$@"; }
# Elasticsearch: elastic 계정으로 curl (비밀번호는 컨테이너 안의 임시 netrc 파일로)
es() {
  x elasticsearch sh -c 'umask 077; f=$(mktemp)
    printf "machine localhost login elastic password %s\n" "$(cat /run/secrets/es_elastic_password)" > "$f"
    curl -fsS --netrc-file "$f" -H Content-Type:application/json "$@"; rc=$?; rm -f "$f"; exit $rc' es "$@"
}

echo "▶ 1. MongoDB rs0 초기화 · 계정"
mjs <<'JS'
try { rs.status(); print("rs0 이미 있음") } catch (e) {
  rs.initiate({_id: "rs0", members: [
    {_id: 0, host: "mongodb-pr:27017", priority: 2},
    {_id: 1, host: "mongo-se1:27017",  priority: 1},
    {_id: 2, host: "mongo-se2:27017",  priority: 1}]}); print("rs0 초기화") }
JS
sleep 20
mjs <<JS
const mk = (u, p, r) => db.getUser(u) ? print('= ' + u) : (db.createUser({user: u, pwd: p, roles: r}), print('+ ' + u));
mk('gamenuri_connect', '$(g mongo_connect_password)',  [{role: 'readWrite', db: 'gamenuri_raw'}]);
mk('monstache',        '$(g mongo_monstache_password)', [{role: 'read', db: 'gamenuri_raw'}, {role: 'read', db: 'local'},
                                                        {role: 'readWrite', db: 'monstache'}]);
mk('backup',           '$(g mongo_backup_password)',    [{role: 'backup', db: 'admin'}]);
mk('exporter',         '$(g mongo_exporter_password)',  [{role: 'clusterMonitor', db: 'admin'}, {role: 'read', db: 'local'}]);
JS
mjs < "$R/infra/mongodb/init-collections.js"     # 스크립트가 db.getSiblingDB("gamenuri_raw") 를 쓴다

echo "▶ 2. MariaDB 스키마 · 용도별 계정 (infra/mariadb/init.sql 의 '계획' 그대로)"
# 여러 번 실행해도 안전하게: 없는 테이블만 만들고(IF NOT EXISTS) 기본 데이터는 이미 있으면 건너뛴다(INSERT IGNORE)
sed -e 's/^CREATE TABLE /CREATE TABLE IF NOT EXISTS /' -e 's/^INSERT INTO /INSERT IGNORE INTO /' "$R/docs/contracts/erd.sql" \
  | mdb
echo "   = 테이블 $(mdb -Nse \
  "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='gamenuri'")개 (없는 것만 생성 · docs/contracts/erd.sql)"
mdb <<SQL
CREATE USER IF NOT EXISTS 'gamenuri_app'@'$DB_HOST_PATTERN'     IDENTIFIED BY '$(g mariadb_app_password)';
CREATE USER IF NOT EXISTS 'gamenuri_connect'@'$DB_HOST_PATTERN' IDENTIFIED BY '$(g mariadb_connect_password)';
CREATE USER IF NOT EXISTS 'backup'@'$DB_HOST_PATTERN'           IDENTIFIED BY '$(g mariadb_backup_password)';
CREATE USER IF NOT EXISTS 'es_reader'@'$DB_HOST_PATTERN'        IDENTIFIED BY '$(g mariadb_esreader_password)';
CREATE USER IF NOT EXISTS 'exporter'@'$DB_HOST_PATTERN'         IDENTIFIED BY '$(g mariadb_exporter_password)' WITH MAX_USER_CONNECTIONS 3;
GRANT SELECT, INSERT, UPDATE, DELETE ON gamenuri.* TO 'gamenuri_app'@'$DB_HOST_PATTERN';
GRANT SELECT, INSERT, UPDATE, DELETE ON gamenuri.* TO 'gamenuri_connect'@'$DB_HOST_PATTERN';
GRANT SELECT, SHOW VIEW, TRIGGER, LOCK TABLES, EVENT ON gamenuri.* TO 'backup'@'$DB_HOST_PATTERN';
GRANT SELECT (user_id, nickname, email) ON gamenuri.users TO 'es_reader'@'$DB_HOST_PATTERN';
GRANT PROCESS, REPLICATION CLIENT, SLAVE MONITOR, SELECT ON *.* TO 'exporter'@'$DB_HOST_PATTERN';  -- SLAVE MONITOR: 10.5.9+ 에서 SHOW SLAVE STATUS (복제 경보용)
SQL

echo "▶ 3. Elasticsearch (infra/elk/README.md 순서: 인덱스 → enrich 정책 → 파이프라인)"
printf '{"password":"%s"}' "$(g es_kibana_password)" \
  | es -XPOST localhost:9200/_security/user/kibana_system/_password -d @- >/dev/null
for f in games game_aliases reviews; do
  es -XPUT "localhost:9200/$f" -d @- < "$R/infra/monstache/${f//_/-}-index.json" >/dev/null 2>&1 || true
done
es -XPUT localhost:9200/users -d @- < "$R/infra/elk/users-index.json" >/dev/null 2>&1 || true
es -XPUT localhost:9200/_index_template/clickstream -d @- < "$R/infra/elk/clickstream-template.json" >/dev/null
# enrich 정책 (있으면 그대로) → 실행 → 그다음 파이프라인
es -XPUT localhost:9200/_enrich/policy/games-name \
  -d '{"match":{"indices":"games","match_field":"game_id","enrich_fields":["name","name_ko"]}}' >/dev/null 2>&1 || true
es -XPUT localhost:9200/_enrich/policy/users-name \
  -d '{"match":{"indices":"users","match_field":"user_id","enrich_fields":["display_name"]}}' >/dev/null 2>&1 || true
for p in games-name users-name; do
  es -XPOST "localhost:9200/_enrich/policy/$p/_execute?wait_for_completion=true" >/dev/null
done
es -XPUT localhost:9200/_ingest/pipeline/clickstream -d @- < "$R/infra/elk/clickstream-pipeline.json" >/dev/null
echo "   ✔ kibana_system · 인덱스 4 · 템플릿 · enrich 정책 2 · clickstream 파이프라인"

echo "▶ 4. Kafka 토픽 (infra/kafka/create-topics.sh 그대로 · kafka1 컨테이너 안에서)"
x kafka1 bash -c 'export PATH=$PATH:/opt/kafka/bin; bash -s' < "$R/infra/kafka/create-topics.sh"

echo "▶ 5. Connect 커넥터 등록 (connect-apply 1회 실행)"
if [[ "${COMPOSE:-0}" == 1 ]]; then
  ./targets/run-job.sh compose connect-apply
elif [[ "${TARGET_V2:-0}" == 1 ]]; then
  ./targets/run-job.sh swarm connect-apply
else
  docker service scale gamenuri_connect-apply=1 >/dev/null
  sleep 60; docker service logs --raw gamenuri_connect-apply | tail -30
  docker service scale gamenuri_connect-apply=0 >/dev/null
fi
echo "✔ 완료. 확인: docker stack services gamenuri / Grafana / Kibana"
