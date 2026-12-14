#!/usr/bin/env bash
# 사용: ./deploy.sh <sha-7자>      (manager 에서 · CI 의 deploy 단계도 이 스크립트를 호출)
#   - config 파일 내용 해시로 이름을 붙인다 → 파일이 바뀐 config 만 새로 만들어 교체 (Swarm config 는 수정 불가)
#   - 실패한 서비스는 update_config.failure_action=rollback 으로 자동 되돌림
set -euo pipefail
cd "$(dirname "$0")"
set -a; source .env; set +a
# 인자 TAG 가 .env 의 TAG 보다 우선 — .env 를 읽은 뒤에 정한다 (전에는 .env 가 인자를 덮어썼다)
TAG="${1:?usage: $0 <sha-7자>   예) ./deploy.sh sha-1a2b3c4}"
export TAG
h() { sha256sum "$1" | cut -c1-10; }
export CFG_NGINX=$(h config/nginx/default.conf) CFG_PROM=$(h config/prometheus/prometheus.yml) \
       CFG_RKAFKA=$(h config/prometheus/rules/kafka.rules.yml) CFG_RPLAT=$(h config/prometheus/rules/platform.rules.yml) \
       CFG_AM=$(h config/alertmanager/alertmanager.yml) CFG_GDS=$(h config/grafana/datasource.yml) \
       CFG_MONSTACHE=$(h config/monstache/monstache.toml)
# 모니터링 · 로그 설정 전체를 한 해시로 (Grafana 대시보드 · Loki · 로그 경보 · Alloy)
export CFG_MON=$(cat config/grafana/dashboards.yml config/grafana/dashboards/*.json config/loki/*.yml \
                    config/alloy/config.alloy config/prometheus/rules/replicas.rules.yml \
                    config/blackbox/blackbox.yml | sha256sum | cut -c1-10)

STACK=docker-stack.yml
if [[ "${TARGET_V2:-0}" == 1 ]]; then
  python3 targets/render.py swarm
  STACK=targets/swarm.generated.yml
  export CFG_PROM=$(h targets/prometheus-swarm.generated.yml)
fi
docker stack deploy -c "$STACK" --with-registry-auth --prune --resolve-image always gamenuri
sleep 5
docker stack services gamenuri --format 'table {{.Name}}\t{{.Mode}}\t{{.Replicas}}\t{{.Image}}'
# 쓰지 않게 된 옛 config 정리 (사용 중인 것은 docker 가 지우지 않는다)
docker config ls -q --filter label=com.docker.stack.namespace=gamenuri | xargs -r docker config rm >/dev/null 2>&1 || true
