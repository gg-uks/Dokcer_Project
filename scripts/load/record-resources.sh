#!/bin/bash
# 부하 테스트 중 컨테이너별 · VM 전체 CPU·메모리를 일정 간격으로 CSV에 기록한다 (WM4-11).
#
# 부하 생성기(Locust)가 있는 PC가 아니라, 서비스가 도는 VM(node0)에서 실행한다.
# Locust 시작 2~3분 전에 켜서 평상시 값도 받고, 시험이 끝나고 몇 분 뒤에 Ctrl+C 로 멈춘다.
#
#   scripts/load/record-resources.sh [출력 접두어]
#   예) scripts/load/record-resources.sh ~/load/run2
#       → ~/load/run2_containers.csv, ~/load/run2_vm.csv
#
# 환경 변수
#   INTERVAL   기록 간격(초). 기본 10. 최소 2 (VM 값을 재는 데 1초 걸린다)
#
# 출력 (epoch 는 이 VM 의 UTC 초. Locust 의 run*_stats_history.csv Timestamp 와 같은 단위다.
#       두 시계가 어긋나면 단계가 어긋나므로 시험 전에 PC 와 이 VM 의 `date +%s` 를 비교한다)
#   *_containers.csv  epoch,name,cpu_pct,mem_usage,mem_pct
#       cpu_pct 는 % 이다 (200% = 2코어). mem_usage 는 "사용량 / 한계", mem_pct 는 한계 대비 %
#   *_vm.csv          epoch,vm_cpu_used_pct,vm_mem_used_mb,vm_mem_total_mb,load1
#   *_state.csv       epoch,name,status,restart_count,oom_killed   (멈춘 컨테이너 포함 전부)
#       restart_count 가 오르면 그 사이에 컨테이너가 죽고 다시 떴다는 뜻이다 (비교표의 OOM·재시작 칸)

set -u

OUT="${1:-$HOME/load/run-$(date +%Y%m%d-%H%M%S)}"
INTERVAL="${INTERVAL:-10}"
[ "$INTERVAL" -ge 2 ] 2>/dev/null || INTERVAL=2

mkdir -p "$(dirname "$OUT")"
echo "epoch,name,cpu_pct,mem_usage,mem_pct" > "${OUT}_containers.csv"
echo "epoch,vm_cpu_used_pct,vm_mem_used_mb,vm_mem_total_mb,load1" > "${OUT}_vm.csv"
echo "epoch,name,status,restart_count,oom_killed" > "${OUT}_state.csv"
echo "기록 시작: ${OUT}_containers.csv, ${OUT}_vm.csv, ${OUT}_state.csv (${INTERVAL}초 간격, 멈추려면 Ctrl+C)"

while true; do
  T=$(date +%s)
  docker stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}},{{.MemPerc}}' \
    | sed "s/^/$T,/" >> "${OUT}_containers.csv"
  docker ps -aq | xargs -r docker inspect -f '{{.Name}},{{.State.Status}},{{.RestartCount}},{{.State.OOMKilled}}' \
    | sed -e 's|^/||' -e "s/^/$T,/" >> "${OUT}_state.csv"
  CPU=$(vmstat 1 2 | tail -1 | awk '{print 100-$15}')
  MEM=$(free -m | awk '/^Mem:/{print $3","$2}')
  LOAD=$(cut -d' ' -f1 /proc/loadavg)
  echo "$T,$CPU,$MEM,$LOAD" >> "${OUT}_vm.csv"
  sleep $((INTERVAL - 1))
done
