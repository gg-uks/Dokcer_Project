#!/usr/bin/env bash
# 겜누리 자동 배포 — 이미지 하나를 새 버전으로 바꾸고, 확인에 실패하면 이전 버전으로 되돌린다.
#   사용: gamenuri-auto-deploy <이미지> <X.Y.Z>        예) gamenuri-auto-deploy backend 1.0.1
#   - CI(release.yml 의 deploy job)가 SSH 로 부른다. 사람이 서버에서 직접 불러도 된다 (손 배포 · 되돌리기).
#   - 서버에는 root 소유 사본으로 설치한다: /usr/local/sbin/gamenuri-auto-deploy (레포 파일을 직접 sudo 로 돌리지 않는다)
#   - 설치 · SSH 강제 명령 · sudo 규칙: docs/runbooks/auto-deploy.md
#
# 호스트 설정 /etc/game-nuri/auto-deploy.env (root 600) — 이 파일이 compose(node0)인지 swarm(mgr1)인지 정한다
#   MODE=compose                         # compose | swarm
#   REPO=/home/kevin/game-nuri           # 레포 위치 (compose: deploy/.env.compose · swarm: deploy/.env 를 고친다)
#   HEALTH_URL=http://<입구>/api/health  # 배포 뒤 200 이어야 성공
#
# 하는 일 (compose · swarm 공통)
#   1. 인자 검사 (이미지 이름 9개 중 하나, 버전 X.Y.Z) → 이미 그 버전이면 아무것도 안 함
#   2. Harbor 에서 이미지 pull (없으면 여기서 실패, 아무것도 안 바꿈)
#   3. env 파일에 <이미지>_TAG=<버전> 기록 → 그 이미지를 쓰는 서비스만 교체
#      (다음 손 배포 deploy.sh · up -d 도 이 값을 그대로 쓴다. 수집기 · 백업 같은 job 은 다음 실행부터 새 버전)
#   4. 확인: 교체한 컨테이너가 running(헬스체크가 있으면 healthy) + HEALTH_URL 200
#   5. 실패하면 env 파일과 서비스를 이전 값으로 되돌리고 종료 코드 1 (CI 가 빨간색)
set -euo pipefail
CONF=${AUTO_DEPLOY_CONF:-/etc/game-nuri/auto-deploy.env}
IMAGES="backend collector refiner ai-monitor frontend kafka-connect ops-tools cadvisor monstache"
WAIT=${WAIT:-300}          # 서비스가 뜨기를 기다리는 최대 초
LOCK_DIR=${LOCK_DIR:-/run/lock/gamenuri}

log() { printf '%s %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
die() { log "실패: $*"; exit 1; }

[[ $# -eq 2 ]] || die "사용: $0 <이미지> <X.Y.Z>   (이미지: $IMAGES)"
img=$1 ver=$2
[[ " $IMAGES " == *" $img "* ]] || die "모르는 이미지: $img"
[[ "$ver" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "버전 모양이 X.Y.Z 가 아니다: $ver"

# shellcheck source=/dev/null
source "$CONF"
: "${MODE:?MODE 가 없다 ($CONF)}" "${REPO:?REPO 가 없다 ($CONF)}" "${HEALTH_URL:?HEALTH_URL 이 없다 ($CONF)}"
case "$MODE" in
  compose) ENVF=$REPO/deploy/.env.compose ;;
  swarm) ENVF=$REPO/deploy/.env ;;
  *) die "MODE 는 compose 또는 swarm: $MODE" ;;
esac
[[ -f "$ENVF" ]] || die "env 파일이 없다: $ENVF"

install -d -m 0700 "$LOCK_DIR"
exec 9>"$LOCK_DIR/auto-deploy.lock"
flock -w 600 9 || die "다른 배포가 10분 넘게 끝나지 않는다"

VAR=$(echo "$img" | tr 'a-z-' 'A-Z_')_TAG
get_env() { grep -E "^$1=" "$ENVF" | tail -1 | cut -d= -f2- | sed 's/[[:space:]]\+#.*$//; s/[[:space:]]*$//' || true; }   # 줄 뒤 주석은 뺀다
# 값이 비면 그 줄을 지운다. cat > 로 덮어써서 파일 소유자 · 권한(600)을 그대로 둔다
set_env() {
  local tmp; tmp=$(mktemp)
  grep -vE "^$1=" "$ENVF" > "$tmp" || true
  if [[ -n "$2" ]]; then echo "$1=$2" >> "$tmp"; fi
  cat "$tmp" > "$ENVF"; rm -f "$tmp"
}

REGISTRY=$(get_env REGISTRY); [[ -n "$REGISTRY" ]] || die "$ENVF 에 REGISTRY 가 없다"
prev_var=$(get_env "$VAR")                  # 이미지별 값 (없을 수 있음 → 되돌릴 때 줄을 지운다)
prev=${prev_var:-$(get_env TAG)}            # 지금 실제로 쓰는 태그
[[ -n "$prev" ]] || die "$ENVF 에 TAG 가 없다"
ref=$REGISTRY/gamenuri/$img:$ver
start=$(date +%s)
log "$MODE: $img $prev → $ver"
if [[ "$prev" == "$ver" ]]; then log "이미 $ver — 할 일 없음"; exit 0; fi

log "pull $ref"
docker pull -q "$ref" >/dev/null || die "Harbor 에서 받지 못했다: $ref (릴리스가 끝났는지 · 로그인했는지)"

health() {
  local i
  for i in $(seq 12); do
    if curl -fsS -m 5 -o /dev/null "$HEALTH_URL"; then return 0; fi
    sleep 5
  done
  log "HEALTH_URL 이 200 이 아니다: $HEALTH_URL"; return 1
}

# ---------------------------------------------------------------- compose (node0)
C=(docker compose -p gamenuri-compose --env-file "$ENVF" -f "$REPO/deploy/targets/compose.generated.yml")

compose_services() {   # 이 이미지를 쓰는 상시 서비스 (profiles 가 있는 job 은 빼고)
  "${C[@]}" config --format json 2>/dev/null | python3 -c '
import json, sys
img = sys.argv[1]
for name, svc in json.load(sys.stdin)["services"].items():
    if "/gamenuri/" + img + ":" in svc.get("image", "") and not svc.get("profiles"):
        print(name)' "$img"
}

compose_ready() {      # 교체한 서비스가 모두 running (+ healthy) 이 될 때까지
  local end=$(( $(date +%s) + WAIT )) s id st bad
  while :; do
    bad=""
    for s in "$@"; do
      id=$("${C[@]}" ps -q "$s" 2>/dev/null | head -1)
      st=$([[ -n "$id" ]] && docker inspect -f '{{.State.Status}}{{if .State.Health}}/{{.State.Health.Status}}{{end}}' "$id" || echo none)
      case "$st" in running|running/healthy) ;; *) bad="$bad $s=$st" ;; esac
    done
    [[ -z "$bad" ]] && return 0
    if (( $(date +%s) >= end )); then log "시간 초과:$bad"; return 1; fi
    sleep 5
  done
}

compose_apply() {      # $1 = 이미지별 값 (빈 값이면 TAG 를 따른다)
  set_env "$VAR" "$1"
  if (( ${#svcs[@]} )); then
    "${C[@]}" up -d --no-deps "${svcs[@]}" 2>&1 | grep -v 'variable is not set' || true
  fi
}

# ---------------------------------------------------------------- swarm (mgr1)
swarm_services() {     # 스택의 서비스 중 이 이미지를 쓰는 것 (replicas 0 인 job 도 같이 바꾼다)
  docker service ls --filter label=com.docker.stack.namespace=gamenuri --format '{{.Name}} {{.Image}}' \
    | awk -v p="/gamenuri/$img:" 'index($2, p) { print $1 }'
}

swarm_apply() {        # $1 = 이미지 참조. update_config(failure_action=rollback)이 있어 실패하면 Swarm 이 먼저 되돌린다
  local s rc=0
  for s in "${svcs[@]}"; do
    docker service update --quiet --detach=false --with-registry-auth --image "$1" "$s" >/dev/null || rc=1
  done
  return $rc
}

swarm_ready() {        # 모든 서비스가 새 이미지 + replicas n/n
  local s want got
  for s in "${svcs[@]}"; do
    got=$(docker service inspect -f '{{.Spec.TaskTemplate.ContainerSpec.Image}}' "$s")
    [[ "${got%@*}" == "$1" ]] || { log "$s 이미지가 $got (되돌려졌다)"; return 1; }
    # name 필터는 앞부분 일치라 이름이 정확히 같은 줄만 고른다
    want=$(docker service ls --filter "name=$s" --format '{{.Name}} {{.Replicas}}' | awk -v n="$s" '$1 == n { print $2 }')
    [[ "${want%%/*}" == "${want##*/}" ]] || { log "$s replicas $want"; return 1; }
  done
}

# ---------------------------------------------------------------- 실행
if [[ "$MODE" == compose ]]; then
  mapfile -t svcs < <(compose_services)
  log "교체할 서비스 ${#svcs[@]}개: ${svcs[*]:-(없음 — job 만 쓰는 이미지, 다음 실행부터 새 버전)}"
  compose_apply "$ver"
  if compose_ready "${svcs[@]}" && health; then ok=1; else ok=0; fi
  if (( !ok )); then
    log "되돌림: $img → $prev"
    compose_apply "$prev_var"
    compose_ready "${svcs[@]}" || log "되돌린 뒤에도 준비되지 않은 서비스가 있다 — 사람이 확인할 것"
  fi
else
  mapfile -t svcs < <(swarm_services)
  (( ${#svcs[@]} )) || die "스택에 $img 를 쓰는 서비스가 없다 (스택이 떠 있는지)"
  log "교체할 서비스 ${#svcs[@]}개: ${svcs[*]}"
  set_env "$VAR" "$ver"
  if swarm_apply "$ref" && swarm_ready "$ref" && health; then ok=1; else ok=0; fi
  if (( !ok )); then
    log "되돌림: $img → $prev"
    set_env "$VAR" "$prev_var"
    swarm_apply "$REGISTRY/gamenuri/$img:$prev" || log "되돌리기 update 가 실패한 서비스가 있다 — 사람이 확인할 것"
  fi
fi

secs=$(( $(date +%s) - start ))
if (( ok )); then
  log "배포 완료: $MODE $img $prev → $ver (서비스 ${#svcs[@]}개, ${secs}초)"
else
  log "배포 실패 → $prev 로 되돌림 (${secs}초)"; exit 1
fi
