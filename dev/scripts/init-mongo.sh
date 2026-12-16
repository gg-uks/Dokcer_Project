#!/bin/bash
# 개발용 MongoDB 초기화 — rs0(1대) · 인덱스(infra/mongodb/init-collections.js) · 덤프 있으면 복원
# 여러 번 실행해도 됨. 덤프는 컬렉션이 비어 있을 때만 넣는다 (다시 넣기: ./dev/scripts/restore-dump.sh)
set -euo pipefail
H=${MONGO_HOST:-mongodb-pr:27017}
mongosh --host "$H" --quiet --eval '
  try { rs.status().ok && print("= rs0 있음") }
  catch (e) { rs.initiate({_id: "rs0", members: [{_id: 0, host: "mongodb-pr:27017"}]}); print("+ rs0 초기화") }'
for _ in $(seq 30); do
  mongosh --host "$H" --quiet --eval 'db.hello().isWritablePrimary' | grep -q true && break; sleep 2
done
URI="mongodb://$H/gamenuri_raw?replicaSet=rs0"
mongosh "$URI" --quiet --file /infra/init-collections.js

docs=$(mongosh "$URI" --quiet --eval 'db.getCollectionNames().reduce((n,c)=>n+db.getCollection(c).estimatedDocumentCount(),0)')
if [[ "$docs" != "0" && "${FORCE:-0}" != 1 ]]; then echo "= gamenuri_raw 에 문서 $docs 개 → 덤프 복원 건너뜀"; exit 0; fi

# 폴더 깊이와 상관없이: *.archive(.gz) 중 가장 최근 1개, 없으면 mongodump 폴더(gamenuri_raw/)
a=$(find /dump -maxdepth 5 -type f \( -iname '*.archive' -o -iname '*.archive.gz' \) \
      -not -path '*/temp-collector/*' -not -path '*/collected/*' 2>/dev/null | sort | tail -1)
d=$(find /dump -maxdepth 5 -type d -name gamenuri_raw 2>/dev/null | sort | tail -1)
if [[ -n "$a" ]]; then
  echo "▶ mongorestore $a"
  gz=(); [[ "$a" == *.gz ]] && gz=(--gzip)
  mongorestore --uri "mongodb://$H/?replicaSet=rs0" "${gz[@]}" --archive="$a" --drop --quiet
elif [[ -n "$d" ]]; then
  echo "▶ mongorestore $d"
  mongorestore --uri "mongodb://$H/?replicaSet=rs0" --nsInclude 'gamenuri_raw.*' --drop --quiet "$(dirname "$d")"
else
  echo "= Mongo 덤프 없음 (dev/dump/ 아래 *.archive(.gz) 또는 mongodump 폴더)"
fi
echo "✔ Mongo 준비 끝"
