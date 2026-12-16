#!/usr/bin/env bash
# =====================================================================
#  처음 1번 — 노드 라벨 · docker secret · .env 준비          (manager app1 에서)
#  전제: deploy/network/swarm-bootstrap.sh 로 swarm 구성 완료
# =====================================================================
set -euo pipefail
umask 077
cd "$(dirname "$0")"
REGISTRY="${REGISTRY:-harbor.gamenuri.internal:8443}"
VAULT=./.secrets                       # 생성한 비밀번호 사본 (post-deploy.sh 가 계정 만들 때 씀) — 커밋 금지
mkdir -p "$VAULT" && chmod 700 "$VAULT"

echo "▶ 1. 노드 라벨 (배치 원칙: README 3장)"
label() { local n=$1; shift; docker node update $(printf -- '--label-add %s ' "$@") "$n" >/dev/null; echo "   $n  $*"; }
if [[ "${TARGET_V2:-0}" == 1 ]]; then
  # mgr1 만 Active — 멈춤 감지용 socket-proxy(node.role == manager)가 갈 곳이 있어야 한다. render.py 를 mgr1 에서
  # 돌려 docker.sock 그룹 번호를 읽으므로 mgr1 이어야 한다. 다른 서비스는 배치 조건이 있어 오지 않는다(alloy · portainer-agent 만)
  docker node update --availability active mgr1 >/dev/null
  for node in mgr2 mgr3; do docker node update --availability drain "$node" >/dev/null; done
  label app1 zone=b role=app
  label app2 zone=a role=app
else
label app1  zone=a stateless=true                 kafka=4
label app2  zone=a stateless=true                 kafka=3 mongo=se2 collector=true
label data1 zone=b             tier=data          kafka=1 mariadb=pr mongo=pr valkey=true
label data2 zone=b stateless=true tier=data       kafka=2 mariadb=re mongo=se1
label ops   zone=b stateless=true tier=ops        kafka=5 es=true
fi

echo "▶ 2. docker secret"
rand() { openssl rand -hex 16; }
put() {                                # put <이름> <값>  (있으면 건너뜀)
  if docker secret inspect "$1" >/dev/null 2>&1; then echo "   = $1"; return; fi
  printf '%s' "$2" > "$VAULT/$1"; chmod 600 "$VAULT/$1"
  docker secret create "$1" "$VAULT/$1" >/dev/null && echo "   + $1"
}
ask() {                                # 사람이 넣어야 하는 외부 키
  docker secret inspect "$1" >/dev/null 2>&1 && { echo "   = $1"; return; }
  read -rsp "   $2: " v; echo; put "$1" "$v"
}
ask_opt() {                            # 없어도 되는 키: Enter 만 누르면 'unset' (빈 secret 은 만들 수 없다)
  docker secret inspect "$1" >/dev/null 2>&1 && { echo "   = $1"; return; }
  read -rsp "   $2 (없으면 Enter): " v; echo; put "$1" "${v:-unset}"
}
get() { cat "$VAULT/$1"; }

for s in mariadb_root_password mariadb_repl_password mariadb_app_password mariadb_connect_password \
         mariadb_backup_password mariadb_esreader_password mariadb_exporter_password mariadb_aimonitor_password \
         mongo_root_password mongo_connect_password mongo_monstache_password mongo_backup_password mongo_exporter_password \
         valkey_password es_elastic_password es_kibana_password session_secret jwt_secret grafana_admin_password; do
  [[ -f "$VAULT/$s" ]] || { printf '%s' "$(rand)" > "$VAULT/$s"; chmod 600 "$VAULT/$s"; }
done
# 그대로 secret 이 되는 것
for s in mariadb_root_password mariadb_repl_password mariadb_app_password mariadb_connect_password \
         mariadb_backup_password mariadb_esreader_password mariadb_aimonitor_password mongo_root_password valkey_password \
         es_elastic_password es_kibana_password session_secret jwt_secret grafana_admin_password; do
  put "$s" "$(get $s)"
done
# 조합해서 만드는 것
put mongo_keyfile "$(openssl rand -base64 756)"
M="mongodb-pr:27017,mongo-se1:27017,mongo-se2:27017"
put mongo_uri_connect   "mongodb://gamenuri_connect:$(get mongo_connect_password)@$M/?replicaSet=rs0&authSource=admin"
put mongo_uri_monstache "mongodb://monstache:$(get mongo_monstache_password)@$M/?replicaSet=rs0&authSource=admin"
put mongo_uri_backup    "mongodb://backup:$(get mongo_backup_password)@$M/?replicaSet=rs0&authSource=admin"
put valkey_url          "redis://:$(get valkey_password)@valkey:6379/0"
put mariadb_exporter_cnf "$(printf '[client]\nuser=exporter\npassword=%s\n' "$(get mariadb_exporter_password)")"
# 외부에서 받은 키
ask google_client_secret "구글 OAuth client secret"
ask gemini_api_key       "Gemini API 키"
ask smtp_password        "Gmail 앱 비밀번호 (공백 없이)"
ask itad_key             "ITAD 키"
ask twitch_client_secret "Twitch(IGDB) client secret"
ask steam_key            "Steam Web API 키"
ask slack_webhook        "Slack 웹훅 URL"
# ai-monitor Slack Socket Mode (경보 체크박스 조치 · @질문). 없으면 웹훅으로만 알림 (ai-monitor/README.md)
ask_opt slack_bot_token  "Slack Bot Token xoxb-"
ask_opt slack_app_token  "Slack App-Level Token xapp-"

echo "▶ 3. deploy/.env"
if [[ ! -f .env ]]; then
  cp .env.example .env && chmod 600 .env
  CID=$(docker run --rm "${HUB:-$REGISTRY/dockerhub}/apache/kafka:4.4.0" /opt/kafka/bin/kafka-storage.sh random-uuid)
  sed -i "s|^KAFKA_CLUSTER_ID=.*|KAFKA_CLUSTER_ID=$CID|" .env
  sed -i "s|^MONGO_EXPORTER_URI=.*|MONGO_EXPORTER_URI=mongodb://exporter:$(get mongo_exporter_password)@$M/admin?replicaSet=rs0|" .env
  echo "   .env 생성 (KAFKA_CLUSTER_ID=$CID) — GOOGLE_CLIENT_ID · AI_MODEL 등 빈 값을 채울 것"
fi

echo "▶ 4. Harbor 로그인 (robot\$gamenuri+deploy · 노드가 이미지를 받을 때 --with-registry-auth 로 전달)"
docker login "$REGISTRY"
echo "✔ 다음: ./deploy.sh <sha-7자>  →  ./post-deploy.sh"
