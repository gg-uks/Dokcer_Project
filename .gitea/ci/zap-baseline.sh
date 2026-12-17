#!/usr/bin/env bash
# OWASP ZAP baseline 검사 — 떠 있는 겜누리 화면을 거미(spider)로 돌며 응답만 보고(수동 검사) 문제를 찾는다.
#   공격 요청(active scan)은 보내지 않는다: 시연 중인 환경의 DB 에 가짜 데이터가 들어가지 않게.
#   사용: ZAP_TARGET=http://192.168.0.244:8081 REGISTRY=… bash .gitea/ci/zap-baseline.sh
#   결과: zap-report/ (report.html · report.json · report.md). 로그에는 위험도별 개수와 항목 목록을 찍는다.
#   규칙(보고만 / 실패): .gitea/zap/rules.tsv. 읽는 법 · 조이는 법: docs/runbooks/zap.md
set -euo pipefail
: "${ZAP_TARGET:?ZAP_TARGET 이 필요하다 (예: http://192.168.0.244:8081)}"
cd "$(dirname "$0")/../.."
. .gitea/ci/images.sh
out=$PWD/zap-report
rm -rf "$out"; mkdir -p "$out"; cp .gitea/zap/rules.tsv "$out/rules.tsv"
chmod 777 "$out"                         # 컨테이너 안의 zap 사용자(uid 1000)가 보고서를 쓴다

echo "ZAP baseline: $ZAP_TARGET ($ZAP_IMAGE)"
rc=0
# -j: AJAX 거미 (React 화면은 링크가 JS 로 만들어져 일반 거미로는 거의 못 찾는다) · -m 3: 거미 3분
# -I: WARN 만 있으면 실패로 보지 않는다 (FAIL 규칙만 실패) · -c: 규칙 파일
# --cpus: 러너가 Gitea · Harbor 와 같은 VM(4코어)이라 AJAX 거미가 CPU 를 다 쓰지 않게 상한을 둔다 (12/17 CPU 과부하 경보)
docker run --rm --cpus "${ZAP_CPUS:-2}" -v "$out":/zap/wrk:rw "$ZAP_IMAGE" \
  zap-baseline.py -t "$ZAP_TARGET" -c rules.tsv -j -m 3 -I \
  -r report.html -J report.json -w report.md || rc=$?

if [[ -s "$out/report.json" ]]; then
  # 러너 호스트에 python 이 있다고 기대하지 않는다 → ZAP 이미지 안의 python3 로 요약
  # 요약은 summary.txt 에도 남겨 Slack 알림(slack-notify.sh)이 첫 줄을 쓴다
  docker run --rm -i -e PYTHONIOENCODING=utf-8 -v "$out":/zap/wrk:ro --entrypoint python3 "$ZAP_IMAGE" - /zap/wrk/report.json <<'PY' | tee "$out/summary.txt"
import json, sys
from collections import Counter
data = json.load(open(sys.argv[1], encoding="utf-8"))
alerts = [a for site in data.get("site", []) for a in site.get("alerts", [])]
order = ["High", "Medium", "Low", "Informational"]
cnt = Counter(a.get("riskdesc", "").split(" ")[0] for a in alerts)
print("위험도별 항목 수: " + " · ".join(f"{k} {cnt.get(k, 0)}" for k in order))
for a in sorted(alerts, key=lambda a: order.index(a.get("riskdesc", "Informational").split(" ")[0])
                if a.get("riskdesc", "").split(" ")[0] in order else 9):
    print(f"  [{a.get('riskdesc', '')}] {a.get('pluginid')} {a.get('alert')} — {a.get('count', '?')}곳")
PY
  if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    echo "summary=$(head -1 "$out/summary.txt" | sed 's/^위험도별 항목 수: //')" >> "$GITHUB_OUTPUT"
  fi
fi
case "$rc" in
  0) echo "ZAP: FAIL 규칙에 걸린 항목 없음" ;;
  1) echo "ZAP: FAIL 규칙에 걸린 항목이 있다 (위 목록 · zap-report/report.html)"; exit 1 ;;
  *) echo "ZAP 실행 오류 (종료 코드 $rc) — 대상 주소에 닿는지, 이미지를 받았는지 확인"; exit 1 ;;
esac
