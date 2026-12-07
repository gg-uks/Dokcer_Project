# 운영 작업 이미지: backup(mariadb-dump · mongodump) · es-users-sync · connect-apply · connect-exporter
FROM python:3.12-slim
ARG MONGO_TOOLS_VER=100.10.0
RUN set -eux; apt-get update; \
    apt-get install -y --no-install-recommends mariadb-client gettext-base curl ca-certificates gzip findutils; \
    curl -fsSL "https://fastdl.mongodb.org/tools/db/mongodb-database-tools-debian12-x86_64-${MONGO_TOOLS_VER}.deb" -o /tmp/t.deb; \
    apt-get install -y /tmp/t.deb; rm -rf /tmp/t.deb /var/lib/apt/lists/*
WORKDIR /app
COPY pipeline/connect/ /app/pipeline/connect/
COPY infra/elk/es-users-sync /usr/local/bin/es-users-sync
COPY deploy/docker/backup.sh /usr/local/bin/backup
COPY deploy/docker/connect-apply.sh /usr/local/bin/connect-apply
COPY deploy/docker/connect-exporter.py /usr/local/bin/connect-exporter
COPY deploy/docker/secrets-env.sh /usr/local/bin/secrets-env
RUN chmod +x /usr/local/bin/*
ENTRYPOINT ["secrets-env"]
