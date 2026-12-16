# Kibana 8.19 — ES 와 같은 버전 (deploy/docker/elasticsearch.Dockerfile 과 함께 올린다)
# 기반: Elastic 의 Wolfi 판(최소 베이스). 공식 Ubuntu 판은 Ubuntu 가 고치지 않은 취약점이 남는다.
# Trivy CRITICAL·HIGH·MEDIUM: Ubuntu 판 fixed 84 / affected 50 → 이 파일 fixed 0 / affected 0 (2026-12-15)
ARG KIBANA_IMAGE=docker.elastic.co/kibana/kibana-wolfi:8.19.26
FROM ${KIBANA_IMAGE}
USER root

# 1) OS: Elastic 이 /etc/apk/world 에 패키지 버전을 고정해 둠 → 고정을 풀고 공개 Wolfi 저장소에서 최신으로 (서명 검증 유지)
RUN echo https://packages.wolfi.dev/os >> /etc/apk/repositories \
 && sed -i -E 's/^([^=<>~ ]+)[=~].*/\1/' /etc/apk/world \
 && apk upgrade --no-cache

# 2) Node 모듈: 취약한 모듈을 npm 레지스트리의 고친 버전으로 교체 (integrity sha512 확인)
#    교체 목록·이유는 kibana-npm-swap.js 주석. tar 8 · glob 14 는 메이저 변경 — 실제 호출 위치(Fleet·Canvas·@kbn/cli)에서 시험함
COPY deploy/docker/kibana-npm-swap.js /tmp/npm-swap.js
RUN N=$(find /usr/share/kibana/node -name node -type f | head -1) && $N /tmp/npm-swap.js && rm /tmp/npm-swap.js
USER 1000:0
