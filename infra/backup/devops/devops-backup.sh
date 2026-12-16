#!/usr/bin/env bash
# devops VM 매일 백업 — Gitea · Harbor (infra/backup/README.md 4.5 · 4.7).
#   gamenuri-devops-backup.timer 가 매일 01:50 KST 에 부른다 (root, 디스크 · CPU 는 idle 우선순위).
#   결과 /srv/backup/devops/YYYY-MM-DD/ — devops 에는 KEEP_LOCAL 일만 둔다(디스크가 빠듯하다).
#   node0 밖 사본처럼 이번엔 반대로 node0 이 02:30 에 읽기 전용으로 당겨 간다 (pull-node0.sh 재사용).
#
#   gitea-dump.tar.gz   저장소 · 첨부 · app.ini(SECRET_KEY · INTERNAL_TOKEN) · DB SQL — Gitea 공식 덤프
#   gitea-db.sql.gz     Postgres pg_dump — 같은 DB 를 Postgres 로 되살리기 쉬운 형식으로 한 번 더 (작다)
#   harbor-db.sql.gz    Harbor DB(registry): 프로젝트 · robot 계정 · 정책 · 프록시 엔드포인트
#   keys.tar.gz         Harbor secretkey · harbor.yml · 인증서, Gitea 인증서 · compose 파일
#                       → 비밀. 0600. 밖(USB 등)으로는 암호화해서만 (README 6장)
# 이미지(/data/harbor/registry)는 넣지 않는다 — git sha 로 다시 빌드 · 릴리스 태그는 따로 (README 4.5)
set -euo pipefail
ROOT=${BACKUP_ROOT:-/srv/backup/devops}
KEEP_LOCAL=${KEEP_LOCAL:-2}
GROUP=${BACKUP_GROUP:-backup-pull}     # node0 이 접속하는 읽기 전용 계정의 그룹
GITEA=${GITEA_CONTAINER:-gitea}
GITEA_DB=${GITEA_DB_CONTAINER:-gitea-db}
HARBOR_DB=${HARBOR_DB_CONTAINER:-harbor-db}

DAY=$(TZ=Asia/Seoul date +%F)
DIR="$ROOT/$DAY"
umask 077
mkdir -p "$DIR"
tmp() { echo "$DIR/.$1.tmp"; }            # 다 쓴 뒤 이름을 바꾼다 → 반쯤 쓴 파일을 당겨 가지 않는다

# 1) Gitea 공식 덤프 (stdout 으로 받아 컨테이너 안에 남기지 않는다. 로그는 stderr)
docker exec -u git "$GITEA" gitea dump --type tar.gz --file - --quiet > "$(tmp gitea-dump)"
mv "$(tmp gitea-dump)" "$DIR/gitea-dump.tar.gz"

# 2) Gitea DB · Harbor DB — 사용자 · DB 이름은 컨테이너의 환경 변수에서 (비밀번호는 컨테이너 안 로컬 접속이라 불필요)
docker exec "$GITEA_DB" sh -c 'pg_dump -U "$POSTGRES_USER" "${POSTGRES_DB:-$POSTGRES_USER}"' \
  | gzip > "$(tmp gitea-db)"
mv "$(tmp gitea-db)" "$DIR/gitea-db.sql.gz"
docker exec "$HARBOR_DB" pg_dump -U postgres registry | gzip > "$(tmp harbor-db)"
mv "$(tmp harbor-db)" "$DIR/harbor-db.sql.gz"

# 3) 키 · 설정 (있는 것만)
# harbor.yml · Harbor 가 만든 compose 는 설치 폴더 /opt/harbor/harbor/ 에 있다 (12/16 확인, /opt/harbor/harbor.yml 아님)
KEY_PATHS=${KEY_PATHS:-/data/harbor/secret /opt/harbor/harbor/harbor.yml /opt/harbor/harbor/docker-compose.yml /opt/harbor/cert /opt/gitea/certs /opt/gitea/docker-compose.yml /opt/gitea/compose.yml}
keys=()
for p in $KEY_PATHS; do
  if [[ -e $p ]]; then keys+=("$p"); fi
done
[[ -e /data/harbor/secret || -n ${KEY_PATHS_TEST:-} ]] \
  || { echo "devops backup FAILED: /data/harbor/secret 이 없다 (Harbor 키 없이는 DB 복구가 소용없다)" >&2; exit 1; }
tar -czf "$(tmp keys)" --absolute-names "${keys[@]}"
mv "$(tmp keys)" "$DIR/keys.tar.gz"

# 4) 내용 확인 — 빈 덤프 · 깨진 gzip 이면 실패 (gzip -t), 그다음 체크섬
for f in gitea-dump.tar.gz gitea-db.sql.gz harbor-db.sql.gz keys.tar.gz; do gzip -t "$DIR/$f"; done
# grep -q 는 찾자마자 끝나 zcat 이 Broken pipe → pipefail 로 "없다" 가 된다 (12/16 첫 실행). 끝까지 읽는 -c 로
zcat "$DIR/harbor-db.sql.gz" | grep -c 'CREATE TABLE public.project ' >/dev/null \
  || { echo "devops backup FAILED: harbor-db 덤프에 project 테이블이 없다" >&2; exit 1; }
date -u +%Y-%m-%dT%H:%M:%SZ > "$DIR/SNAPSHOT_AT"
(cd "$DIR" && find . -type f ! -name SHA256SUMS ! -name '.*' | sort | xargs sha256sum > SHA256SUMS)

# 5) node0 이 읽을 수 있게 그룹 읽기만 (keys 포함 — node0 쪽도 전용 계정 0750 폴더에만 쌓인다)
chgrp -R "$GROUP" "$ROOT"
chmod -R g+rX,g-w,o-rwx "$ROOT"

# 6) devops 에는 KEEP_LOCAL 일만
now=$(date -d "$DAY" +%s)
for d in "$ROOT"/20??-??-??; do
  [[ -d "$d" ]] || continue
  age=$(( (now - $(date -d "$(basename "$d")" +%s)) / 86400 ))
  if (( age >= KEEP_LOCAL )); then rm -r -- "$d"; echo "정리: $(basename "$d")"; fi
done
echo "devops backup ok $DAY ($(du -sh "$DIR" | cut -f1))"
