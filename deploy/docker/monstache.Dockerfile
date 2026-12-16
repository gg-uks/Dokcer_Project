# Monstache(MongoDB → Elasticsearch 동기화)를 최신 Go 로 다시 빌드 (보안: docs/security.md)
# 공식 이미지(rwynn/monstache:6.8.0)가 최신 릴리스인데 옛 Go · 라이브러리로 빌드돼 있어 Trivy fixed 155건(CRITICAL 3)
# → 같은 소스를 최신 Go 와 패치 버전 라이브러리로 다시 빌드. stack 이 쓰는 /bin/sh · /bin/monstache 경로는 그대로.
ARG GO_IMAGE=golang:1.27-alpine
ARG ALPINE_IMAGE=alpine:3.24

FROM ${GO_IMAGE} AS build
ARG MONSTACHE_VER=v6.8.0
# Trivy 가 남긴 라이브러리를 고친 버전으로 콕 집어 올린다
ARG GO_MOD_UPGRADES="github.com/klauspost/compress@v1.20.2"
RUN set -eux; apk add --no-cache curl git; \
    curl -fsSL "https://github.com/rwynn/monstache/archive/refs/tags/${MONSTACHE_VER}.tar.gz" | tar xz -C /tmp; \
    cd /tmp/monstache-${MONSTACHE_VER#v}; \
    go get -u=patch ./...; go mod tidy; \
    # 지정 버전은 tidy 뒤에 올린다 (tidy 가 다시 낮추지 않게). 실제 들어간 버전을 빌드 로그에 남긴다
    go get golang.org/x/net@latest golang.org/x/crypto@latest ${GO_MOD_UPGRADES}; \
    go list -m github.com/klauspost/compress; \
    CGO_ENABLED=0 go build -mod=mod -trimpath -ldflags "-s -w" -o /out/monstache .; \
    /out/monstache -v; go version

FROM ${ALPINE_IMAGE}
# APK_REFRESH: CI 가 UTC 날짜를 넘긴다 → 날마다 첫 빌드는 아래 apk upgrade 를 캐시 없이 다시 실행
# (12/16 ai-monitor 1.0.9 · 1.0.10: 캐시된 옛 libcurl 이 남아 Harbor 가 pull 을 412 로 막음)
ARG APK_REFRESH
RUN apk upgrade --no-cache && apk add --no-cache ca-certificates
COPY --from=build /out/monstache /bin/monstache
# 디스크에 쓰지 않고 MongoDB · ES 에 접속만 한다 → root 아님
USER 65534:65534
ENTRYPOINT ["/bin/monstache"]
