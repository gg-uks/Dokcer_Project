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
# 레이어 순서 = 덜 바뀌는 것부터: 서비스 requirements → shared → 서비스 소스.
# (shared/ 를 먼저 복사해 한 번에 설치하면 shared 한 줄만 고쳐도 confluent-kafka · lxml 등 전체를 다시 받는다.)
# shared 의 의존성(pydantic 등)은 어느 requirements.txt 에도 없다 → 아래 shared 설치에서 들어오므로 --no-deps 를 쓰지 말 것.
COPY ${SERVICE}/requirements.txt ${SERVICE}/requirements.txt
RUN pip install -r ${SERVICE}/requirements.txt
COPY shared/ shared/
RUN pip install ./shared
COPY ${SERVICE}/ ${SERVICE}/
# 수집기가 읽는 대상 게임 목록 (collector/sources/*.py 가 레포 루트 기준 analysis/game_list 를 찾는다)
COPY analysis/game_list/ /app/analysis/game_list/
# 수집기 상태 파일(steam 리뷰 수집 위치) — 앱 계정이 써야 한다. /state 는 stack 의 collector-state 볼륨 자리
RUN mkdir -p /state && chown app:app /state && if [ -d ${SERVICE}/state ]; then chown -R app:app ${SERVICE}/state; fi
COPY deploy/docker/secrets-env.sh /usr/local/bin/secrets-env
WORKDIR /app/${SERVICE}
USER app
ENTRYPOINT ["secrets-env"]
