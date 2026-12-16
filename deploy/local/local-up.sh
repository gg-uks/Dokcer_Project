#!/usr/bin/env bash
# =====================================================================
#  내 PC 에서 겜누리 스택 전체를 띄운다 (Docker Desktop · 단일 노드 swarm)
#    ./deploy/local/local-up.sh            전체 (41개 서비스 · Docker Desktop 메모리 10GB 이상)
#    LITE=1 ./deploy/local/local-up.sh     가볍게 (Kibana · Grafana · exporter · cAdvisor 제외 · 8GB)
#  레포 루트 어디서 실행해도 된다. 외부 API 키는 환경 변수로 넘기면 쓰고, 없으면 가짜 값(수집기·AI 는 실패 처리)
#    GEMINI_API_KEY=... AI_MODEL=gemini-... SLACK_WEBHOOK=https://hooks.slack.com/... ./deploy/local/local-up.sh
# =====================================================================
set -euo pipefail
cd "$(dirname "$0")/.."                       # deploy/
ROOT=$(cd .. && pwd)
STACK=local/docker-stack.local.yml; [[ "${LITE:-0}" == 1 ]] && STACK=local/docker-stack.local-lite.yml
TAG=dev; REG=local
# 배포 파일은 이미지마다 <이미지>_TAG 를 받는다 (deploy.sh 와 같이 비어 있으면 TAG). 로컬은 모두 dev
for v in BACKEND COLLECTOR REFINER AI_MONITOR FRONTEND KAFKA_CONNECT OPS_TOOLS CADVISOR MONSTACHE; do export "${v}_TAG=${TAG}"; done
step() { printf '\n\033[1;34m▶ %s\033[0m\n' "$*"; }

step "0. 사전 확인"
docker info >/dev/null || { echo "Docker 가 안 떠 있음 (Docker Desktop 실행)"; exit 1; }
MEM=$(docker info --format '{{.MemTotal}}'); echo "   Docker 메모리 $((MEM/1024/1024/1024))GB (권장: 전체 10GB · LITE 8GB)"
# Elasticsearch 요구사항 (Docker Desktop 리눅스 VM 안의 값)
docker run --rm --privileged --pid=host alpine:3.20 nsenter -t 1 -m -u -n -i sysctl -w vm.max_map_count=262144 >/dev/null 2>&1 \
  && echo "   vm.max_map_count=262144" || echo "   ⚠ vm.max_map_count 설정 실패 → README 문제 해결 참고"

step "1. 단일 노드 swarm"
if [[ $(docker info --format '{{.Swarm.LocalNodeState}}') != active ]]; then
  docker swarm init --advertise-addr 127.0.0.1 --default-addr-pool 10.20.0.0/16 --default-addr-pool-mask-length 24 >/dev/null
  echo "   swarm 생성 (overlay 풀 10.20.0.0/16 — 운영과 같음)"
else echo "   이미 swarm 모드"; fi

step "2. 이미지 빌드 (운영 CI 와 같은 Dockerfile)"
b() { echo "   - $1"; docker build -q -f "docker/$2" ${3:+--build-arg $3} -t "$REG/gamenuri/$1:$TAG" "$ROOT" >/dev/null; }
b backend       python-service.Dockerfile SERVICE=backend
b collector     python-service.Dockerfile SERVICE=collector
b refiner       python-service.Dockerfile SERVICE=pipeline
b ai-monitor    python-service.Dockerfile SERVICE=ai-monitor
b frontend      frontend.Dockerfile
b kafka-connect kafka-connect.Dockerfile
b ops-tools     ops-tools.Dockerfile
ES_VERSION=8.19.26
echo "   - elasticsearch (nori)"; docker build -q -f docker/elasticsearch.Dockerfile --build-arg ES_IMAGE=elasticsearch:$ES_VERSION \
  -t "$REG/gamenuri/elasticsearch:$ES_VERSION" "$ROOT" >/dev/null

step "3. secret (운영 setup-swarm.sh 와 같은 이름 · 값은 무작위)"
V=./.secrets; mkdir -p $V; chmod 700 $V
rand() { openssl rand -hex 16; }
for s in mariadb_root_password mariadb_repl_password mariadb_app_password mariadb_connect_password \
         mariadb_backup_password mariadb_esreader_password mariadb_exporter_password mariadb_aimonitor_password \
         mongo_root_password mongo_connect_password mongo_monstache_password mongo_backup_password mongo_exporter_password \
         valkey_password es_elastic_password es_kibana_password session_secret jwt_secret grafana_admin_password; do
  [[ -s $V/$s ]] || rand > $V/$s
done
put() { docker secret inspect "$1" >/dev/null 2>&1 || { printf '%s' "$2" | docker secret create "$1" - >/dev/null; echo "   + $1"; }; }
g() { cat "$V/$1"; }
for s in mariadb_root_password mariadb_repl_password mariadb_app_password mariadb_connect_password mariadb_backup_password \
         mariadb_esreader_password mariadb_aimonitor_password mongo_root_password valkey_password es_elastic_password es_kibana_password \
         session_secret jwt_secret grafana_admin_password; do put $s "$(g $s)"; done
[[ -s $V/mongo_keyfile ]] || openssl rand -base64 756 > $V/mongo_keyfile
put mongo_keyfile "$(g mongo_keyfile)"
M="mongodb-pr:27017,mongo-se1:27017,mongo-se2:27017"
put mongo_uri_connect   "mongodb://gamenuri_connect:$(g mongo_connect_password)@$M/?replicaSet=rs0&authSource=admin"
put mongo_uri_monstache "mongodb://monstache:$(g mongo_monstache_password)@$M/?replicaSet=rs0&authSource=admin"
put mongo_uri_backup    "mongodb://backup:$(g mongo_backup_password)@$M/?replicaSet=rs0&authSource=admin"
put valkey_url          "redis://:$(g valkey_password)@valkey:6379/0"
put mariadb_exporter_cnf "$(printf '[client]\nuser=exporter\npassword=%s\n' "$(g mariadb_exporter_password)")"
put google_client_secret "${GOOGLE_CLIENT_SECRET:-local-dummy}"
put gemini_api_key       "${GEMINI_API_KEY:-local-dummy}"
put smtp_password        "${SMTP_PASSWORD:-local-dummy}"
put itad_key             "${ITAD_KEY:-local-dummy}"
put twitch_client_secret "${TWITCH_CLIENT_SECRET:-local-dummy}"
put steam_key            "${STEAM_KEY:-local-dummy}"
put slack_webhook        "${SLACK_WEBHOOK:-http://127.0.0.1:9/slack-disabled}"   # 없으면 ai-monitor 는 로그로만 출력
put slack_bot_token      "${SLACK_BOT_TOKEN:-unset}"    # Socket Mode (체크박스 · @질문). 없으면 웹훅만
put slack_app_token      "${SLACK_APP_TOKEN:-unset}"

step "4. 배포"
# 비밀이 아닌 키 설정(TWITCH_CLIENT_ID · AI_MODEL)은 .secrets/ 에 기억해 둔다
# → 변수를 안 넘기고 다시 올려도(local-down 뒤 포함) use-keys.sh 로 넣은 값이 유지된다
cur_env() { docker service inspect "gamenuri_$1" --format '{{range .Spec.TaskTemplate.ContainerSpec.Env}}{{println .}}{{end}}' 2>/dev/null \
            | sed -n "s/^$2=//p" | head -1 || true; }
[[ -n "${TWITCH_CLIENT_ID:-}" || -s $V/twitch_client_id ]] || TWITCH_CLIENT_ID=$(cur_env collector-igdb TWITCH_CLIENT_ID)   # 이 기능 이전에 넣은 값
[[ -n "${AI_MODEL:-}" || -s $V/ai_model ]] || AI_MODEL=$(cur_env game-svc AI_MODEL)
[[ "${TWITCH_CLIENT_ID:-}" == local ]] && TWITCH_CLIENT_ID=
for k in TWITCH_CLIENT_ID AI_MODEL; do
  f=$V/$(echo "$k" | tr 'A-Z' 'a-z')
  if [[ -n "${!k:-}" ]]; then printf '%s' "${!k}" > "$f"; elif [[ -s "$f" ]]; then export "$k=$(cat "$f")"; fi
done
[[ -s $V/kafka_cluster_id ]] || docker run --rm apache/kafka:4.4.0 /opt/kafka/bin/kafka-storage.sh random-uuid > $V/kafka_cluster_id
h() { sha256sum "$1" | cut -c1-10; }
export REGISTRY=$REG HUB=docker.io TAG ES_VERSION KAFKA_CLUSTER_ID=$(g kafka_cluster_id) \
       CADVISOR_IMAGE=gcr.io/cadvisor/cadvisor:v0.55.1 SWARM_CRONJOB_VERSION=1.16.1 \
       PUBLIC_BASE_URL=http://localhost GRAFANA_PUBLIC_URL=http://localhost:3000 KIBANA_PUBLIC_URL=http://localhost:5601 \
       GOOGLE_CLIENT_ID=local TWITCH_CLIENT_ID=${TWITCH_CLIENT_ID:-local} AI_MODEL=${AI_MODEL:-} SMTP_USER=local SEARCH_BACKEND=es \
       COOKIE_SECURE=false \
       BACKUP_NFS_ADDR=unused BACKUP_NFS_PATH=unused \
       MONGO_EXPORTER_URI="mongodb://exporter:$(g mongo_exporter_password)@$M/admin?replicaSet=rs0" \
       CFG_NGINX=$(h config/nginx/default.conf) CFG_PROM=$(h config/prometheus/prometheus.yml) \
       CFG_RKAFKA=$(h config/prometheus/rules/kafka.rules.yml) CFG_RPLAT=$(h config/prometheus/rules/platform.rules.yml) \
       CFG_AM=$(h config/alertmanager/alertmanager.yml) CFG_GDS=$(h config/grafana/datasource.yml) \
       CFG_MONSTACHE=$(h config/monstache/monstache.toml)
# 모니터링 · 로그 설정 전체를 한 해시로 (Grafana 대시보드 · Loki · 로그 경보 · Alloy)
export CFG_MON=$(cat config/grafana/dashboards.yml config/grafana/dashboards/*.json config/loki/*.yml \
                    config/alloy/config.alloy config/prometheus/rules/replicas.rules.yml \
                    config/blackbox/blackbox.yml | sha256sum | cut -c1-10)
# 직전에 스택을 내렸다면 네트워크가 다 지워질 때까지 기다린다 (지워지는 중인 네트워크로 배포하면 실패)
for i in $(seq 60); do
  docker stack ps gamenuri >/dev/null 2>&1 && break                      # 스택이 떠 있으면 그대로 갱신
  docker network ls -q --filter label=com.docker.stack.namespace=gamenuri | grep -q . || break
  sleep 2
done
# --prune: 스택에서 빠진 서비스(예: MSA 이전의 backend)를 지운다
docker stack deploy -c "$STACK" --resolve-image never --prune gamenuri >/dev/null
echo "   배포 요청 완료 ($STACK)"
docker run --rm -v gamenuri_backup-store:/b "$REG/gamenuri/ops-tools:$TAG" touch /b/.backup-store 2>/dev/null || true

step "5. 핵심 서비스가 뜰 때까지 대기 (최대 6분)"
for i in $(seq 72); do
  ok=1
  for s in mariadb-pr mongodb-pr mongo-se1 mongo-se2 kafka1 kafka2 kafka3 elasticsearch kafka-connect; do
    st=$(docker ps --filter "label=com.docker.swarm.service.name=gamenuri_$s" --format '{{.Status}}' | head -1)
    [[ "$st" == Up* && "$st" != *starting* ]] || ok=0
  done
  [[ $ok == 1 ]] && break; printf '.'; sleep 5
done; echo

step "6. 초기화 (운영 post-deploy.sh 그대로 · LOCAL=1)"
LOCAL=1 ./post-deploy.sh

step "7. 자동 점검"
./local/smoke-test.sh
