# cAdvisor 를 최신 Go 로 다시 빌드 (보안: docs/security.md)
# 공식 이미지(gcr.io/cadvisor/cadvisor:v0.55.1)가 이미 최신 릴리스인데 옛 Go · 라이브러리로 빌드돼 있어
# Trivy fixed 178건(CRITICAL 4)이 남는다 → 같은 소스를 최신 Go 와 패치 버전 라이브러리로 다시 빌드한다.
# 기능은 같다. 실행 옵션 · 호스트 마운트는 stack 그대로.
ARG GO_IMAGE=golang:1.27-alpine
ARG ALPINE_IMAGE=alpine:3.24

FROM ${GO_IMAGE} AS build
ARG CADVISOR_VER=v0.55.1
# Trivy 가 남긴 라이브러리를 고친 버전으로 콕 집어 올린다 (패치 업만으로는 안 고쳐지는 것)
# github.com/docker/docker 는 v28 이 마지막이라(v29 부터 github.com/moby/moby 로 옮김) 올릴 수 없다 → 예외 (docs/security.md 7장)
#   남는 항목은 Docker 데몬(서버) 코드의 취약점. cAdvisor 는 이 모듈의 클라이언트 API 로 소켓에 읽기만 한다
ARG GO_MOD_UPGRADES="github.com/klauspost/compress@v1.20.2 google.golang.org/grpc@v1.83.2 go.opentelemetry.io/otel@v1.47.0 go.opentelemetry.io/otel/trace@v1.47.0 go.opentelemetry.io/otel/metric@v1.47.0"
RUN set -eux; apk add --no-cache curl git; \
    curl -fsSL "https://github.com/google/cadvisor/archive/refs/tags/${CADVISOR_VER}.tar.gz" | tar xz -C /tmp; \
    cd /tmp/cadvisor-${CADVISOR_VER#v}/cmd; \
    # 의존 라이브러리를 같은 메이저 · 마이너 안의 최신 패치로 (go get -u=patch), x/net 등은 최신으로
    go get -u=patch ./...; go mod tidy; \
    # 지정 버전은 tidy 뒤에 올린다 (tidy 가 다시 낮추지 않게). 실제 들어간 버전을 빌드 로그에 남긴다
    go get golang.org/x/net@latest golang.org/x/crypto@latest ${GO_MOD_UPGRADES}; \
    go list -m github.com/klauspost/compress google.golang.org/grpc go.opentelemetry.io/otel github.com/docker/docker; \
    CGO_ENABLED=0 go build -mod=mod -trimpath -tags netgo \
      -ldflags "-s -w -X github.com/google/cadvisor/version.Version=${CADVISOR_VER}" -o /out/cadvisor .; \
    /out/cadvisor --version; go version

FROM ${ALPINE_IMAGE}
# findutils: 컨테이너 디스크 사용량 계산(du · find). 공식 이미지와 같은 이유
# APK_REFRESH: CI 가 UTC 날짜를 넘긴다 → 날마다 첫 빌드는 아래 apk upgrade 를 캐시 없이 다시 실행
# (12/16 ai-monitor 1.0.9 · 1.0.10: 캐시된 옛 libcurl 이 남아 Harbor 가 pull 을 412 로 막음)
ARG APK_REFRESH
RUN apk upgrade --no-cache && apk add --no-cache findutils
COPY --from=build /out/cadvisor /usr/bin/cadvisor
EXPOSE 8080
ENTRYPOINT ["/usr/bin/cadvisor", "-logtostderr"]
