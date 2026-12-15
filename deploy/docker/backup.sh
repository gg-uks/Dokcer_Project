#!/usr/bin/env bash
# infra/backup/backup.sh 의 컨테이너판. 매일 01:30(KST) 에 실행한다 (Swarm: swarm-cronjob,
#     node0: root crontab → infra/backup/node0-backup.sh).
#   - 백업 저장 위치 /BACKUP = 호스트 /srv/gamenuri/backup (backup-store 볼륨). node0 밖 사본은 devops 가 당겨 감
#   - MARIADB_PASSWORD · MONGO_URI 는 secrets-env 가 /run/secrets 에서 올려 준다
set -euo pipefail
BACKUP_ROOT="${BACKUP_ROOT:-/BACKUP}"
RETENTION_DAYS="${RETENTION_DAYS:-7}"
START=$(date +%s)
DIR=""

# 결과 지표 → Pushgateway → Prometheus (07 데이터베이스 · BackupFailed/BackupStale 경보).
# POST 라 같은 이름 지표만 바뀐다: 실패해도 '마지막 성공 시각'은 그대로 남는다. 보내기 실패는 백업 결과와 무관.
report() {
  local ok=$1 now
  now=$(date +%s)
  [[ -z "${PUSHGATEWAY_URL:-}" ]] && return 0
  {
    echo "gamenuri_backup_last_run_timestamp_seconds $now"
    echo "gamenuri_backup_last_run_success $ok"
    echo "gamenuri_backup_last_run_duration_seconds $((now - START))"
    if [[ $ok == 1 ]]; then
      echo "gamenuri_backup_last_success_timestamp_seconds $now"
      echo "gamenuri_backup_size_bytes{target=\"mariadb\"} $(stat -c %s "$DIR/mariadb.sql.gz")"
      echo "gamenuri_backup_size_bytes{target=\"mongo\"} $(stat -c %s "$DIR/mongo.archive.gz")"
    fi
  } | python3 -c 'import sys, urllib.request as u
u.urlopen(u.Request(sys.argv[1], sys.stdin.buffer.read(), method="POST"), timeout=5)' \
    "$PUSHGATEWAY_URL/metrics/job/gamenuri_backup" 2>/dev/null \
    || echo "(백업 결과 지표 전송 실패 — 백업 자체와는 무관)" >&2
}
trap 'report 0' ERR

# NFS 가 안 붙어 있으면(=빈 로컬 폴더) 컨테이너 디스크에 쌓이므로 표식 파일로 확인한다
if [[ ! -f "$BACKUP_ROOT/.backup-store" ]]; then
  echo "backup FAILED: $BACKUP_ROOT 에 .backup-store 표식이 없다 (backup VM NFS 확인)" >&2
  report 0
  exit 1
fi

DAY=$(TZ=Asia/Seoul date +%F)
DIR="$BACKUP_ROOT/$DAY"
mkdir -p "$DIR"
umask 077
# 스냅샷 시각(UTC) — 복구 뒤 replay.py --since 에 넣는 값. 상태 파일 → DB 순서로 뜨므로
# 상태가 DB 보다 조금 이르다: 그 사이 메시지는 다시 보내도 price_history 에 많아야 한 줄 겹칠 뿐 빠지지 않는다
SNAP=$(date -u +%Y-%m-%dT%H:%M:%SZ)
# 정제기 상태 파일 (지난 가격 · 게임 ID 대응표). DB 와 같은 시각의 것이어야 replay 때 이력이 겹치지 않는다
# 정제기는 임시 파일에 쓰고 바꿔 끼우므로 언제 복사해도 반쯤 쓴 파일은 없다
if [[ -d /refiner-state ]]; then
  mkdir -p "$DIR/refiner-state"
  for f in refiner_last_prices.json refiner_id_map.json; do
    if [[ -f "/refiner-state/$f" ]]; then cp "/refiner-state/$f" "$DIR/refiner-state/$f"; fi
  done
fi
MYCNF=$(mktemp); trap 'rm -f "$MYCNF"' EXIT
printf '[client]\nuser=%s\npassword=%s\n' "${MARIADB_BACKUP_USER:-backup}" "$MARIADB_PASSWORD" > "$MYCNF"

mariadb-dump --defaults-extra-file="$MYCNF" -h "${MARIADB_READ_HOST:-mariadb-re}" --single-transaction gamenuri \
  | gzip > "$DIR/mariadb.sql.gz.tmp"
mv "$DIR/mariadb.sql.gz.tmp" "$DIR/mariadb.sql.gz"

mongodump --uri "$MONGO_URI" --readPreference=secondary --gzip --archive="$DIR/mongo.archive.gz.tmp" --quiet
mv "$DIR/mongo.archive.gz.tmp" "$DIR/mongo.archive.gz"

echo "$SNAP" > "$DIR/SNAPSHOT_AT"
(cd "$DIR" && find . -type f ! -name SHA256SUMS | sort | xargs sha256sum > SHA256SUMS)   # restore.sh 가 확인

find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -name '20??-??-??' \
  -mtime +"$RETENTION_DAYS" -exec rm -rf -- {} +

date +%s > "$BACKUP_ROOT/.last-success"       # 저장소에도 남긴다 (사람이 볼 때)
report 1
echo "backup ok $DAY"
