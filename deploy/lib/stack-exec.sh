# deploy/ 스크립트 공통 — 스택 컨테이너 안에서 명령 실행 (post-deploy.sh · restore.sh 가 source 한다)
#   부르는 쪽이 정할 것: 현재 폴더 = deploy/, V(비밀 파일 폴더), 환경 COMPOSE=1 · LOCAL=1 · (없으면 Swarm)
#   비밀번호는 명령줄 인자로 넘기지 않는다 (ps 에 보인다). DB 관리자 비밀번호는 컨테이너 안 /run/secrets 에서 읽는다.
# shellcheck shell=bash

x() {                  # x <서비스> <명령...>  : 그 서비스 task 가 있는 노드에서 docker exec (표준 입력은 그대로 넘긴다)
  local svc="gamenuri_$1"; shift
  local node cid
  if [[ "${COMPOSE:-0}" == 1 ]]; then
    cid=$(docker compose -p gamenuri-compose --env-file .env.compose -f targets/compose.generated.yml ps -q "${svc#gamenuri_}" 2>/dev/null | head -1)
    [[ -n "$cid" ]] || { echo "✗ ${svc#gamenuri_} 실행 중 아님" >&2; return 1; }
    docker exec -i "$cid" "$@"; return
  fi
  if [[ "${LOCAL:-0}" == 1 ]]; then      # 로컬 테스트(노드 1대): ssh 없이 바로
    cid=$(docker ps -qf "label=com.docker.swarm.service.name=$svc" | head -1)
    [[ -n "$cid" ]] || { echo "✗ $svc 실행 중 아님" >&2; return 1; }
    docker exec -i "$cid" "$@"; return
  fi
  node=$(docker service ps "$svc" -f desired-state=running --format '{{.Node}}' | head -1)
  [[ -n "$node" ]] || { echo "✗ $svc 실행 중 아님" >&2; return 1; }
  # -n: 없으면 이 ssh 가 표준 입력(SQL · JS · JSON 본문)을 먼저 읽어 아래 명령이 빈 입력을 받는다
  cid=$(ssh -n "$node" "docker ps -qf label=com.docker.swarm.service.name=$svc | head -1")
  [[ -n "$cid" ]] || { echo "✗ $svc 컨테이너가 $node 에 없다" >&2; return 1; }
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
# 서비스 다시 시작 (Compose: restart · Swarm: 새 task 로 교체)
restart_svc() {
  if [[ "${COMPOSE:-0}" == 1 ]]; then
    docker compose -p gamenuri-compose --env-file .env.compose -f targets/compose.generated.yml restart "$1" 2>/dev/null
  else
    docker service update --force --detach=true "gamenuri_$1" >/dev/null
  fi
}
# Monstache 끄기 · 켜기. 인덱스를 만들거나 Mongo 를 갈아엎는 동안 켜 두면 ES 인덱스가 기본 매핑으로 자동 생성될 수 있다
# (12/16 games: korean 분석기 없음 · 복제본 1 → yellow)
monstache() {          # monstache off|on
  if [[ "${COMPOSE:-0}" == 1 ]]; then
    local cmd=stop; [[ $1 == on ]] && cmd=start
    docker compose -p gamenuri-compose --env-file .env.compose -f targets/compose.generated.yml "$cmd" monstache
  else
    docker service inspect gamenuri_monstache >/dev/null 2>&1 || return 0
    local n=0; [[ $1 == on ]] && n=1
    docker service scale --detach=false "gamenuri_monstache=$n" >/dev/null
  fi
}
# Monstache 가 채우는 인덱스 3개: 없으면 infra/monstache 의 정의로 만들고, 있으면 정의대로인지 본다.
# 다르면 경고만 한다 (지우고 다시 만드는 것은 사람이 정한다). 만들기에 실패하면 1.
ensure_es_indices() {
  local i json now
  for i in games game_aliases reviews; do
    json="../infra/monstache/${i//_/-}-index.json"
    if ! es "localhost:9200/$i/_settings" </dev/null >/dev/null 2>&1; then
      es -XPUT "localhost:9200/$i" -d @- < "$json" >/dev/null || { echo "✗ ES 인덱스 $i 생성 실패" >&2; return 1; }
      echo "   + 인덱스 $i"; continue
    fi
    now=$(es "localhost:9200/$i/_settings?flat_settings=true" </dev/null)
    if [[ $now != *'"index.number_of_replicas":"0"'* ]] ||
       { grep -q '"korean"' "$json" && [[ $now != *'index.analysis.analyzer.korean.'* ]]; }; then
      echo "⚠ ES 인덱스 $i 가 infra/monstache 정의와 다르다 (자동 생성된 것으로 보임 → 한글 검색 · yellow)." >&2
      echo "  고치기: monstache 를 끄고 → 인덱스 삭제 → 이 스크립트의 정의로 다시 생성 → monstache 켜기 (MongoDB 에서 다시 채워진다)" >&2
    else
      echo "   = 인덱스 $i"
    fi
  done
}
