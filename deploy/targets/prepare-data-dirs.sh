#!/usr/bin/env bash
# 배포 전에 /DATA/<이름> 폴더를 만든다 — bind 볼륨은 폴더가 없으면 컨테이너가 뜨지 않는다 (infra/backup/README.md 3장).
#   ./deploy/targets/prepare-data-dirs.sh swarm      manager 에서. 노드마다 ssh 로 (deploy.sh 와 같은 방식, sudo 불필요)
#   ./deploy/targets/prepare-data-dirs.sh compose    node0 에서
# 먼저 python deploy/targets/render.py <모드> — <모드>.data-dirs ("<노드> <폴더> <서비스>") 를 만든다
# 이미 있는 폴더는 건드리지 않는다 (있음 · 소유자만 보여 줌). 여러 번 돌려도 같다
# 소유자: MariaDB · Mongo 는 이미지가 root 로 시작하며 스스로 맞춘다. refiner 는 app 계정으로 돌아 미리 맞춰야 한다
set -euo pipefail
cd "$(dirname "$0")"
mode=${1:?compose|swarm}
list=$mode.data-dirs
[[ -f $list ]] || { echo "✗ $list 없음 — 먼저 python deploy/targets/render.py $mode" >&2; exit 1; }
envf=../.env; [[ $mode == compose ]] && envf=../.env.compose
# 줄 뒤 주석(값 뒤의 '  # 설명')은 떼고 읽는다 — .env.example 을 복사한 줄에 붙어 있다
HUB=$(grep -E '^HUB=' "$envf" | tail -1 | cut -d= -f2- | sed 's/[[:space:]]\+#.*$//; s/[[:space:]]*$//')
[[ -n $HUB ]] || { echo "✗ $envf 에 HUB 가 없다" >&2; exit 1; }
IMG=${PREP_IMAGE:-$HUB/library/busybox:1.36}
# python-service.Dockerfile 의 app 계정 (alpine adduser -S). 12/16 node0 /DATA/refiner-state 에서 확인한 값
APP_OWNER=${APP_OWNER:-100:101}

on() {   # on <노드> docker ...  — compose 는 이 호스트, swarm 은 ssh
  local host=$1; shift
  # ssh -n: while read 의 목록을 ssh 가 먹지 않게
  if [[ $mode == compose ]]; then "$@" </dev/null; else ssh -n "$host" "$(printf '%q ' "$@")"; fi
}
while read -r host path svc; do
  [[ -n $host ]] || continue
  owner=""; [[ $svc == refiner || $svc == collector ]] && owner=$APP_OWNER
  # 폴더 만들기는 root 컨테이너로 (호스트 sudo 불필요). /DATA 는 docker 가 없으면 만든다
  out=$(on "$host" docker run --rm -v /DATA:/DATA "$IMG" sh -c '
    if [ -d "$1" ]; then echo "있음 $(stat -c %u:%g "$1")"
    else mkdir -p "$1" && chmod 750 "$1" && { [ -z "$2" ] || chown "$2" "$1"; } && echo "만듦 $(stat -c %u:%g "$1")"; fi
  ' sh "$path" "$owner")
  printf '  %-6s %-22s %-11s %s\n' "$host" "$path" "$svc" "$out"
done < "$list"
