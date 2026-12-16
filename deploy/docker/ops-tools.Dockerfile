# 운영 작업 이미지: backup(mariadb-dump · mongodump) · es-users-sync · connect-apply · connect-exporter
#
# 보안(docs/security.md): Debian slim + MongoDB 배포판 .deb 는 고칠 버전이 없는 시스템 패키지 취약점이 200건 넘고,
# mongodump 도 배포판이 빌드한 Go 버전에 묶여 있다 → Alpine + mongodump · mongorestore 를 최신 Go 로 직접 빌드
ARG PYTHON_IMAGE=python:3.12-alpine
ARG GO_IMAGE=golang:1.27-alpine

# ── mongodump · mongorestore 만 소스에서 빌드 (백업 · 복구에 쓰는 2개) ──
FROM ${GO_IMAGE} AS mongo-tools
ARG MONGO_TOOLS_VER=100.20.1
# Trivy 가 지적한 Go 모듈을 고친 버전으로 올린다 (필요하면 여기에 추가)
ARG GO_MOD_UPGRADES="golang.org/x/net@latest"
RUN set -eux; apk add --no-cache curl; \
    curl -fsSL "https://github.com/mongodb/mongo-tools/archive/refs/tags/${MONGO_TOOLS_VER}.tar.gz" | tar xz -C /tmp; \
    cd /tmp/mongo-tools-${MONGO_TOOLS_VER}; \
    go get ${GO_MOD_UPGRADES}; \
    for t in mongodump mongorestore; do \
      CGO_ENABLED=0 go build -mod=mod -trimpath -o /out/$t ./$t/main; \
    done; \
    /out/mongodump --version; go version

FROM ${PYTHON_IMAGE}
# bash: backup · connect-apply 스크립트 / gettext-envsubst: connect-apply / findutils · coreutils: backup 의 find · stat
# APK_REFRESH: CI 가 UTC 날짜를 넘긴다 → 날마다 첫 빌드는 아래 apk upgrade 를 캐시 없이 다시 실행
# (12/16 ai-monitor 1.0.9 · 1.0.10: 캐시된 옛 libcurl 이 남아 Harbor 가 pull 을 412 로 막음)
ARG APK_REFRESH
RUN set -eux; apk upgrade --no-cache; \
    apk add --no-cache bash curl ca-certificates gzip findutils coreutils gettext-envsubst mariadb-client; \
    /usr/local/bin/python -m pip uninstall -y pip
COPY --from=mongo-tools /out/mongodump /out/mongorestore /usr/local/bin/
# MariaDB 클라이언트 11.x 는 기본이 'SSL 필수'인데 서버(10.11)는 내부망이라 TLS 를 안 쓴다
# → 그대로 두면 es-users-sync · backup 의 mariadb/mariadb-dump 가 'SSL is required' 로 실패. Alpine 은 /etc/my.cnf.d
RUN mkdir -p /etc/my.cnf.d && printf '[client]\nskip-ssl\n' > /etc/my.cnf.d/zz-gamenuri-no-ssl.cnf; \
    mongodump --version; mongorestore --version; mariadb-dump --version; envsubst --version | head -1
WORKDIR /app
COPY pipeline/connect/ /app/pipeline/connect/
COPY infra/elk/es-users-sync /usr/local/bin/es-users-sync
COPY deploy/docker/backup.sh /usr/local/bin/backup
COPY deploy/docker/connect-apply.sh /usr/local/bin/connect-apply
COPY deploy/docker/connect-exporter.py /usr/local/bin/connect-exporter
COPY deploy/docker/secrets-env.sh /usr/local/bin/secrets-env
RUN chmod +x /usr/local/bin/*
ENTRYPOINT ["secrets-env"]
