# 겜누리 Python 서비스 공통 이미지 (backend · collector · refiner · ai-monitor)
#   docker build -f deploy/docker/python-service.Dockerfile --build-arg SERVICE=backend -t <harbor>/gamenuri/backend:<sha> .
#   (빌드 컨텍스트 = 레포 루트)
# SERVICE: backend | collector | pipeline | ai-monitor
#
# 보안(docs/security.md): Debian slim 은 고칠 버전이 없는 시스템 패키지 취약점(util-linux · pam · perl 등)이
# 100건 넘게 남는다 → Alpine 으로 바꾸고, 실행 이미지에는 빌드 도구 · pip 를 남기지 않는다.
#  - build 단계: 휠을 /opt/venv 에 설치. confluent-kafka 는 musl 용 휠이 없어 Alpine 의 librdkafka 로 빌드하고,
#    버전을 librdkafka 와 같은 major.minor 로 맞춘다 (서로 다르면 실행 때 경고 · 기능 차이)
#  - 실행 단계: /opt/venv 와 librdkafka 만 가져온다. apk upgrade 로 고친 패키지 반영, pip 제거
ARG PYTHON_IMAGE=python:3.12-alpine

FROM ${PYTHON_IMAGE} AS build
ARG SERVICE
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apk add --no-cache build-base librdkafka-dev libffi-dev
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /src
# 레이어 순서 = 덜 바뀌는 것부터: 서비스 requirements → shared → (실행 단계에서) 서비스 소스
COPY ${SERVICE}/requirements.txt ${SERVICE}/requirements.txt
RUN set -eux; \
    RK=$(apk info -e -v librdkafka-dev | sed -E 's/^librdkafka-dev-([0-9]+\.[0-9]+).*/\1/'); \
    echo "confluent-kafka==${RK}.*" > /tmp/constraints.txt; cat /tmp/constraints.txt; \
    pip install -c /tmp/constraints.txt -r ${SERVICE}/requirements.txt
COPY shared/ shared/
RUN pip install ./shared

FROM ${PYTHON_IMAGE}
ARG SERVICE
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=UTC PATH=/opt/venv/bin:$PATH
# librdkafka = confluent-kafka 가 쓰는 C 라이브러리. 기반 이미지의 pip 는 실행에 필요 없어 지운다
# APK_REFRESH: CI 가 UTC 날짜를 넘긴다 → 날마다 첫 빌드는 아래 apk upgrade 를 캐시 없이 다시 실행
# (12/16 ai-monitor 1.0.9 · 1.0.10: 캐시된 옛 libcurl 이 남아 Harbor 가 pull 을 412 로 막음)
ARG APK_REFRESH
RUN set -eux; apk upgrade --no-cache; apk add --no-cache librdkafka libstdc++; \
    /usr/local/bin/python -m pip uninstall -y pip; \
    addgroup -S app && adduser -S -G app -h /app app
COPY --from=build /opt/venv /opt/venv
RUN rm -rf /opt/venv/lib/python*/site-packages/pip /opt/venv/lib/python*/site-packages/pip-* /opt/venv/bin/pip*; \
    python -c "import confluent_kafka as c; print('confluent-kafka', c.version(), 'librdkafka', c.libversion())" \
      2>/dev/null || true
WORKDIR /app
COPY ${SERVICE}/ ${SERVICE}/
# 수집기가 읽는 대상 게임 목록 (collector/sources/*.py 가 레포 루트 기준 analysis/game_list 를 찾는다)
COPY analysis/game_list/ /app/analysis/game_list/
# 수집기 상태 파일(steam 리뷰 수집 위치) — 앱 계정이 써야 한다. /state 는 stack 의 collector-state 볼륨 자리
RUN mkdir -p /state && chown app:app /state && if [ -d ${SERVICE}/state ]; then chown -R app:app ${SERVICE}/state; fi
COPY deploy/docker/secrets-env.sh /usr/local/bin/secrets-env
WORKDIR /app/${SERVICE}
USER app
ENTRYPOINT ["secrets-env"]
