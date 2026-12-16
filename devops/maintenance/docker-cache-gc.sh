#!/usr/bin/env bash
# devops VM(CI 러너) 의 디스크 정리 — 전략은 docs/decisions.md (2026-12-16). 3시간마다 (docker-cache-gc.timer)
#   항상:        gamenuri 옛 릴리스 이미지(이미지마다 최신 3개 버전만 남김) · 태그 없는 이미지(24시간 지남)
#                · BuildKit 캐시(72시간 안 씀) · 그래도 캐시가 CACHE_MAX 를 넘으면 오래 안 쓴 것부터 그만큼까지
#   WARN% 이상:  캐시는 24시간 안 쓴 것, 태그 없는 이미지는 1시간 지난 것까지
#   CRIT% 이상:  안 쓰는 캐시 · 태그 없는 이미지 전부 (다음 빌드 한 번이 느려진다)
#   릴리스 이미지는 Harbor 에 있어 다시 받을 수 있다. 다른 태그 있는 이미지 · 볼륨 · 실행 중인 컨테이너 · Harbor 데이터는 건드리지 않는다.
#   정리 뒤에도 CRIT% 이상이면 실패로 끝난다 (systemd 가 failed 로 표시 → 사람이 원인을 본다).
# 설치 · 확인: docs/workbook/한예찬/WORKBOOK-cicd-구축.md 12장
set -euo pipefail

WARN=${CACHE_GC_WARN:-70}
CRIT=${CACHE_GC_CRIT:-90}
DIR=${CACHE_GC_DIR:-/var/lib/docker}
KEEP=${CACHE_GC_KEEP_RELEASES:-3}
CACHE_MAX=${CACHE_GC_CACHE_MAX:-6gb}

usage() { df --output=pcent "$DIR" | tail -n 1 | tr -dc '0-9'; }
prune() {   # <빌드 캐시를 안 쓴 시간> <태그 없는 이미지의 나이>
  echo "정리: 빌드 캐시 $1 · 태그 없는 이미지 $2 지난 것"
  docker builder prune -f --filter "until=$1" | tail -n 1    # "Total: …"
  docker image prune -f --filter "until=$2" | tail -n 1      # "Total reclaimed space: …"
}
# gamenuri 릴리스 이미지: 저장소마다 최신 KEEP 개 버전(X.Y.Z)의 이미지만 남긴다.
# 남기지 않는 이미지에 붙은 X.Y.Z · X.Y · X 태그를 지운다 (sha- 태그는 build-image.sh 가 정리).
prune_releases() {
  local all repo keep ref id
  all=$(docker images --format '{{.Repository}} {{.Tag}} {{.ID}}' | awk '$1 ~ /\/gamenuri\//')
  for repo in $(awk '{print $1}' <<< "$all" | sort -u); do
    keep=$(awk -v r="$repo" '$1 == r && $2 ~ /^[0-9]+\.[0-9]+\.[0-9]+$/ {print $2, $3}' <<< "$all" \
             | sort -rV | awk -v n="$KEEP" 'NR <= n {print $2}')
    [ -n "$keep" ] || continue    # X.Y.Z 가 하나도 없으면 손대지 않는다
    while read -r ref id; do
      if grep -qx "$id" <<< "$keep"; then continue; fi
      if docker rmi "$ref" > /dev/null 2>&1; then echo "옛 릴리스 정리: ${ref##*/}"; else echo "옛 릴리스 정리 건너뜀: ${ref##*/}"; fi
    done < <(awk -v r="$repo" '$1 == r && $2 ~ /^[0-9]+(\.[0-9]+(\.[0-9]+)?)?$/ {print $1 ":" $2, $3}' <<< "$all")
  done
}

before=$(usage)
prune_releases
prune 72h 24h
echo "정리: 빌드 캐시를 $CACHE_MAX 까지"
docker builder prune -af --max-used-space "$CACHE_MAX" | tail -n 1

if [ "$(usage)" -ge "$WARN" ]; then prune 24h 1h; fi
if [ "$(usage)" -ge "$CRIT" ]; then
  echo "정리: 안 쓰는 빌드 캐시 · 태그 없는 이미지 전부 (${CRIT}% 이상)"
  docker builder prune -af | tail -n 1
  docker image prune -f | tail -n 1
fi

after=$(usage)
echo "사용률 ${before}% → ${after}%"
if [ "$after" -ge "$CRIT" ]; then
  echo "정리 뒤에도 ${after}% (기준 ${CRIT}%): 사람이 원인 확인 필요 (docker system df)" >&2
  exit 1
fi
