# Kafka Connect (distributed) + 플러그인 5종 — infra/kafka/README.md 11번과 같은 버전
# Kafka 3.x(3.9.2) 본체에 묶인 Jetty 9 · jackson 2.16 의 HIGH · MEDIUM 을 없애려고 Connect 만 4.4 로 올린다.
# 4.x Connect 는 3.8 브로커와 그대로 통신한다 (클라이언트는 2.1 이상 브로커 지원). 브로커 업그레이드는 따로
ARG KAFKA_IMAGE=apache/kafka:4.4.0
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
# APK_REFRESH: CI 가 UTC 날짜를 넘긴다 → 날마다 첫 빌드는 아래 apk upgrade 를 캐시 없이 다시 실행
# (12/16 ai-monitor 1.0.9 · 1.0.10: 캐시된 옛 libcurl 이 남아 Harbor 가 pull 을 412 로 막음)
ARG APK_REFRESH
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
# ── Kafka 본체 라이브러리(/opt/kafka/libs) ──
# 4.4 는 Jetty 12 · 새 jackson · Netty 라 3.9.2 때의 HIGH 가 대부분 사라졌다 (dev Trivy 2026-12-14).
# 남은 2개만 같은 계열의 고친 버전으로 바꾼다. 받은 jar 는 Maven Central 의 .sha1 로 확인 (다르면 빌드 중단)
#  - snappy-java 1.1.10.7 → 1.1.10.9 (CVE-2026-108106 HIGH 등)
#  - lz4-java(at.yawk.lz4) 1.11.2 → 1.11.4 (CVE-2026-106451 HIGH 등, ES 플러그인도 1.11.4)
# Connect 워커가 쓰지 않는 명령줄 셸용 jline 은 지운다 (4.x 는 ZooKeeper jar 가 원래 없음)
ARG SNAPPY_VER=1.1.10.9
ARG LZ4_VER=1.11.4
# ES 싱크 플러그인 안의 opentelemetry 1.62.0 → 1.67.0 (CVE-2026-118259 MEDIUM). api · common · context · incubator 를
# 같은 버전으로 맞춰 바꾼다 (OpenTelemetry 는 모듈끼리 버전을 섞으면 안 됨)
ARG OTEL_VER=1.67.0
RUN set -eux; cd /opt/kafka/libs; \
    swap() { g=$1; a=$2; v=$3; \
      u="$MAVEN/$g/$a/$v/$a-$v.jar"; \
      curl -fsSL "$u" -o "$a-$v.jar.new"; curl -fsSL "$u.sha1" -o /tmp/x.sha1; \
      echo "$(head -c 40 /tmp/x.sha1)  $a-$v.jar.new" | sha1sum -c -; \
      for old in "$a"-[0-9]*.jar; do [ -e "$old" ] && rm "$old"; done; \
      mv "$a-$v.jar.new" "$a-$v.jar"; }; \
    swap org/xerial/snappy snappy-java "$SNAPPY_VER"; \
    swap at/yawk/lz4 lz4-java "$LZ4_VER"; \
    cd /opt/kafka-plugins/confluentinc-kafka-connect-elasticsearch-${ES_SINK_VER}/lib; \
    for m in api common context; do swap io/opentelemetry opentelemetry-$m "$OTEL_VER"; done; \
    swap io/opentelemetry opentelemetry-api-incubator "$OTEL_VER-alpha"; \
    chown appuser:appuser opentelemetry-*.jar; ls opentelemetry-*.jar; \
    cd /opt/kafka/libs; \
    rm -f jline-*.jar zookeeper-*.jar /tmp/x.sha1; \
    if ls jline*.jar zookeeper*.jar >/dev/null 2>&1; then echo "지울 jar 남음"; exit 1; fi; \
    ls | sed -n '/jackson-databind\|jetty-server\|netty-handler\|plexus\|snappy\|lz4/p'
COPY deploy/docker/connect-entrypoint.sh /usr/local/bin/connect-entrypoint
USER appuser
ENV KAFKA_HEAP_OPTS="-Xms512m -Xmx512m"
EXPOSE 8083
ENTRYPOINT ["connect-entrypoint"]
