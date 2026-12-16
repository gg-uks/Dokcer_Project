#!/usr/bin/env bash
# 지금 켜져 있는 환경(node0 · Swarm)을 알아내 배포 대상 · ZAP 대상을 GITHUB_OUTPUT 에 쓴다.
#   node0 과 Swarm 은 IP 가 같아(.244) 동시에 켜지 않는다. 그래서 각 환경의 frontend 주소에 /nginx-health 를 물어
#   응답하는 쪽을 고른다 (node0 :8081 · Swarm app1 :8080 — 서로의 포트는 열려 있지 않다).
#   환경 바꿀 때 Gitea 변수를 고칠 필요가 없다. 변수는 처음에 한 번만 넣는다 (docs/runbooks/auto-deploy.md):
#     node0 : DEPLOY_HOST · DEPLOY_USER · ZAP_TARGET
#     Swarm : SWARM_DEPLOY_HOST · SWARM_DEPLOY_USER · SWARM_ZAP_TARGET
#   출력: env=node0|swarm|none · deploy_host · deploy_user · zap_target
#   둘 다 응답하면 변수가 잘못된 것이라 실패한다. 둘 다 응답하지 않으면 env=none (배포 · 검사를 건너뜀).
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${REGISTRY:?}"

# Gitea 변수 칸에 붙여 넣으면 끝에 줄바꿈이 따라 들어올 수 있다 (12/16 SWARM_ZAP_TARGET → curl "Malformed input").
# 주소 · 호스트 · 계정 이름에는 공백이 없으므로 공백 · 줄바꿈을 모두 지운다
for v in ZAP_TARGET DEPLOY_HOST DEPLOY_USER SWARM_ZAP_TARGET SWARM_DEPLOY_HOST SWARM_DEPLOY_USER; do
  x=${!v:-}; printf -v "$v" '%s' "${x//[[:space:]]/}"
done

# 살아 있는지만 본다. curl 이 없으면 러너에 이미 있는 python 이미지로 (내부 CA 의 https 도 응답만 보면 되므로 인증서 검증 안 함)
probe() {
  local url=${1%/}/nginx-health
  if command -v curl >/dev/null; then
    curl -fsSk -m 5 -o /dev/null "$url"
  else
    docker run --rm "$REGISTRY/dockerhub/library/python:3.12-slim" python -c '
import ssl, sys, urllib.request
urllib.request.urlopen(sys.argv[1], timeout=5, context=ssl._create_unverified_context())' "$url" >/dev/null
  fi
}

# 왜 그 환경을 골랐는지(못 골랐는지) 로그에 남긴다 — 12/16 에 none 이 나와도 이유를 알 수 없었다
up=()
check() {   # check <환경> <변수 이름>
  local url=${!2:-} err
  if [[ -z "$url" ]]; then echo "  $1: $2 변수가 비어 있다"; return; fi
  if err=$(probe "$url" 2>&1); then echo "  $1: $url 응답"; up+=("$1")
  else echo "  $1: $url 응답 없음 — ${err##*$'\n'}"; fi
}
check node0 ZAP_TARGET
check swarm SWARM_ZAP_TARGET

case "${up[*]:-}" in
  node0) env=node0 host=${DEPLOY_HOST:-} user=${DEPLOY_USER:-} zap=$ZAP_TARGET ;;
  swarm) env=swarm host=${SWARM_DEPLOY_HOST:-} user=${SWARM_DEPLOY_USER:-} zap=$SWARM_ZAP_TARGET ;;
  "") env=none host="" user="" zap="" ;;
  *) echo "node0 과 Swarm 이 둘 다 응답한다 — ZAP_TARGET · SWARM_ZAP_TARGET 변수가 같은 곳을 가리키는지 확인"; exit 1 ;;
esac
if [[ "$env" != none && ( -z "$host" || -z "$user" ) ]]; then
  p=""; if [[ "$env" == swarm ]]; then p=SWARM_; fi
  echo "$env 가 켜져 있지만 배포 변수 ${p}DEPLOY_HOST · ${p}DEPLOY_USER 가 비어 있다"; exit 1
fi
echo "켜져 있는 환경: $env${zap:+ ($zap)}"
if [[ "$env" == none ]]; then echo "응답하는 환경이 없다 — 배포 · ZAP 검사를 건너뛴다"; fi
{ echo "env=$env"; echo "deploy_host=$host"; echo "deploy_user=$user"; echo "zap_target=$zap"; } >> "${GITHUB_OUTPUT:-/dev/stdout}"
