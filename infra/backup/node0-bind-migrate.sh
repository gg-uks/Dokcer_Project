#!/usr/bin/env bash
# 1회용 — node0 상태 볼륨을 named volume → 호스트 폴더 /DATA/<이름> 으로 옮긴다 (infra/backup/README.md 3.6, G1).
#   sudo bash infra/backup/node0-bind-migrate.sh            계획만 보여 준다 (아무것도 안 바꿈)
#   sudo bash infra/backup/node0-bind-migrate.sh --apply    DB 멈춤 → 복사 → 새 설정으로 다시 띄움 (서비스 약 2~5분 멈춤)
# 전에: git pull + render.py compose (compose.generated.yml 에 "-bind" 볼륨이 있어야 함) + 방금 뜬 백업
# 옛 named volume 은 지우지 않는다 → 문제가 있으면 render 를 되돌리고 up -d 하면 원래대로. 1주일 뒤 사람이 지운다
set -euo pipefail
REPO=$(cd "$(dirname "$0")/../.." && pwd)
GEN="$REPO/deploy/targets/compose.generated.yml"
C=(docker compose -p gamenuri-compose --env-file "$REPO/deploy/.env.compose" -f "$GEN")
VOLS=(mariadb-pr-data mariadb-re-data mongodb-pr-data mongo-se1-data mongo-se2-data refiner-state collector-state)
# 이 볼륨을 쓰는 상시 서비스 (수집기는 cron 이 잠깐 띄우는 job → 아래 flock 으로 막는다)
SVCS=(refiner mariadb-re mariadb-pr mongo-se2 mongo-se1 mongodb-pr)
APPLY=0; [[ ${1:-} == --apply ]] && APPLY=1

grep -q 'gamenuri-compose_mariadb-pr-data-bind' "$GEN" \
  || { echo "✗ $GEN 에 -bind 볼륨이 없다 → git pull 후 python deploy/targets/render.py compose" >&2; exit 1; }

echo "▶ 옮길 것"
for v in "${VOLS[@]}"; do
  src=/var/lib/docker/volumes/gamenuri-compose_$v/_data
  dst=/DATA/${v%-data}
  size=$( [[ -d $src ]] && du -sh "$src" | cut -f1 || echo "없음(빈 폴더로 만듦)" )
  if [[ -e $dst && -n $(ls -A "$dst" 2>/dev/null) ]]; then
    echo "✗ $dst 가 이미 비어 있지 않다 — 덮어쓰지 않는다 (확인 후 사람이 정리)" >&2; exit 1
  fi
  printf '   %-16s %8s → %s\n' "$v" "$size" "$dst"
done
echo "   멈췄다 다시 띄울 서비스: ${SVCS[*]} (backend 는 그동안 DB 오류)"
echo "   MariaDB 는 binlog 보관 8일(--binlog-expire-logs-seconds=691200) 로 다시 뜬다"
df -h / | tail -1
[[ $APPLY == 1 ]] || { echo; echo "계획만 보여 줬다. 실제로 하려면 --apply"; exit 0; }

T0=$SECONDS
# 수집 job 이 도중에 collector-state 에 쓰지 않게 run-job.sh 와 같은 잠금을 끝날 때까지 쥔다
# (그동안 cron 이 부른 job 은 잠금을 못 잡아 그 회차를 건너뛴다 — run-job.sh 의 flock -n)
install -d -m 0700 /run/lock/gamenuri
for job in $(grep -o 'compose [a-z-]*' "$REPO/deploy/targets/compose.generated.cron" | awk '{print $2}'); do
  [[ $job == backup ]] && continue
  exec {fd}>"/run/lock/gamenuri/$job.lock"
  flock -w 600 "$fd" || { echo "✗ $job 이 10분 넘게 돈다" >&2; exit 1; }
done

echo "▶ 1. 멈춤"
"${C[@]}" stop "${SVCS[@]}"

echo "▶ 2. 복사 (소유자 · 권한 · ACL 그대로)"
install -d -m 0755 /DATA
for v in "${VOLS[@]}"; do
  src=/var/lib/docker/volumes/gamenuri-compose_$v/_data
  dst=/DATA/${v%-data}
  if [[ -d $src ]]; then
    rsync -aHAX "$src/" "$dst/"
  else
    # 아직 한 번도 안 쓴 볼륨: 같은 이미지 계정(app)이 쓸 수 있게 refiner-state 와 같은 소유자로
    install -d "$dst"; chown "$(stat -c %u:%g /DATA/refiner-state)" "$dst"
  fi
  echo "   $v → $dst ($(du -sh "$dst" | cut -f1))"
done

echo "▶ 3. 새 설정으로 띄움 — 이 서비스들만 (--no-deps: 다른 서비스의 이미지 · 설정은 건드리지 않는다)"
"${C[@]}" up -d --no-deps "${SVCS[@]}"
echo "   완료 ($((SECONDS - T0))초) — 확인은 README 3.6"
