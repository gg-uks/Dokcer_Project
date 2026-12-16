#!/usr/bin/env bash
# =====================================================================
#  백업 복원 — MariaDB(mariadb.sql.gz) · MongoDB(mongo.archive.gz) 한 폴더를 스택에 넣는다
#    ./deploy/restore.sh <백업폴더>               임시 DB 로 (gamenuri_restore) — 운영 데이터는 그대로 (기본)
#    ./deploy/restore.sh --live <백업폴더>        운영 DB(gamenuri · gamenuri_raw)를 백업 내용으로 덮어쓴다
#    COMPOSE=1 (node0) · LOCAL=1 (PC 단일 노드) · 없으면 Swarm manager 에서
#  <백업폴더> = backup 작업의 /BACKUP/YYYY-MM-DD/ 또는 마이그레이션 backup-final/2026-12-07/ (같은 형식)
#    refiner-state/ 가 있으면 --live 때 정제기 상태 파일도 되돌린다 · SNAPSHOT_AT = replay.py --since 값
#  절차 · 판단 기준: docs/runbooks/backup-restore.md
#  비밀번호는 명령줄에 쓰지 않는다 (DB 관리자 비밀번호는 컨테이너 안 /run/secrets 에서)
# =====================================================================
set -euo pipefail
LIVE=0; YES=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --live) LIVE=1 ;;
    --yes) YES=1 ;;
    -h|--help) sed -n 3,9p "$0"; exit 0 ;;
    -*) echo "모르는 옵션: $1" >&2; exit 2 ;;
    *) break ;;
  esac
  shift
done
SRC=$(cd "${1:?백업 폴더를 지정 (예: ~/backup-final/2026-12-07)}" && pwd)
MDUMP="$SRC/mariadb.sql.gz"; MARCH="$SRC/mongo.archive.gz"
[[ -f "$MDUMP" && -f "$MARCH" ]] || { echo "✗ $SRC 에 mariadb.sql.gz · mongo.archive.gz 가 없다" >&2; exit 1; }

cd "$(dirname "$0")"
V=./.secrets; [[ "${COMPOSE:-0}" == 1 ]] && V=./.secrets-compose
. ./lib/stack-exec.sh

if [[ $LIVE == 1 ]]; then MDB=gamenuri; MGO=gamenuri_raw; else MDB=gamenuri_restore; MGO=gamenuri_restore; fi
step() { printf '\n▶ %s\n' "$*"; }
T0=$SECONDS

step "0. 확인 ($SRC → MariaDB $MDB · MongoDB $MGO)"
for sums in "$SRC/SHA256SUMS" "$SRC/../SHA256SUMS"; do
  if [[ -f "$sums" ]]; then
    (cd "$(dirname "$sums")" && sha256sum -c --ignore-missing --quiet SHA256SUMS) && echo "   체크섬 OK ($sums)"
    break
  fi
done
# 덤프에 USE · CREATE DATABASE 가 있으면 대상 DB 를 무시하고 그 DB 에 쓴다 → 임시 복원이 운영을 덮을 수 있어 막는다
if (set +o pipefail; gzip -dc "$MDUMP" | head -c 2000000 | grep -qiE '^(USE|CREATE DATABASE)'); then
  echo "✗ 덤프에 USE/CREATE DATABASE 가 있다. 대상 DB 를 정할 수 없어 멈춘다 (mariadb-dump 를 DB 하나로 다시 받기)" >&2; exit 1
fi
echo "   MariaDB 덤프 $(du -h "$MDUMP" | cut -f1) · MongoDB 아카이브 $(du -h "$MARCH" | cut -f1)"
SNAP=$(cat "$SRC/SNAPSHOT_AT" 2>/dev/null || echo "기록 없음 (12/15 이전 백업 — 폴더 이름 · 덤프 시각으로 판단)")
echo "   스냅샷 시각(UTC): $SNAP"
STATE=()
for f in refiner_last_prices.json refiner_id_map.json; do
  if [[ -f "$SRC/refiner-state/$f" ]]; then STATE+=("$f"); fi
done
echo "   정제기 상태 파일: ${STATE[*]:-없음}"
if [[ $LIVE == 1 ]]; then
  now=$(mdb -Nse "SELECT COUNT(*) FROM gamenuri.games" </dev/null 2>/dev/null || echo "?")
  echo "   ⚠ 운영 DB 를 덮어쓴다: MariaDB gamenuri 의 테이블을 지우고 다시 만든다(DROP TABLE) ·"
  echo "     MongoDB gamenuri_raw 의 컬렉션을 지우고 백업으로 채운다(--drop). 지금 games $now 건"
  echo "     백업 시각 이후에 쌓인 데이터는 사라진다 → 먼저 지금 상태를 백업했는지 확인 (Runbook R4)"
  if [[ $YES != 1 ]]; then
    read -r -p "   계속하려면 restore 를 입력: " ans </dev/tty
    [[ "$ans" == restore ]] || { echo "   취소"; exit 1; }
  fi
fi
exec </dev/null       # 이후 docker exec -i 가 터미널 입력을 기다리지 않게 (파일은 따로 넘긴다)

step "1. MariaDB → $MDB"
t=$SECONDS
[[ $LIVE == 1 ]] || mdb -e "CREATE DATABASE IF NOT EXISTS $MDB"
gzip -dc "$MDUMP" | mdb "$MDB"
echo "   완료 ($((SECONDS - t))초)"

# Mongo 를 --drop 으로 갈아엎는 동안 Monstache 가 따라 지우면 ES 인덱스가 기본 매핑으로 다시 생긴다
[[ $LIVE == 1 ]] && { echo "   monstache 끔 (3단계에서 다시 켠다. 중간에 실패하면 꺼진 채다)"; monstache off; }

step "2. MongoDB → $MGO"
t=$SECONDS
ns=(--nsInclude 'gamenuri_raw.*' --drop)
[[ $LIVE == 1 ]] || ns+=(--nsFrom 'gamenuri_raw.*' --nsTo "$MGO.*")
x mongodb-pr sh -c 'umask 077; f=$(mktemp)
  printf "password: %s\n" "$(cat /run/secrets/mongo_root_password)" > "$f"
  mongorestore --config "$f" -u root --authenticationDatabase admin --gzip --archive "$@" > "$f.log" 2>&1
  rc=$?; tail -1 "$f.log"; rm -f "$f" "$f.log"; exit $rc' mr "${ns[@]}" < "$MARCH"
echo "   완료 ($((SECONDS - t))초)"

if [[ $LIVE == 1 && ${#STATE[@]} -gt 0 ]]; then
  step "2-1. 정제기 상태 파일 → refiner /state (백업과 같은 시각의 지난 가격 · 대응표)"
  for f in "${STATE[@]}"; do
    # 정제기와 같은 방식: 임시 파일에 쓰고 바꿔 끼운다 (/state 는 app 계정 소유 — exec 기본 사용자도 app)
    x refiner sh -c 'cat > "/state/$1.tmp" && mv "/state/$1.tmp" "/state/$1"' sh "$f" < "$SRC/refiner-state/$f"
    echo "   $f"
  done
  restart_svc refiner             # 다시 읽게 (재시작 전에 저장하면 덮이므로 바로)
  echo "   정제기 재시작 — 로그의 '대응표 itad … steam …' 줄로 읽은 것 확인"
elif [[ $LIVE == 1 ]]; then
  echo
  echo "⚠ 백업에 정제기 상태 파일이 없다 → replay 전에 손으로 넣는다 (node0 워크북 8장). 없으면 price_history 가 겹친다"
fi

if [[ $LIVE == 1 ]]; then
  step "3. Elasticsearch 다시 채우기 (인덱스 확인 → Monstache 켜기 → MongoDB 전체를 다시 읽는다)"
  ensure_es_indices
  monstache on
  echo "   reviews 46만 건 기준 수 분. 확인: docs/runbooks/backup-restore.md 4장"
fi

step "건수 ($((SECONDS - T0))초)"
mdb -t "$MDB" <<'SQL'
SELECT (SELECT COUNT(*) FROM games) games, (SELECT COUNT(*) FROM prices_current) prices_current,
       (SELECT COUNT(*) FROM users) users, (SELECT COUNT(*) FROM wishlists) wishlists;
SELECT COUNT(*) price_history, MAX(collected_at) last_price FROM price_history;
SELECT COUNT(*) player_counts, MAX(collected_at) last_players FROM player_counts;
SQL
mjs <<JS
const d = db.getSiblingDB('$MGO');
d.getCollectionNames().sort().forEach(c => print('   ' + c, d[c].countDocuments({})));
JS
echo
echo "✔ 끝. last_price · last_players 가 백업 시각 직전이면 정상 (raw_* 는 14일 TTL 로 곧 줄어든다)"
[[ $LIVE == 1 ]] || echo "  임시 DB 확인 뒤 지우기: docs/runbooks/backup-restore.md 3장"
[[ $LIVE == 1 ]] && echo "  빈 구간 채우기: replay.py --since $SNAP (infra/backup/README.md 8.9)"
true
