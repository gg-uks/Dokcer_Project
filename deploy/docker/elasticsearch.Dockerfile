# ES 8.19 + 한국어 형태소 분석기(nori) — infra/elk/README.md 와 같은 버전으로 맞춘다
# 기반: Elastic 의 Wolfi 판(최소 베이스). 기본 Ubuntu 판은 Ubuntu 가 아직 고치지 않은 취약점(affected 47)이 남는다.
# Trivy CRITICAL·HIGH·MEDIUM: Ubuntu 판 fixed 42 / affected 47 → 이 파일 fixed 0 / affected 0 (2026-12-15)
ARG ES_IMAGE=docker.elastic.co/elasticsearch/elasticsearch-wolfi:8.19.26
FROM ${ES_IMAGE}
USER root

# 1) OS: Elastic 이 /etc/apk/world 에 glibc·openssl 버전을 고정해 둠 → 고정을 풀고 공개 Wolfi 저장소에서 최신으로
#    (서명 키 wolfi-signing.rsa.pub 는 이미지에 들어 있어 서명 검증은 그대로 유지된다)
RUN echo https://packages.wolfi.dev/os >> /etc/apk/repositories \
 && sed -i -E 's/^(glibc-2\.44|glibc-2\.44-locale-posix|ld-linux-2\.44|libcrypt1-2\.44|openssl-4\.0-libcrypto|openssl-4\.0-libssl)=.*/\1/' /etc/apk/world \
 && apk upgrade --no-cache

# 2) Java: 취약한 jar 를 Maven Central 의 고친 버전으로 교체 (내려받은 jar 는 .sha1 로 확인)
#    guava 32.0.1 → 33.7.2-jre (모듈 5곳) · owasp-html-sanitizer → 20260101.1 (+ shim 2개 필요)
#    opentelemetry 1.62.0 → 1.67.0 (apm) · APM 에이전트 1.55.6 → 1.57.1 (안에 든 log4j-api 2.25.4 때문)
#    sql-cli 는 서버가 쓰지 않는 명령줄 도구라 삭제 (안에 든 jline-reader 3.21.0 때문)
RUN set -eu; M=https://repo1.maven.org/maven2; ES=/usr/share/elasticsearch/modules; \
    get() { url=$M/$(echo "$1" | tr . /)/$2/$3/$2-$3.jar; \
            curl -fsSL -o "$4" "$url"; \
            echo "$(curl -fsSL "$url.sha1" | cut -c1-40)  $4" | sha1sum -c - >/dev/null; }; \
    swap() { get "$2" "$3" "$4" "$(dirname "$1")/$3-$4.jar"; rm -f "$1"; }; \
    for f in $(find $ES -name 'guava-32.0.1-jre.jar'); do swap "$f" com.google.guava guava 33.7.2-jre; done; \
    O=com.googlecode.owasp-java-html-sanitizer; W=$ES/x-pack-watcher; \
    swap $W/owasp-java-html-sanitizer-20211018.2.jar $O owasp-java-html-sanitizer 20260101.1; \
    get $O java8-shim 20260101.1 $W/java8-shim-20260101.1.jar; \
    get $O java10-shim 20260101.1 $W/java10-shim-20260101.1.jar; \
    for f in $ES/apm/opentelemetry-*-1.62.0.jar; do swap "$f" io.opentelemetry "$(basename "$f" -1.62.0.jar)" 1.67.0; done; \
    swap $ES/apm/elastic-apm-agent-java8-1.55.6.jar co.elastic.apm elastic-apm-agent-java8 1.57.1; \
    rm -f /usr/share/elasticsearch/bin/elasticsearch-sql-cli /usr/share/elasticsearch/bin/elasticsearch-sql-cli-*.jar

USER 1000:0
RUN bin/elasticsearch-plugin install --batch analysis-nori
