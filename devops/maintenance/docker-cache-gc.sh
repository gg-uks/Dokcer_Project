#!/usr/bin/env bash
# devops VM(CI 러너) 의 빌드 캐시 정리 — 전략은 docs/decisions.md (2026-12-14)
#   디스크가 WARN% 이상일 때만 72시간 동안 안 쓴 것 → 그래도 CRIT% 이상이면 24시간 동안 안 쓴 것까지.
#   대상: BuildKit 빌드 캐시(docker builder prune) + 태그 없는 이미지(docker image prune).
#   최근 캐시 · 태그 있는 이미지 · 볼륨 · 실행 중인 컨테이너 · Harbor 데이터는 건드리지 않는다.
#   정리 뒤에도 CRIT% 이상이면 실패로 끝난다 (systemd 가 failed 로 표시 → 사람이 원인을 본다).
# 설치 · 확인: docs/workbook/한예찬/WORKBOOK-cicd-구축.md 12장
set -euo pipefail

WARN=${CACHE_GC_WARN:-80}
CRIT=${CACHE_GC_CRIT:-90}
DIR=${CACHE_GC_DIR:-/var/lib/docker}

usage() { df --output=pcent "$DIR" | tail -n 1 | tr -dc '0-9'; }
prune() {
  echo "빌드 캐시 · 태그 없는 이미지 중 $1 지난 것 정리"
  docker builder prune -f --filter "until=$1" | tail -n 1    # "Total: …"
  docker image prune -f --filter "until=$1" | tail -n 1      # "Total reclaimed space: …"
}

before=$(usage)
if [ "$before" -lt "$WARN" ]; then
  echo "사용률 ${before}% (기준 ${WARN}% 미만): 정리하지 않음"
  exit 0
fi

prune 72h
if [ "$(usage)" -ge "$CRIT" ]; then prune 24h; fi

after=$(usage)
echo "사용률 ${before}% → ${after}%"
if [ "$after" -ge "$CRIT" ]; then
  echo "정리 뒤에도 ${after}% (기준 ${CRIT}%): 사람이 원인 확인 필요 (docker system df)" >&2
  exit 1
fi
