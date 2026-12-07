#!/usr/bin/env bash
# infra/backup/backup.sh 의 컨테이너판. swarm-cronjob 이 매일 03:00(KST) 에 실행한다.
#   - 백업 저장 위치 /BACKUP = backup VM 의 NFS 공유 (stack 의 backup-store 볼륨)
#   - MARIADB_PASSWORD · MONGO_URI 는 secrets-env 가 /run/secrets 에서 올려 준다
set -euo pipefail
BACKUP_ROOT="${BACKUP_ROOT:-/BACKUP}"
RETENTION_DAYS="${RETENTION_DAYS:-7}"

# NFS 가 안 붙어 있으면(=빈 로컬 폴더) 컨테이너 디스크에 쌓이므로 표식 파일로 확인한다
if [[ ! -f "$BACKUP_ROOT/.backup-store" ]]; then
  echo "backup FAILED: $BACKUP_ROOT 에 .backup-store 표식이 없다 (backup VM NFS 확인)" >&2
  exit 1
fi

DAY=$(TZ=Asia/Seoul date +%F)
DIR="$BACKUP_ROOT/$DAY"
mkdir -p "$DIR"
umask 077
MYCNF=$(mktemp); trap 'rm -f "$MYCNF"' EXIT
printf '[client]\nuser=%s\npassword=%s\n' "${MARIADB_BACKUP_USER:-backup}" "$MARIADB_PASSWORD" > "$MYCNF"

mariadb-dump --defaults-extra-file="$MYCNF" -h "${MARIADB_READ_HOST:-mariadb-re}" --single-transaction gamenuri \
  | gzip > "$DIR/mariadb.sql.gz.tmp"
mv "$DIR/mariadb.sql.gz.tmp" "$DIR/mariadb.sql.gz"

mongodump --uri "$MONGO_URI" --readPreference=secondary --gzip --archive="$DIR/mongo.archive.gz.tmp" --quiet
mv "$DIR/mongo.archive.gz.tmp" "$DIR/mongo.archive.gz"

find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -name '20??-??-??' \
  -mtime +"$RETENTION_DAYS" -exec rm -rf -- {} +

# Prometheus 경보용 마지막 성공 시각 (textfile 대신 파일로 남기고 ai-monitor 가 읽는다)
date +%s > "$BACKUP_ROOT/.last-success"
echo "backup ok $DAY"
