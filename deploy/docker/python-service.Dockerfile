# 겜누리 Python 서비스 공통 이미지 (backend · collector · refiner)
#   docker build -f deploy/docker/python-service.Dockerfile --build-arg SERVICE=backend -t <harbor>/gamenuri/backend:<sha> .
#   (빌드 컨텍스트 = 레포 루트)
# SERVICE: backend | collector | pipeline
ARG PYTHON_IMAGE=python:3.12-slim
FROM ${PYTHON_IMAGE}
ARG SERVICE
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 TZ=UTC
# confluent-kafka 는 wheel 이 있어 컴파일러가 필요 없다. lxml 도 wheel 사용.
RUN groupadd -r app && useradd -r -g app -d /app app
WORKDIR /app
COPY shared/ shared/
COPY ${SERVICE}/requirements.txt ${SERVICE}/requirements.txt
RUN pip install ./shared -r ${SERVICE}/requirements.txt
COPY ${SERVICE}/ ${SERVICE}/
# 수집기가 읽는 대상 게임 목록 (collector/sources/*.py 가 레포 루트 기준 analysis/game_list 를 찾는다)
COPY analysis/game_list/ /app/analysis/game_list/
# 수집기 상태 파일(steam 리뷰 수집 위치) — 앱 계정이 써야 한다. /state 는 stack 의 collector-state 볼륨 자리
RUN mkdir -p /state && chown app:app /state && if [ -d ${SERVICE}/state ]; then chown -R app:app ${SERVICE}/state; fi
COPY deploy/docker/secrets-env.sh /usr/local/bin/secrets-env
WORKDIR /app/${SERVICE}
USER app
ENTRYPOINT ["secrets-env"]
