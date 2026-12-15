# CI 가 이미지를 만들고 검사할 때 쓰는 버전과 이미지 목록 — 이 값들의 유일한 한 곳.
# build-image.sh · trivy-db.sh 가 `. images.sh` 로 읽는다. 베이스 이미지나 Trivy 버전을 올릴 때는 여기만 고친다.
# (deploy.yml 의 main 빌드 · PR 이미지 검사와 release.yml 의 태그 릴리스에 같은 설정이 복사돼 있어 어긋나던 것을 막으려고 모음)
# Dockerfile 안의 `ARG KAFKA_IMAGE=…` 기본값은 로컬 빌드용이라 CI 는 아래 값을 --build-arg 로 덮어쓴다.
: "${REGISTRY:?REGISTRY 환경 변수가 필요하다 (예: harbor.gamenuri.internal:8443)}"

PYTHON_IMAGE=$REGISTRY/dockerhub/library/python:3.12-alpine
GO_IMAGE=$REGISTRY/dockerhub/library/golang:1.27-alpine
ALPINE_IMAGE=$REGISTRY/dockerhub/library/alpine:3.24
KAFKA_IMAGE=$REGISTRY/dockerhub/apache/kafka:4.4.0
TRIVY_IMAGE=$REGISTRY/dockerhub/aquasec/trivy:0.76.2
ZAP_IMAGE=$REGISTRY/dockerhub/zaproxy/zap-stable:2.17.1      # 웹 동적 검사 (zap-baseline.sh). 약 1.1GB

ALL_IMAGES="backend collector refiner ai-monitor frontend kafka-connect ops-tools cadvisor monstache"

# image_spec <이름> : IMG_FILE(Dockerfile) 과 IMG_ARGS(--build-arg 로 넘길 값, 없으면 빈 문자열)를 정한다. 모르는 이름이면 실패.
image_spec() {
  IMG_ARGS=""
  case "$1" in
    backend)       IMG_FILE=deploy/docker/python-service.Dockerfile; IMG_ARGS="SERVICE=backend" ;;
    collector)     IMG_FILE=deploy/docker/python-service.Dockerfile; IMG_ARGS="SERVICE=collector" ;;
    refiner)       IMG_FILE=deploy/docker/python-service.Dockerfile; IMG_ARGS="SERVICE=pipeline" ;;
    ai-monitor)    IMG_FILE=deploy/docker/python-service.Dockerfile; IMG_ARGS="SERVICE=ai-monitor" ;;
    frontend)      IMG_FILE=deploy/docker/frontend.Dockerfile ;;
    kafka-connect) IMG_FILE=deploy/docker/kafka-connect.Dockerfile ;;
    ops-tools)     IMG_FILE=deploy/docker/ops-tools.Dockerfile ;;
    cadvisor)      IMG_FILE=deploy/docker/cadvisor.Dockerfile ;;   # 공식 이미지가 옛 Go 로 빌드돼 최신 Go 로 다시 빌드
    monstache)     IMG_FILE=deploy/docker/monstache.Dockerfile ;;  # 같은 이유
    *) return 1 ;;
  esac
}
