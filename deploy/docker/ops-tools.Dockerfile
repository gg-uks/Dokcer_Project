# 운영 작업 이미지: backup(mariadb-dump · mongodump) · es-users-sync · connect-apply · connect-exporter
FROM python:3.12-slim
# 100.10.0 은 Go 1.21.12 로 빌드되어 Trivy CRITICAL(CVE-2025-68121, crypto/tls) → 100.20.1 (Go 1.27.x, 2026-11)
ARG MONGO_TOOLS_VER=100.20.1
RUN set -eux; apt-get update; \
    apt-get install -y --no-install-recommends mariadb-client gettext-base curl ca-certificates gzip findutils; \
    curl -fsSL "https://fastdl.mongodb.org/tools/db/mongodb-database-tools-debian12-x86_64-${MONGO_TOOLS_VER}.deb" -o /tmp/t.deb; \
    apt-get install -y /tmp/t.deb; rm -rf /tmp/t.deb /var/lib/apt/lists/*; \
    # 백업 · 복구에 쓰는 mongodump · mongorestore 만 남긴다 (안 쓰는 도구 = 취약점 · 공격면만 늘림)
    rm -f /usr/bin/bsondump /usr/bin/mongoexport /usr/bin/mongofiles /usr/bin/mongoimport \
          /usr/bin/mongostat /usr/bin/mongotop; \
    mongodump --version; mongorestore --version
# MariaDB 클라이언트 11.x 는 기본이 'SSL 필수'인데 서버(10.11)는 내부망이라 TLS 를 안 쓴다
# → 그대로 두면 es-users-sync · backup 의 mariadb/mariadb-dump 가 'SSL is required' 로 실패
RUN mkdir -p /etc/mysql/conf.d && printf '[client]\nskip-ssl\n' > /etc/mysql/conf.d/zz-gamenuri-no-ssl.cnf \
 && mkdir -p /etc/mysql/mariadb.conf.d && cp /etc/mysql/conf.d/zz-gamenuri-no-ssl.cnf /etc/mysql/mariadb.conf.d/
WORKDIR /app
COPY pipeline/connect/ /app/pipeline/connect/
COPY infra/elk/es-users-sync /usr/local/bin/es-users-sync
COPY deploy/docker/backup.sh /usr/local/bin/backup
COPY deploy/docker/connect-apply.sh /usr/local/bin/connect-apply
COPY deploy/docker/connect-exporter.py /usr/local/bin/connect-exporter
COPY deploy/docker/secrets-env.sh /usr/local/bin/secrets-env
RUN chmod +x /usr/local/bin/*
ENTRYPOINT ["secrets-env"]
