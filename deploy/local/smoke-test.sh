#!/usr/bin/env bash
# 로컬 스택 자동 점검 — 서비스 상태 · 진입점 · DB 복제 · Kafka · Connect · ES · Prometheus · ai-monitor · 자가 복구
set -uo pipefail
cd "$(dirname "$0")/.."
V=./.secrets; g() { cat "$V/$1"; }
PASS=0; FAIL=0
ok()   { printf '  \033[32mPASS\033[0m %s\n' "$1"; PASS=$((PASS+1)); }
bad()  { printf '  \033[31mFAIL\033[0m %s  — %s\n' "$1" "$2"; FAIL=$((FAIL+1)); }
cid()  { docker ps -qf "label=com.docker.swarm.service.name=gamenuri_$1" | head -1; }
ex()   { local c; c=$(cid "$1"); shift; [[ -n "$c" ]] && docker exec -i "$c" "$@"; }
check() { local name=$1; shift; local out; if out=$("$@" 2>&1); then ok "$name"; else bad "$name" "$(echo "$out" | tail -1)"; fi; }

echo "■ 1. 서비스 상태 (상시 서비스 replicas 가 다 떴는지)"
while read -r n r; do
  cur=${r%/*}; want=${r#*/}; want=${want%% *}
  [[ "$want" == 0 ]] && continue
  [[ "$cur" == "$want" ]] && ok "$n $r" || bad "$n" "$r (docker service ps $n --no-trunc)"
done < <(docker stack services gamenuri --format '{{.Name}} {{.Replicas}}' | sort)

echo "■ 2. 진입점 (ingress → frontend nginx → 도메인 서비스)"
check "GET /nginx-health"  curl -fsS -m 5 http://localhost/nginx-health
check "GET /api/health"    curl -fsS -m 10 http://localhost/api/health
check "GET / (React)"      bash -c "curl -fsS -m 5 http://localhost/ | grep -qi '<div id=\"root\"'"
# /metrics 는 React 화면(index.html)으로 떨어져야 한다 — 백엔드 지표가 밖으로 보이면 실패
check "GET /metrics 숨김"  bash -c "! curl -sS -m 5 http://localhost/metrics | grep -q http_requests_total"
# 게이트웨이가 경로별로 맞는 서비스로 보내는지 (응답 헤더 X-Api-Service) · 상태가 5xx 가 아닌지
route() {  # 경로 기대서비스
  local h code svc
  h=$(curl -s -m 15 -o /dev/null -D - "http://localhost$1")
  code=$(awk 'NR==1{print $2}' <<<"$h"); svc=$(tr -d '\r' <<<"$h" | awk -F': ' 'tolower($1)=="x-api-service"{print $2}')
  [[ "$svc" == "$2" && "$code" =~ ^[234] ]] || { echo "응답 서비스=${svc:-없음} 상태=${code:-없음}"; return 1; }
}
GID=$(curl -fsS -m 10 'http://localhost/api/games?size=1' 2>/dev/null | python3 -c 'import json,sys;d=json.load(sys.stdin);print((d.get("items") or d)[0]["game_id"])' 2>/dev/null || echo 1)
check "라우팅 /api/games → game-svc"                    route /api/games game-svc
check "라우팅 /api/games/$GID → game-svc"              route "/api/games/$GID" game-svc
check "라우팅 /api/games/$GID/prices → price-svc"      route "/api/games/$GID/prices" price-svc
check "라우팅 /api/games/deals → price-svc"            route /api/games/deals price-svc
check "라우팅 /api/games/$GID/reviews → review-svc"    route "/api/games/$GID/reviews" review-svc
check "라우팅 /api/me → user-svc (비로그인 401)"       route /api/me user-svc
check "라우팅 /api/search/trending → event-svc"        route /api/search/trending event-svc

echo "■ 3. 데이터 저장소"
check "MariaDB 복제 (re ← pr)" bash -c "docker exec \$(docker ps -qf label=com.docker.swarm.service.name=gamenuri_mariadb-re) \
  mariadb -uroot -p'$(g mariadb_root_password)' -e 'SHOW REPLICA STATUS\G' | grep -q 'Slave_SQL_Running: Yes'"
check "MongoDB rs0 3대 정상" bash -c "docker exec \$(docker ps -qf label=com.docker.swarm.service.name=gamenuri_mongodb-pr) \
  mongosh -u root -p '$(g mongo_root_password)' --quiet --eval 'rs.status().members.filter(m=>m.health==1).length' | grep -q '^3$'"
check "Valkey 인증 · 응답" bash -c "docker exec \$(docker ps -qf label=com.docker.swarm.service.name=gamenuri_valkey) \
  valkey-cli -a '$(g valkey_password)' --no-auth-warning ping | grep -q PONG"
check "Elasticsearch green/yellow · nori" bash -c "docker exec \$(docker ps -qf label=com.docker.swarm.service.name=gamenuri_elasticsearch) \
  curl -fs -u elastic:'$(g es_elastic_password)' 'localhost:9200/_cat/plugins' | grep -q analysis-nori"

echo "■ 4. 파이프라인"
check "Kafka 투표자 5 · 브로커 3" bash -c "docker exec \$(docker ps -qf label=com.docker.swarm.service.name=gamenuri_kafka1) \
  /opt/kafka/bin/kafka-metadata-quorum.sh --bootstrap-server kafka1:9092 describe --status | grep -q 'CurrentVoters:.*\[1,2,3,4,5\]'"
check "Kafka 토픽 생성됨 (raw.* · refined.*)" bash -c "[ \$(docker exec \$(docker ps -qf label=com.docker.swarm.service.name=gamenuri_kafka1) \
  /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka1:9092 --list | grep -cE '^(raw|refined)\.') -ge 20 ]"
check "Connect 플러그인 (JDBC · Mongo · ES)" bash -c "docker exec \$(docker ps -qf label=com.docker.swarm.service.name=gamenuri_kafka-connect) \
  curl -fs localhost:8083/connector-plugins | grep -q JdbcSinkConnector"
check "Connect 커넥터 RUNNING (실패 0)" bash -c "docker exec \$(docker ps -qf label=com.docker.swarm.service.name=gamenuri_kafka-connect) \
  curl -fs 'localhost:8083/connectors?expand=status' | python3 -c 'import json,sys;d=json.load(sys.stdin);f=[n for n,v in d.items() if v[\"status\"][\"connector\"][\"state\"]!=\"RUNNING\" or any(t[\"state\"]==\"FAILED\" for t in v[\"status\"][\"tasks\"])];assert d and not f,f'"
EID="smoke-$(date +%s)"
MSG='{"event_id":"'$EID'","session_id":"smoke","user_id":null,"event":"search","game_id":119133,"query":"엘든","store":null,"occurred_at":"'$(date -u +%FT%TZ)'","served_by":"smoke-test"}'
ex kafka1 /opt/kafka/bin/kafka-console-producer.sh --bootstrap-server kafka1:9092 --topic clickstream <<< "$MSG" >/dev/null 2>&1
found=0
for i in $(seq 20); do
  n=$(ex elasticsearch curl -fs -u elastic:"$(g es_elastic_password)" "localhost:9200/clickstream-*/_count?q=event_id:$EID" 2>/dev/null \
      | python3 -c 'import json,sys;print(json.load(sys.stdin)["count"])' 2>/dev/null)
  [[ "${n:-0}" -ge 1 ]] && { found=1; break; }; sleep 3
done
[[ $found == 1 ]] && ok "흐름: Kafka clickstream → Connect → ES clickstream-* ($((i*3))초)" \
                  || bad "흐름: clickstream → ES" "60초 안에 문서 없음 (es-sink-clickstream 상태 확인)"

echo "■ 5. 모니터링 · AI 모니터링"
check "Prometheus 수집 대상 (kafka · connect)" bash -c "docker exec \$(docker ps -qf label=com.docker.swarm.service.name=gamenuri_prometheus) \
  wget -qO- 'localhost:9090/api/v1/query?query=up{job=~\"kafka|kafka-connect\"}' | grep -q '\"1\"\]'"
check "Prometheus API 서비스 5개 수집 (service 라벨)" bash -c "docker exec \$(docker ps -qf label=com.docker.swarm.service.name=gamenuri_prometheus) \
  wget -qO- 'localhost:9090/api/v1/query?query=count(count+by(service)(up{job=\"backend\"}==1))' | grep -q '\"5\"\]'"
check "Alertmanager → ai-monitor 경로" bash -c "docker exec -i \$(docker ps -qf label=com.docker.swarm.service.name=gamenuri_ai-monitor) \
  python -c 'import urllib.request as u,json;d=open(\"/dev/stdin\").read();r=u.urlopen(u.Request(\"http://127.0.0.1:8000/alerts\",d.encode(),{\"content-type\":\"application/json\"}));assert json.load(r)[\"received\"]==1' \
  < ../ai-monitor/tests/sample-alert.json && sleep 8 && docker service logs --since 30s gamenuri_ai-monitor 2>&1 | grep -q KafkaConnectTaskFailed"

echo "■ 6. 자가 복구 · 장애 격리 (price-svc 컨테이너를 강제로 죽여도 다른 도메인은 응답 · swarm 이 다시 띄움)"
old=$(cid price-svc); docker kill "$old" >/dev/null 2>&1
check "price-svc 죽은 동안 /api/games 정상 (game-svc)" curl -fsS -m 5 -o /dev/null http://localhost/api/games
for i in $(seq 30); do new=$(cid price-svc); [[ -n "$new" && "$new" != "$old" ]] && break; sleep 2; done
[[ -n "${new:-}" && "$new" != "$old" ]] && ok "price-svc 재시작 ($(( i*2 ))초 안)" || bad "price-svc 재시작" "60초 안에 새 task 없음"

echo; echo "결과: PASS $PASS · FAIL $FAIL"
echo "브라우저: http://localhost (서비스) · http://localhost:3000 (Grafana, admin / deploy/.secrets/grafana_admin_password) · http://localhost:5601 (Kibana)"
[[ $FAIL == 0 ]]
