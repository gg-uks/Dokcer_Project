#!/usr/bin/env bash
# 이미지 빌드 · Trivy 검사 · push — ci.yml(main 빌드 · PR 이미지 검사)과 release.yml(태그 릴리스)이 같이 쓴다.
# 버전과 이미지 목록은 images.sh 한 곳. 워크플로에는 "언제 돌릴지"만 남기고 "무엇을 어떻게"는 여기 둔다.
#
#   사용: bash .gitea/ci/build-image.sh <명령> [인자]
#     login                  Harbor 로그인 (HARBOR_USER · HARBOR_PASSWORD)
#     build <이미지>         빌드. 태그: main 머지 = sha-<7자> · VERSION 이 있으면 X.Y.Z · X.Y · X · sha-<7자>
#     promote <이미지>       릴리스용 (VERSION 필요): main 머지 때 Harbor 에 올린 sha-<7자> 를 받아 X.Y.Z · X.Y · X 태그만 붙인다
#                            (다시 빌드하지 않음 → 검사한 이미지 = 배포하는 이미지). 그 sha- 가 없으면 build 로 대신한다
#     trivy-report <이미지>  HIGH/CRITICAL 목록만 보여 준다 (실패시키지 않음)
#     trivy-gate <이미지>    수정판이 있는 CRITICAL 이면 실패 (push 전에 막는다)
#     push <이미지>          build 가 붙인 태그를 모두 push 하고(Harbor 에 같은 이미지로 이미 있으면 건너뜀),
#                            러너에 남은 옛 sha- 태그를 지운다 (최신 3개는 남김)
#     check <이미지>...      PR 용: 빌드만 해 보고 지운다. 하나라도 실패하면 실패 (RUN_ID 필요)
#     parse-tag              REF_NAME(<이미지>/X.Y.Z)을 읽어 image= · version= 을 GITHUB_OUTPUT 에 쓴다
#   환경 변수: REGISTRY · GIT_SHA(커밋 해시) · VERSION(릴리스일 때만, X.Y.Z) · PULL=1(베이스 이미지 새로 받기, 매주 빌드)
#   X.Y.Z 는 Harbor 태그 불변 규칙이 덮어쓰기를 막는다 (이미 있으면 push 가 실패 = 버전을 올릴 것). X.Y · X 는 별칭이라 덮어써진다.
set -eu
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/images.sh"

die() { echo "$*" >&2; exit 1; }

# 태그 목록(TAGS)과 라벨용 버전(LABEL_VERSION) 정하기
compute_tags() {
  : "${GIT_SHA:?GIT_SHA(커밋 해시)가 필요하다}"
  SHA7=${GIT_SHA:0:7}
  if [ -n "${VERSION:-}" ]; then
    TAGS=("$VERSION" "${VERSION%.*}" "${VERSION%%.*}" "sha-$SHA7"); LABEL_VERSION=$VERSION
  else
    TAGS=("sha-$SHA7"); LABEL_VERSION="sha-$SHA7"
  fi
}

# 베이스 이미지는 Harbor 프록시 캐시에서 받는다. 인자: <이미지> <태그 인자들...>
# BuildKit 필요 (러너에 docker-buildx). 구형 빌더는 containerd 저장소에서 캐시를 못 찾아 매번 새로 빌드했다 (12/14).
# --provenance=false: 증명(attestation) 매니페스트 없이 이전과 같은 단일 이미지로 push 한다.
docker_build() {
  local img=$1; shift
  image_spec "$img" || die "알 수 없는 이미지: $img"
  local ba=(); [ -n "$IMG_ARGS" ] && ba=(--build-arg "$IMG_ARGS")
  [ "${PULL:-}" = 1 ] && ba+=(--pull)   # 매주 빌드: 베이스 이미지를 새로 받는다 (이후 빌드도 새 베이스를 캐시로 쓴다)
  # APK_REFRESH: Dockerfile 의 apk upgrade 앞 ARG. 값(UTC 날짜)이 바뀌면 그 단계부터 캐시를 안 쓴다 →
  # 날마다 첫 빌드가 새로 고쳐진 Alpine 패키지를 받는다. 같은 날 두 번째 빌드부터는 캐시 그대로 (빠름).
  # 캐시가 며칠 묵으면 Harbor 스캔에 걸려 pull 이 412 로 막힌다 (12/16 ai-monitor 1.0.9 · 1.0.10)
  docker build --provenance=false -f "$IMG_FILE" ${ba[@]+"${ba[@]}"} \
    --build-arg APK_REFRESH="${APK_REFRESH:-$(date -u +%F)}" \
    --build-arg PYTHON_IMAGE="$PYTHON_IMAGE" \
    --build-arg KAFKA_IMAGE="$KAFKA_IMAGE" \
    --build-arg GO_IMAGE="$GO_IMAGE" \
    --build-arg ALPINE_IMAGE="$ALPINE_IMAGE" \
    "$@" .
}

trivy_run() { docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v trivy-cache:/root/.cache "$TRIVY_IMAGE" image --skip-db-update --skip-java-db-update --cache-backend memory --skip-version-check "$@"; }

cmd_login() {
  printf '%s' "${HARBOR_PASSWORD:?HARBOR_PASSWORD 가 필요하다}" | docker login "$REGISTRY" -u "${HARBOR_USER:?HARBOR_USER 가 필요하다}" --password-stdin
}

cmd_build() {
  local img=$1; compute_tags
  local ref=$REGISTRY/gamenuri/$img targs=() t
  for t in "${TAGS[@]}"; do targs+=(-t "$ref:$t"); done
  # --cache-from $ref:main 은 쓰지 않는다: 러너에 남은 이전 :main 을 캐시로 복원하다 "failed to read diff archive" 로 실패
  # (Docker 29 containerd 저장소 + 구형 빌더). 같은 데몬이라 로컬 레이어 캐시는 그대로 쓰인다.
  docker_build "$img" \
    --label org.opencontainers.image.revision="$GIT_SHA" \
    --label org.opencontainers.image.version="$LABEL_VERSION" \
    --label org.opencontainers.image.title="$img" \
    "${targs[@]}"
}

# 릴리스 = 승격. main 머지(ci.yml build 잡)가 이 커밋에서 이 이미지를 만들었으면 그것을 그대로 쓴다.
# 없는 경우(이 커밋에서 이미지가 안 바뀜 · 태그를 main 머지 커밋이 아닌 곳에 붙임)에만 이 커밋에서 새로 빌드한다.
# 라벨 revision 이 이 커밋 전체 해시와 같아야 승격한다 (7자 충돌 · 엉뚱한 이미지 방지).
# 뒤의 trivy-gate 는 그대로 돈다: 머지 뒤 새로 알려진 취약점이 있을 수 있다. push 는 받은 이미지 그대로라 digest 가 같다.
cmd_promote() {
  local img=$1 ref src rev t; compute_tags
  [ -n "${VERSION:-}" ] || die "promote 는 릴리스(VERSION=X.Y.Z)에서만 쓴다"
  image_spec "$img" || die "알 수 없는 이미지: $img"
  ref=$REGISTRY/gamenuri/$img; src=$ref:sha-$SHA7
  if docker pull -q "$src" >/dev/null 2>&1; then
    echo "sha_in_registry=true" >> "${GITHUB_OUTPUT:-/dev/null}"   # push 가 이 sha- 태그를 다시 올리지 않게 (아래 cmd_push 설명 · 412)
    rev=$(docker inspect -f '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$src" 2>/dev/null || true)
    if [ "$rev" = "$GIT_SHA" ]; then
      for t in "${TAGS[@]}"; do [ "$ref:$t" = "$src" ] || docker tag "$src" "$ref:$t"; done
      echo "승격: $img:sha-$SHA7 (main 머지 때 만들어 검사한 이미지) → ${TAGS[*]} — 다시 빌드하지 않음"
      docker inspect -f '원본 digest: {{ index .RepoDigests 0 }}' "$src" || true
      echo "promoted=true" >> "${GITHUB_OUTPUT:-/dev/null}"
      return 0
    fi
    echo "$src 는 있지만 다른 커밋($rev)의 이미지다 → 이 커밋에서 새로 빌드한다"
  else
    echo "$src 가 Harbor 에 없다 (이 커밋에서 $img 가 바뀌지 않았거나, 태그가 main 머지 커밋이 아닌 곳에 붙음) → 이 커밋에서 새로 빌드한다"
  fi
  echo "promoted=false" >> "${GITHUB_OUTPUT:-/dev/null}"
  cmd_build "$img"
}

cmd_trivy_report() { local img=$1; compute_tags; trivy_run --exit-code 0 --severity HIGH,CRITICAL "$REGISTRY/gamenuri/$img:sha-$SHA7"; }
cmd_trivy_gate()   { local img=$1; compute_tags; trivy_run --exit-code 1 --severity CRITICAL --ignore-unfixed "$REGISTRY/gamenuri/$img:sha-$SHA7"; }

# Harbor 불변 규칙은 X.Y.Z 태그에만 걸려 있지만 판단은 이미지(artifact) 단위다 → X.Y.Z 가 붙은 이미지의
# 다른 태그(sha-)를 다시 push 하면 같은 이미지여도 412 Precondition Failed. 승격 push 가 X.Y.Z 를 먼저 올리므로 걸린다.
# (12/15 ai-monitor/1.0.1 · 1.0.2 릴리스가 승격한 sha- 를 다시 push 하다 실패했다)
# 그래서 Harbor 에 **같은 digest 로 이미 있는** 태그는 건너뛴다. 다른 이미지로 덮어쓰려 하면 지금처럼 실패한다 (= 버전을 올릴 것).
# 덕분에 실패한 릴리스를 다시 실행해도 이미 올라간 태그에서 막히지 않는다.
local_digest() {   # <ref>:<tag> 의 레지스트리 digest. 이 레지스트리에서 받았거나 push 한 적이 없으면 빈 값
  docker inspect -f '{{range .RepoDigests}}{{println .}}{{end}}' "$1:$2" 2>/dev/null | grep "^$1@" | head -1 | cut -d@ -f2 || true
}
remote_digest() { # Harbor 에 있는 <ref>:<tag> 의 digest. 없거나 못 물으면 빈 값 (그러면 그냥 push 한다)
  docker buildx imagetools inspect "$1:$2" --format '{{.Manifest.Digest}}' 2>/dev/null || true
}
# SHA_IN_REGISTRY=true (release 의 promote 단계가 Harbor 에서 sha- 를 받았을 때): sha- 태그는 조회 없이 건너뛴다.
#   12/15 ai-monitor/1.0.3: 아래 digest 비교만으로는 CI 안에서 건너뛰지 못하고 sha- push 가 412 로 실패했다.
# 별칭(X.Y · X)은 push 에 실패해도 릴리스를 멈추지 않는다 (경고만). 배포는 X.Y.Z 로 하므로 별칭이 옛 이미지에
# 남아도 배포 · 되돌리기에는 영향이 없다. 12/16: 실패한 1.0.9 가 취약 이미지에 붙인 별칭 1.0 · 1 을 Harbor 가
# pull 차단(412)해서, docker push 가 덮어쓰기 전 HEAD 확인에서 막혀 다음 릴리스 1.0.11 까지 실패했다.
cmd_push() {
  local img=$1 t ref loc rem alias_fail=(); compute_tags
  ref=$REGISTRY/gamenuri/$img
  for t in "${TAGS[@]}"; do
    if [ "$t" = "sha-$SHA7" ] && [ "${SHA_IN_REGISTRY:-}" = true ]; then
      echo "건너뜀: $img:$t — Harbor 에 이미 있는 승격 원본 (X.Y.Z 가 붙어 불변이 된 이미지라 다시 올리지 않는다)"; continue
    fi
    loc=$(local_digest "$ref" "$t")
    if [ -n "$loc" ]; then
      rem=$(remote_digest "$ref" "$t")
      if [ "$rem" = "$loc" ]; then echo "이미 있음 (같은 이미지 $loc) → 건너뜀: $img:$t"; continue; fi
      echo "올림: $img:$t (로컬 $loc · Harbor ${rem:-없음 또는 조회 실패})"
    fi
    if [ -n "${VERSION:-}" ] && [ "$t" != "$VERSION" ] && [ "$t" != "sha-$SHA7" ]; then
      docker push "$ref:$t" || alias_fail+=("$t")
    else
      docker push "$ref:$t"
    fi
  done
  if [ ${#alias_fail[@]} -gt 0 ]; then
    echo "::warning::$img 별칭 ${alias_fail[*]} push 실패 — $VERSION 은 올라갔고 배포는 계속한다." \
      "Harbor 에서 이 별칭이 붙은 옛 이미지를 보고(412 면 취약 이미지 pull 차단), 별칭 태그만 지운 뒤 다음 릴리스 때 다시 붙는다"
  fi
  prune_local "$img"
}

# push 한 이미지는 러너에 계속 남아 디스크를 채운다 (머지마다 7개). 옛 sha- 태그만 지운다.
#  - 다 지우지 않는 이유: 남은 이미지의 레이어가 다음 빌드의 캐시다
#  - 1개가 아니라 3개: 동시에 도는 다른 실행(capacity 2)이 아직 push 하지 않은 이미지를 지우지 않게
#  - 이번에 만든 태그는 순서와 상관없이 남긴다. 지우기에 실패해도 push 는 이미 끝났으므로 job 은 성공이다
KEEP_LOCAL=3
prune_local() {
  local ref=$REGISTRY/gamenuri/$1 old
  old=$(docker images --format '{{.Tag}}' "$ref" | grep -E '^sha-[0-9a-f]{7}$' | tail -n +$((KEEP_LOCAL + 1)) | grep -vx "sha-$SHA7") || return 0
  for t in $old; do docker rmi "$ref:$t" >/dev/null 2>&1 && echo "로컬 정리: $1:$t" || echo "로컬 정리 건너뜀: $1:$t"; done
}

cmd_check() {
  : "${RUN_ID:?RUN_ID 가 필요하다}"
  local fail=0 img tag
  for img in "$@"; do
    image_spec "$img" || { echo "알 수 없는 이미지: $img"; fail=1; continue; }
    tag=pr-check/$img:$RUN_ID
    echo "::group::build $img"
    if docker_build "$img" -t "$tag"; then echo "OK   $img"; else echo "FAIL $img"; fail=1; fi
    echo "::endgroup::"
    docker rmi "$tag" >/dev/null 2>&1 || true          # 러너 디스크에 쌓이지 않게 (레이어 캐시는 남는다)
  done
  return $fail
}

cmd_parse_tag() {
  local t=${REF_NAME:?REF_NAME(태그 이름)이 필요하다} name ver
  name=${t%%/*}; ver=${t#*/}
  echo "$ver" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$' || die "태그 모양이 <이미지>/X.Y.Z 가 아니다: $t"
  image_spec "$name" || die "알 수 없는 이미지: $name"
  { echo "image=$name"; echo "version=$ver"; } >> "${GITHUB_OUTPUT:-/dev/stdout}"
  echo "$name $ver"
}

cmd=${1:-}; [ $# -gt 0 ] && shift
case "$cmd" in
  login) cmd_login ;;
  build) cmd_build "${1:?이미지 이름이 필요하다}" ;;
  promote) cmd_promote "${1:?이미지 이름이 필요하다}" ;;
  trivy-report) cmd_trivy_report "${1:?이미지 이름이 필요하다}" ;;
  trivy-gate) cmd_trivy_gate "${1:?이미지 이름이 필요하다}" ;;
  push) cmd_push "${1:?이미지 이름이 필요하다}" ;;
  check) cmd_check "$@" ;;
  parse-tag) cmd_parse_tag ;;
  *) die "사용: build-image.sh login|build|promote|trivy-report|trivy-gate|push|check|parse-tag (인자 설명은 파일 맨 위)" ;;
esac
