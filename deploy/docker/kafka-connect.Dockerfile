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
# 기반 이미지가 나온 뒤 고쳐진 Alpine 패키지 반영 (openssl · gnutls · brotli 의 Trivy 'fixed' 항목)
RUN set -eux; apk upgrade --no-cache; apk add --no-cache curl unzip; P=/opt/kafka-plugins; mkdir -p $P/mongo-kafka-connect; cd /tmp; \
    for x in "kafka-connect-jdbc:${JDBC_VER}" "kafka-connect-elasticsearch:${ES_SINK_VER}" "connect-transforms:${TRANSFORMS_VER}"; do \
      n=${x%%:*}; v=${x##*:}; \
      curl -fsSL "$HUB/$n/versions/$v/archive" -o p.zip && unzip -q p.zip -d $P && rm p.zip; \
    done; \
    curl -fsSL "$MAVEN/org/mariadb/jdbc/mariadb-java-client/${MARIADB_DRIVER_VER}/mariadb-java-client-${MARIADB_DRIVER_VER}.jar" \
         -o $P/confluentinc-kafka-connect-jdbc-${JDBC_VER}/lib/mariadb-java-client-${MARIADB_DRIVER_VER}.jar; \
    curl -fsSL "$MAVEN/org/mongodb/kafka/mongo-kafka-connect/${MONGO_CONNECTOR_VER}/mongo-kafka-connect-${MONGO_CONNECTOR_VER}-all.jar" \
         -o $P/mongo-kafka-connect/mongo-kafka-connect-${MONGO_CONNECTOR_VER}-all.jar; \
    # JDBC 플러그인에 기본으로 든 다른 DB 드라이버는 쓰지 않는다 (우리는 MariaDB 만, 위에서 따로 넣음).
    # mssql-jdbc 등이 Trivy HIGH 를 늘리기만 하므로 지운다. Dialect 는 쓸 때만 드라이버를 찾는다
    L=$P/confluentinc-kafka-connect-jdbc-${JDBC_VER}/lib; \
    rm -f $L/mssql-jdbc-*.jar $L/jtds-*.jar $L/postgresql-*.jar $L/sqlite-jdbc-*.jar \
          $L/ojdbc*.jar $L/ons-*.jar $L/oraclepki-*.jar $L/orai18n-*.jar $L/osdt_*.jar \
          $L/simplefan-*.jar $L/ucp-*.jar $L/xdb-*.jar $L/xmlparserv2-*.jar; \
    ls $L; \
    chown -R appuser:appuser $P
# Kafka 3.9.2 에 든 Netty 4.1.125 → CVE-2026-75595(CRITICAL, netty-handler) 고친 4.1.137 로 교체.
# Netty 모듈은 버전을 섞으면 안 되므로 /opt/kafka/libs 의 netty-*.jar 를 모두 같은 버전으로 바꾼다
# (Maven Central 의 .sha1 로 받은 파일을 확인). 3.x 는 3.9.2 가 마지막이라 기반 이미지로는 못 고침
ARG NETTY_VER=4.1.137.Final
RUN set -eux; cd /opt/kafka/libs; \
    for f in netty-*.jar; do \
      a=$(echo "$f" | sed -E 's/-[0-9]+\.[0-9]+\.[0-9]+\.Final\.jar$//'); \
      u="$MAVEN/io/netty/$a/$NETTY_VER/$a-$NETTY_VER.jar"; \
      curl -fsSL "$u" -o "$a-$NETTY_VER.jar"; curl -fsSL "$u.sha1" -o /tmp/x.sha1; \
      echo "$(head -c 40 /tmp/x.sha1)  $a-$NETTY_VER.jar" | sha1sum -c -; \
      [ "$f" = "$a-$NETTY_VER.jar" ] || rm "$f"; \
    done; rm -f /tmp/x.sha1; ls netty-*.jar
COPY deploy/docker/connect-entrypoint.sh /usr/local/bin/connect-entrypoint
USER appuser
ENV KAFKA_HEAP_OPTS="-Xms512m -Xmx512m"
EXPOSE 8083
ENTRYPOINT ["connect-entrypoint"]
