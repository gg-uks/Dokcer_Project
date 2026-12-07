#!/usr/bin/env bash
# =====================================================================
#  키 zip(.env 파일 묶음)으로 실제 API 키를 넣고 → 다시 올리고 → 바로 수집까지
#    ./deploy/local/use-keys.sh ~/keys.zip
#  키 값은 화면 · 로그 · history 어디에도 찍지 않는다 (이름만 표시)
#  풀어 둔 임시 폴더는 끝나면 지운다. 키는 Docker secret 안에만 남는다.
# =====================================================================
set -euo pipefail
ZIP="${1:?사용법: $0 <키 zip 경로>}"
[[ -f "$ZIP" ]] || { echo "파일 없음: $ZIP"; exit 1; }
cd "$(dirname "$0")"
TMP=$(mktemp -d); chmod 700 "$TMP"; trap 'rm -rf "$TMP"' EXIT

echo "▶ 1. 키 읽기 (값은 표시 안 함)"
unzip -qo "$ZIP" -d "$TMP"
for k in ITAD_KEY TWITCH_CLIENT_ID TWITCH_CLIENT_SECRET STEAM_KEY GEMINI_API_KEY AI_MODEL \
         GOOGLE_CLIENT_SECRET SMTP_PASSWORD; do
  v=$(grep -rh "^$k=" "$TMP" 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '\r"' || true)
  if [[ -n "$v" ]]; then export "$k=$v"; echo "   ✔ $k"; else echo "   - $k (없음 → 그 기능만 비활성)"; fi
done

echo "▶ 2. 스택 내리기 (DB 데이터 · 이미지는 유지)"
./local-down.sh >/dev/null 2>&1 || true
for s in itad_key twitch_client_secret steam_key gemini_api_key google_client_secret smtp_password; do
  for i in $(seq 12); do                     # 컨테이너가 다 내려가야 secret 을 지울 수 있다
    docker secret rm "$s" >/dev/null 2>&1 && break
    docker secret inspect "$s" >/dev/null 2>&1 || break
    sleep 5
  done
done

echo "▶ 3. 실제 키로 다시 올리기"
./local-up.sh

echo "▶ 4. 바로 수집 (게임 ${LIMIT:-30}개)"
./collect-now.sh

echo
echo "✔ 끝. 원본 키 zip 은 이제 지워도 된다:  rm -f \"$ZIP\""
