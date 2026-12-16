#!/usr/bin/env bash
# 다른 서버의 매일 백업을 읽기 전용으로 당겨 온다 — 밖 사본 (infra/backup/README.md 4.6 · 4.7).
#   devops: gamenuri-backup-pull.timer 02:00 → node0 백업(01:30)을 /srv/backup/node0 으로
#   node0 : gamenuri-backup-pull-devops.timer 02:30 → devops 백업(01:50)을 /srv/backup/devops 로
#           (같은 스크립트, service 의 Environment 로 BACKUP_SRC · BACKUP_DEST · KEEP_DAILY 만 바꾼다)
#   - 당겨 오기(pull): devops 가 키를 갖고 node0 에 읽기 전용(rrsync -ro)으로 접속한다.
#     node0 은 devops 에 접속할 수 없으므로 node0 이 털려도 이 사본은 못 지운다.
#   - 디스크 부담: 하루 약 255MB 를 한 번. service 의 IOSchedulingClass=idle · Nice=19 에 더해
#     --bwlimit 로 초당 쓰기를 묶는다 → CI 빌드 · Harbor 와 겹쳐도 그쪽이 먼저 디스크를 쓴다.
#   - 보관: 날짜 폴더 KEEP_DAILY 일 + 일요일 것은 KEEP_WEEKLY 일 (GFS 의 일 · 주, README 5장).
#     node0 쪽 보관(7일)보다 길어야 지운 폴더를 다음 날 다시 받아 오지 않는다.
set -euo pipefail
SRC=${BACKUP_SRC:-${NODE0_BACKUP_SRC:-backup-pull@node0:/}}   # rrsync 가 / 를 상대의 백업 폴더로 묶는다
DEST=${BACKUP_DEST:-/srv/backup/node0}
BWLIMIT=${BWLIMIT:-20m}
KEEP_DAILY=${KEEP_DAILY:-10}
KEEP_WEEKLY=${KEEP_WEEKLY:-28}

[[ -d "$DEST" ]] || { echo "pull FAILED: $DEST 없음 (README 4.6 준비 단계)" >&2; exit 1; }

# 날짜 폴더만, 지우기 없이(--delete 안 씀) 받는다. 이미 받은 폴더는 건너뛰므로 매일 새 폴더 하나만 옮긴다
rsync -a --bwlimit="$BWLIMIT" --include='/20??-??-??/***' --exclude='*' "$SRC" "$DEST/"

# 오늘(KST) 폴더가 와야 성공. 체크섬으로 복사본이 원본과 같은지 확인 (restore.sh 도 같은 파일을 본다)
today=$(TZ=Asia/Seoul date +%F)
[[ -f "$DEST/$today/SHA256SUMS" ]] || {
  echo "pull FAILED: $SRC 에 $today 백업이 없다 (상대 쪽 백업 실패? node0: /var/log/gamenuri-backup.log · devops: journalctl -u gamenuri-devops-backup)" >&2
  exit 1
}
(cd "$DEST/$today" && sha256sum --quiet -c SHA256SUMS)

# 보관 정리 — 폴더 이름의 날짜로 판단 (rsync -a 가 node0 의 수정 시각을 그대로 가져오므로 mtime 은 쓰지 않는다)
now=$(date -d "$today" +%s)
for d in "$DEST"/20??-??-??; do
  [[ -d "$d" ]] || continue
  day=$(basename "$d")
  age=$(( (now - $(date -d "$day" +%s)) / 86400 ))
  keep=$KEEP_DAILY
  [[ $(date -d "$day" +%u) == 7 ]] && keep=$KEEP_WEEKLY   # 일요일 = 주간 보관본
  if (( age > keep )); then rm -r -- "$d"; echo "정리: $day (${age}일 지남)"; fi
done

date +%s > "$DEST/.last-pull"
echo "pull ok $today ($(du -sh "$DEST/$today" | cut -f1)) · 보관 $(ls -1d "$DEST"/20??-??-?? | wc -l)개"
