#!/usr/bin/env bash
# Trivy DB 를 한 번만 받고, 취약한 것이 분명한 이미지(canary)로 DB 가 비어 있지 않은지 확인한다.
# deploy.yml 의 main 빌드와 release.yml 의 태그 릴리스가 같이 쓴다 (CI 설정이 두 곳에 복사되어 어긋나던 것을 막으려고 한 곳으로 모음).
#   사용: REGISTRY=harbor.gamenuri.internal:8443 bash .gitea/ci/trivy-db.sh
# (2026-12-09: 병렬 잡이 같은 trivy-cache 볼륨에 동시에 받다가 trivy.db 가 16KiB 로 깨졌는데,
#  metadata.json 만 정상이라 Trivy 가 다시 받지 않고 모든 이미지를 "취약점 0" 으로 통과시켰다.)
set -eu
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/images.sh"        # REGISTRY · TRIVY_IMAGE (Trivy 버전은 images.sh 한 곳)

T=$TRIVY_IMAGE
CANARY=$REGISTRY/dockerhub/library/alpine:3.21.3     # 오래된 openssl 등이 있어 반드시 취약점이 나온다
trivy() { docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v trivy-cache:/root/.cache "$T" "$@"; }
fetch() { trivy image --download-db-only && trivy image --download-java-db-only; }
check() {
  # 결과를 변수에 받아 파이프 없이 검사한다. (grep -q 는 찾으면 먼저 끝나서, pipefail 이면
  # 앞 명령이 SIGPIPE 로 실패 처리되어 정상 DB 도 "검증 실패" 가 된다.)
  docker pull -q "$CANARY" >/dev/null || return 1
  out=$(trivy image --skip-db-update --skip-java-db-update --scanners vuln --format json -q "$CANARY") || return 1
  case "$out" in *'"VulnerabilityID"'*) return 0 ;; *) return 1 ;; esac
}
exec 9>/tmp/trivy-cache.lock; flock 9                # 잡 두 개가 동시에 받지 않게
fetch
if ! check; then
  echo "Trivy DB 검증 실패: DB 를 지우고 다시 받는다"
  trivy clean --vuln-db --java-db
  fetch
  check || { echo "Trivy DB 가 여전히 비어 있다. trivy-cache 볼륨과 네트워크를 확인할 것"; exit 1; }
fi
echo "Trivy DB 정상"
