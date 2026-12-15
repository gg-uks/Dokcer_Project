#!/usr/bin/env bash
# node0(Single · Compose) 매일 백업 — root crontab 에서 01:30 KST 에 부른다 (infra/backup/README.md 4.6).
#   1) run-job.sh compose backup → /srv/gamenuri/backup/YYYY-MM-DD (DB 덤프 2개 · 정제기 상태 · SNAPSHOT_AT · SHA256SUMS, 7일)
#   2) devops 가 읽을 수 있게 그룹 읽기 권한만 연다. backup.sh 는 umask 077 로 root 전용 파일을 만든다
#   node0 밖 사본은 devops 가 02:00 에 당겨 간다 (devops/pull-node0.sh). node0 은 devops 에 접속하지 않는다
#   → node0 이 털려도 devops 사본은 못 건드린다.
set -euo pipefail
REPO=$(cd "$(dirname "$0")/../.." && pwd)
STORE=${BACKUP_STORE:-/srv/gamenuri/backup}
GROUP=${BACKUP_GROUP:-backup-pull}   # devops 가 접속하는 계정의 그룹 (읽기만)

"$REPO/deploy/targets/run-job.sh" compose backup
chgrp -R "$GROUP" "$STORE"
chmod -R g+rX,g-w,o-rwx "$STORE"
echo "$(date -Is) node0 backup ok: $(ls -1d "$STORE"/20??-??-?? | tail -1)"
