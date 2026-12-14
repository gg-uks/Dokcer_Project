# Kafka Connect (distributed) + 플러그인 5종 — infra/kafka/README.md 11번과 같은 버전
# 3.8.0 은 지원 끝난 Alpine 3.20 위에 있어 Trivy CRITICAL → 같은 3.x 줄의 마지막 3.9.2 (2026-02).
# Connect 만 먼저 올린다. 3.9 Connect 는 3.8 브로커와 그대로 통신한다 (클라이언트 호환).
# 브로커(kafka1~5) 3.9.2 롤링 업그레이드는 따로 (docs/security.md I-01 후속)
ARG KAFKA_IMAGE=apache/kafka:3.9.2
FROM ${KAFKA_IMAGE}
USER root
ARG JDBC_VER=10.9.10
ARG MARIADB_DRIVER_VER=3.5.11
ARG MONGO_CONNECTOR_VER=3.1.3
ARG ES_SINK_VER=16.0.1
ARG TRANSFORMS_VER=1.6.2
ARG HUB=https://api.hub.confluent.io/api/plugins/confluentinc
ARG MAVEN=https://repo1.maven.org/maven2
RUN set -eux; apk add --no-cache curl unzip; P=/opt/kafka-plugins; mkdir -p $P/mongo-kafka-connect; cd /tmp; \
    for x in "kafka-connect-jdbc:${JDBC_VER}" "kafka-connect-elasticsearch:${ES_SINK_VER}" "connect-transforms:${TRANSFORMS_VER}"; do \
      n=${x%%:*}; v=${x##*:}; \
      curl -fsSL "$HUB/$n/versions/$v/archive" -o p.zip && unzip -q p.zip -d $P && rm p.zip; \
    done; \
    curl -fsSL "$MAVEN/org/mariadb/jdbc/mariadb-java-client/${MARIADB_DRIVER_VER}/mariadb-java-client-${MARIADB_DRIVER_VER}.jar" \
         -o $P/confluentinc-kafka-connect-jdbc-${JDBC_VER}/lib/mariadb-java-client-${MARIADB_DRIVER_VER}.jar; \
    curl -fsSL "$MAVEN/org/mongodb/kafka/mongo-kafka-connect/${MONGO_CONNECTOR_VER}/mongo-kafka-connect-${MONGO_CONNECTOR_VER}-all.jar" \
         -o $P/mongo-kafka-connect/mongo-kafka-connect-${MONGO_CONNECTOR_VER}-all.jar; \
    chown -R appuser:appuser $P
COPY deploy/docker/connect-entrypoint.sh /usr/local/bin/connect-entrypoint
USER appuser
ENV KAFKA_HEAP_OPTS="-Xms512m -Xmx512m"
EXPOSE 8083
ENTRYPOINT ["connect-entrypoint"]
