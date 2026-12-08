#!/bin/bash
# MariaDB 컨테이너가 "처음" 뜰 때 1번만 실행된다 (볼륨이 비어 있을 때).
#   dev/dump/ 에 MariaDB 덤프가 있으면 → 덤프를 넣는다
#   없으면                              → 빈 스키마 (docs/contracts/erd.sql · 매장 기본값 포함)
# 다시 넣고 싶으면: ./dev/scripts/restore-dump.sh   (또는 볼륨 삭제 후 재기동)
set -euo pipefail
shopt -s nullglob nocaseglob

SQL=(mariadb --protocol=socket -uroot "-p${MARIADB_ROOT_PASSWORD}")

files=(/dump/*.sql /dump/*.sql.gz /dump/*/*.sql /dump/*/*.sql.gz)
if ((${#files[@]})); then
  for f in "${files[@]}"; do
    echo "▶ 덤프 넣는 중: $f"
    if [[ "$f" == *.gz ]]; then reader=(gzip -dc "$f"); else reader=(cat "$f"); fi
    # 덤프에 CREATE DATABASE/USE 가 있으면 그대로, 없으면 gamenuri DB 에 넣는다
    if (set +o pipefail; "${reader[@]}" | head -c 2000000 | grep -qiE '^(USE|CREATE DATABASE)'); then
      "${reader[@]}" | "${SQL[@]}"
    else
      "${reader[@]}" | "${SQL[@]}" gamenuri
    fi
  done
else
  echo "▶ 덤프 없음 → 빈 스키마 (erd.sql)"
  "${SQL[@]}" < /schema/erd.sql
fi

# 앱 계정 권한 (덤프가 다른 계정명을 써도 개발 계정은 항상 쓸 수 있게)
"${SQL[@]}" -e "GRANT ALL PRIVILEGES ON gamenuri.* TO '${MARIADB_USER}'@'%'; FLUSH PRIVILEGES;"
echo "✔ gamenuri 테이블 $("${SQL[@]}" -Nse "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='gamenuri'")개"
