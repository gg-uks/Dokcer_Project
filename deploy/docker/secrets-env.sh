#!/bin/sh
# /run/secrets 안에서 이름이 대문자(환경 변수 모양)인 파일을 같은 이름의 환경 변수로 올린 뒤 원래 명령을 실행한다.
#   stack.yml:  secrets: [{ source: mariadb_backend_password, target: MARIADB_PASSWORD }]
#   → 컨테이너 안에서 MARIADB_PASSWORD=<값>  (shared Settings 가 그대로 읽는다)
# 비밀번호가 이미지·stack 파일·docker inspect 에 남지 않는다.
set -e
if [ -d /run/secrets ]; then
  for f in /run/secrets/*; do
    [ -f "$f" ] || continue
    n=$(basename "$f")
    case "$n" in *[!A-Z0-9_]*|[0-9]*) continue ;; esac
    export "$n=$(cat "$f")"
  done
fi
exec "$@"
