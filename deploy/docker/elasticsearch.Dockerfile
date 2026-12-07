# ES 8.19 + 한국어 형태소 분석기(nori) — infra/elk/README.md 와 같은 버전으로 맞춘다
ARG ES_IMAGE=elasticsearch:8.19.25
FROM ${ES_IMAGE}
RUN bin/elasticsearch-plugin install --batch analysis-nori
