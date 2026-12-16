#!/usr/bin/env bash
# =====================================================================
#  수집기를 지금 바로 소량 실행 → raw.* → refiner → refined.* → Connect → MariaDB/MongoDB/ES → 화면
#    ./deploy/local/collect-now.sh                 게임 30개 · igdb itad-price steam(상세·동접·리뷰)
#    LIMIT=100 ./deploy/local/collect-now.sh       게임 100개
#    SOURCES="igdb itad-price" ./deploy/local/collect-now.sh
#  API 키가 가짜(local-dummy)면 그 수집기만 실패한다 → README '실제 키 넣기'
# =====================================================================
set -uo pipefail
LIMIT=${LIMIT:-30}
SOURCES=${SOURCES:-"igdb itad-price steam-details steam-players steam-reviews steam-review-summary"}
IMG=$(docker service inspect gamenuri_collector-igdb --format '{{.Spec.TaskTemplate.ContainerSpec.Image}}' | cut -d@ -f1)
ENVS=$(docker service inspect gamenuri_collector-igdb --format '{{range .Spec.TaskTemplate.ContainerSpec.Env}}--env {{.}} {{end}}')
SECRETS=""
for t in ITAD_KEY:itad_key TWITCH_CLIENT_SECRET:twitch_client_secret STEAM_KEY:steam_key \
         GEMINI_API_KEY:gemini_api_key ES_PASSWORD:es_elastic_password; do
  SECRETS+=" --secret source=${t#*:},target=${t%%:*}"
done

args() {
  case $1 in
    igdb)                 echo "--source igdb" ;;
    itad-price)           echo "--source itad --kind price" ;;
    itad-history)         echo "--source itad --kind price_history --since-days 14" ;;
    steam-details)        echo "--source steam --kind app_details" ;;
    steam-players)        echo "--source steam --kind player_count" ;;
    steam-reviews)        echo "--source steam --kind review" ;;
    steam-review-summary) echo "--source steam --kind review_summary" ;;
    danawa)               echo "--source danawa" ;;
  esac
}

for src in $SOURCES; do
  name="collect-now-$src"
  docker service rm "$name" >/dev/null 2>&1
  echo "▶ $src (게임 $LIMIT개)"
  # 스택 overlay 에 붙는 1회성 서비스 (docker run 은 swarm overlay 에 못 붙음)
  docker service create -d --name "$name" --restart-condition none \
    --network gamenuri_kafka-net --network gamenuri_db-net $SECRETS $ENVS \
    "$IMG" python -m collector.main $(args "$src") --limit "$LIMIT" >/dev/null
  for i in $(seq 360); do                       # 최대 30분
    st=$(docker service ps "$name" --format '{{.CurrentState}}' | head -1)
    [[ $st == Complete* || $st == Failed* || $st == Rejected* ]] && break
    sleep 5
  done
  docker service logs --raw "$name" 2>&1 | tail -4 | sed 's/^/   /'
  [[ $st == Complete* ]] && echo "   ✔ 완료" || echo "   ✗ $st"
  docker service rm "$name" >/dev/null
done

echo
echo "▶ 정제 · 적재 확인 (refiner · Connect 가 처리할 시간 30초)"; sleep 30
P=$(cat "$(dirname "$0")/../.secrets/mariadb_root_password")
C=$(docker ps -qf label=com.docker.swarm.service.name=gamenuri_mariadb-pr | head -1)
docker exec "$C" mariadb -uroot -p"$P" gamenuri -t -e "
  SELECT 'games' t, COUNT(*) n FROM games UNION ALL SELECT 'prices_current', COUNT(*) FROM prices_current
  UNION ALL SELECT 'price_history', COUNT(*) FROM price_history UNION ALL SELECT 'player_counts', COUNT(*) FROM player_counts" 2>&1
E=$(cat "$(dirname "$0")/../.secrets/es_elastic_password")
docker exec "$(docker ps -qf label=com.docker.swarm.service.name=gamenuri_elasticsearch | head -1)" \
  curl -fsS -u "elastic:$E" -XPOST "localhost:9200/_enrich/policy/games-name/_execute?wait_for_completion=true" >/dev/null 2>&1 \
  && echo "   ✔ ES enrich(games-name) 갱신 — 검색 로그에 새 게임 이름이 붙음"
echo "브라우저 새로고침: http://<VM IP>"
