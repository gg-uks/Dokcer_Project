#!/bin/sh
# 개발용 ES 초기화 — deploy/post-deploy.sh 3단계와 같은 파일을 쓴다 (로그인 없음 · 여러 번 실행해도 됨)
set -eu
ES=${ES_URL:-http://elk:9200}
C="curl -fsS -H Content-Type:application/json"
for f in games game-aliases reviews; do
  idx=$(echo "$f" | tr - _)
  $C -XPUT "$ES/$idx" -d @"/infra/monstache/$f-index.json" >/dev/null 2>&1 && echo "+ $idx" || echo "= $idx (있음)"
done
$C -XPUT "$ES/users" -d @/infra/elk/users-index.json >/dev/null 2>&1 && echo "+ users" || echo "= users (있음)"
$C -XPUT "$ES/_index_template/clickstream" -d @/infra/elk/clickstream-template.json >/dev/null
$C -XPUT "$ES/_enrich/policy/games-name" \
  -d '{"match":{"indices":"games","match_field":"game_id","enrich_fields":["name","name_ko"]}}' >/dev/null 2>&1 || true
$C -XPUT "$ES/_enrich/policy/users-name" \
  -d '{"match":{"indices":"users","match_field":"user_id","enrich_fields":["display_name"]}}' >/dev/null 2>&1 || true
for p in games-name users-name; do
  $C -XPOST "$ES/_enrich/policy/$p/_execute?wait_for_completion=true" >/dev/null
done
$C -XPUT "$ES/_ingest/pipeline/clickstream-game-name" -d @/infra/elk/clickstream-pipeline.json >/dev/null
echo "✔ ES 준비 끝 (인덱스 4 · 템플릿 · enrich 2 · 파이프라인)"
