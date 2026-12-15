#!/bin/bash
# 컨테이너 자원 한계(limit) 탐색 (WM4-11, docs/load-test-plan.md 시나리오 D).
#
# 한 컨테이너의 메모리 또는 CPU 한계를 단계별로 낮추면서, 같은 부하(Locust) 중에
# "어디서부터 죽거나 느려지는가"를 기록한다. 서비스가 도는 VM(node0)에서 실행한다.
# 한 번에 한 가지(메모리 또는 CPU)만 바꾼다. 둘을 같이 바꾸면 원인을 구분할 수 없다.
#
# 사용
#   scripts/load/find-limits.sh --name price-svc --mem 1024,768,512,384,256 --step-seconds 300
#   scripts/load/find-limits.sh --name price-svc --cpu 2,1,0.5,0.25 --step-seconds 300
#
#   --name 이름        컨테이너 이름에 이 글자가 들어가는 실행 중 컨테이너 (목록을 보여 주고 확인받는다)
#   --mem  MB,MB,...   메모리 한계를 이 순서로 적용 (큰 값 → 작은 값)
#   --cpu  코어,...    CPU 한계(코어 수)를 이 순서로 적용
#   --step-seconds N   단계 길이(초). 기본 300. 맨 앞에 "지금 한계 그대로"의 기준 단계가 하나 더 붙는다
#   --sample-seconds N 기록 간격(초). 기본 10
#   --out 접두어       출력 파일 접두어. 기본 ~/load/limits-날짜시각 → 접두어_limits.csv
#   --allow-stateful   DB·Kafka·ES 등 데이터를 가진 컨테이너도 허용 (기본은 거부, 아래 주의 참고)
#   --no-wait          시작 때 Enter 를 기다리지 않고 바로 시작 (사람이 없을 때. 시각은 epoch 로 남으므로
#                      Locust 를 같은 시간대에 돌리고 있으면 나중에 합칠 수 있다)
#   -y                 확인 질문 생략
#
# 진행 순서
#   1) 이 스크립트를 실행하면 계획을 보여 주고 "yes" 를 묻는다
#   2) PC 에서 Locust 를 시작하고, 시작한 직후 이 터미널에서 Enter 를 누른다 (시각을 맞추려는 것)
#   3) 기준 단계 → 한계를 낮춘 단계들이 자동으로 이어진다. 끝나면 원래 한계로 되돌린다
#   Locust 는 (단계 수 + 1) × 단계 길이 이상 돌려야 한다. 사용자 수는 한 단계만 쓰고 고정한다:
#       LOAD_STAGES=1 LOAD_STAGE_USERS=50 LOAD_STAGE_SECONDS=<전체 초> locust ...
#
# 출력 (epoch 는 이 VM 의 UTC 초 — Locust run*_stats_history.csv 의 Timestamp 와 같은 단위)
#   epoch,container,step,mem_limit_mb,cpu_limit,state,oom_killed,restart_count,cpu_pct,mem_usage
#   step: base(기준) 또는 1,2,3… / mem_limit_mb·cpu_limit 0 = 한계 없음
#   restart_count 가 오르면 그 사이에 컨테이너가 죽고 다시 떴다는 뜻이다 (OOM 등)
#
# 주의
#   - 운영 설정을 실제로 바꾼다. 팀이 정한 시험 시간에, 다른 사람이 쓰지 않을 때 실행한다.
#   - 컨테이너가 한계 아래로 내려가면 죽거나 느려지는 것이 목적이다. 그래서 응답 오류가 난다.
#   - DB·Kafka·ES 같은 데이터 서비스는 OOM 으로 죽으면 복구에 시간이 걸리거나 데이터가 상할 수 있다.
#     기본으로 거부한다. 그 서비스는 별도 시간에, 백업을 확인한 뒤 --allow-stateful 로 한다.
#   - 끝나면(Ctrl+C 포함) 원래 한계로 되돌린다. 원래 "한계 없음"이던 컨테이너는 docker update 로
#     되돌릴 수 없으므로, 마지막에 안내하는 compose 재생성 명령을 직접 실행한다.

set -u

NAME=""
MODE=""
STEPS=""
STEP_SECONDS=300
SAMPLE_SECONDS=10
OUT=""
ALLOW_STATEFUL=0
ASSUME_YES=0
NO_WAIT=0
STATEFUL_RE='mariadb|mongo|kafka|elastic|valkey|redis|zookeeper|connect|monstache'

usage() {
  sed -n '2,40p' "$0" | sed 's/^# \{0,1\}//'
  exit 1
}

while [ $# -gt 0 ]; do
  case "$1" in
    --name) NAME="${2:-}"; shift 2 ;;
    --mem)
      [ -z "$MODE" ] || { echo "--mem 과 --cpu 는 같이 쓸 수 없습니다 (한 번에 한 가지만)"; exit 1; }
      MODE=mem; STEPS="${2:-}"; shift 2 ;;
    --cpu)
      [ -z "$MODE" ] || { echo "--mem 과 --cpu 는 같이 쓸 수 없습니다 (한 번에 한 가지만)"; exit 1; }
      MODE=cpu; STEPS="${2:-}"; shift 2 ;;
    --step-seconds) STEP_SECONDS="${2:-}"; shift 2 ;;
    --sample-seconds) SAMPLE_SECONDS="${2:-}"; shift 2 ;;
    --out) OUT="${2:-}"; shift 2 ;;
    --allow-stateful) ALLOW_STATEFUL=1; shift ;;
    --no-wait) NO_WAIT=1; shift ;;
    -y) ASSUME_YES=1; shift ;;
    *) usage ;;
  esac
done
[ -n "$NAME" ] && [ -n "$MODE" ] && [ -n "$STEPS" ] || usage
[ "$STEP_SECONDS" -ge 30 ] 2>/dev/null || { echo "--step-seconds 는 30 이상"; exit 1; }
[ "$SAMPLE_SECONDS" -ge 2 ] 2>/dev/null || { echo "--sample-seconds 는 2 이상"; exit 1; }

OUT="${OUT:-$HOME/load/limits-$(date +%Y%m%d-%H%M%S)}"
CSV="${OUT}_limits.csv"

# 대상 컨테이너
mapfile -t CONTAINERS < <(docker ps --filter "name=$NAME" --format '{{.Names}}')
[ "${#CONTAINERS[@]}" -gt 0 ] || { echo "'$NAME' 이(가) 들어간 실행 중 컨테이너가 없습니다"; exit 1; }
if [ "$ALLOW_STATEFUL" -ne 1 ]; then
  for c in "${CONTAINERS[@]}"; do
    if echo "$c" | grep -Eiq "$STATEFUL_RE"; then
      echo "거부: $c 는 데이터를 가진 서비스로 보입니다. 정말 필요하면 --allow-stateful (백업 확인 후)"
      exit 1
    fi
  done
fi

IFS=',' read -ra LEVELS <<< "$STEPS"

# 원래 한계 저장 (복구용)
declare -A ORIG_MEM ORIG_SWAP ORIG_CPU
for c in "${CONTAINERS[@]}"; do
  ORIG_MEM[$c]=$(docker inspect -f '{{.HostConfig.Memory}}' "$c")
  ORIG_SWAP[$c]=$(docker inspect -f '{{.HostConfig.MemorySwap}}' "$c")
  ORIG_CPU[$c]=$(docker inspect -f '{{.HostConfig.NanoCpus}}' "$c")
done

total_steps=$(( ${#LEVELS[@]} + 1 ))
echo "== 계획 =="
echo "대상 컨테이너:"
for c in "${CONTAINERS[@]}"; do
  echo "  - $c  (지금 메모리 한계 $((ORIG_MEM[$c] / 1048576))MB, CPU 한계 $(awk "BEGIN{print ${ORIG_CPU[$c]}/1000000000}")코어, 0 = 없음)"
done
echo "바꿀 것: $MODE  단계: 기준(지금 한계) → ${LEVELS[*]}"
echo "단계 길이: ${STEP_SECONDS}초, 전체 약 $(( total_steps * STEP_SECONDS / 60 ))분 (Locust 는 이보다 길게)"
echo "기록 파일: $CSV"
if [ "$ASSUME_YES" -ne 1 ]; then
  read -rp "위 컨테이너의 한계를 실제로 바꿉니다. 계속하려면 yes: " ans
  [ "$ans" = "yes" ] || { echo "중단"; exit 1; }
fi

RESTORED=0
restore() {
  [ "$RESTORED" -eq 0 ] || return
  RESTORED=1
  echo "== 원래 한계로 되돌립니다 =="
  local need_recreate=0
  for c in "${CONTAINERS[@]}"; do
    if [ "${ORIG_MEM[$c]}" -gt 0 ]; then
      docker update --memory "${ORIG_MEM[$c]}" --memory-swap "${ORIG_SWAP[$c]}" "$c" >/dev/null \
        || echo "!! $c 메모리 한계 복구 실패 — 수동 확인"
    elif [ "$MODE" = mem ]; then
      need_recreate=1
    fi
    if [ "${ORIG_CPU[$c]}" -gt 0 ]; then
      docker update --cpus "$(awk "BEGIN{print ${ORIG_CPU[$c]}/1000000000}")" "$c" >/dev/null \
        || echo "!! $c CPU 한계 복구 실패 — 수동 확인"
    elif [ "$MODE" = cpu ]; then
      need_recreate=1
    fi
  done
  if [ "$need_recreate" -eq 1 ]; then
    echo "원래 한계가 없던 컨테이너가 있습니다. docker update 로는 한계를 없앨 수 없으니"
    echo "compose 정의대로 되돌리려면 직접 실행하세요: docker compose up -d --no-deps --force-recreate <서비스>"
  fi
  echo "복구 끝. 기록: $CSV"
}
trap restore EXIT
trap 'exit 130' INT TERM
trap 'exit 129' HUP   # 터미널 접속이 끊겨도 한계를 되돌린다

mkdir -p "$(dirname "$OUT")"
echo "epoch,container,step,mem_limit_mb,cpu_limit,state,oom_killed,restart_count,cpu_pct,mem_usage" > "$CSV"

limits_of() { # 컨테이너 → "메모리MB,CPU코어" (지금 값)
  local m n
  m=$(docker inspect -f '{{.HostConfig.Memory}}' "$1" 2>/dev/null || echo 0)
  n=$(docker inspect -f '{{.HostConfig.NanoCpus}}' "$1" 2>/dev/null || echo 0)
  echo "$((m / 1048576)),$(awk "BEGIN{print $n/1000000000}")"
}

sample() { # 단계 이름
  local c lim st ds
  for c in "${CONTAINERS[@]}"; do
    lim=$(limits_of "$c")
    st=$(docker inspect -f '{{.State.Status}},{{.State.OOMKilled}},{{.RestartCount}}' "$c" 2>/dev/null || echo "missing,,")
    ds=$(docker stats --no-stream --format '{{.CPUPerc}},{{.MemUsage}}' "$c" 2>/dev/null || echo ",")
    echo "$(date +%s),$c,$1,$lim,$st,$ds" >> "$CSV"
  done
}

hold() { # 단계 이름
  local end=$(( $(date +%s) + STEP_SECONDS ))
  while [ "$(date +%s)" -lt "$end" ]; do
    sample "$1"
    sleep "$SAMPLE_SECONDS"
  done
}

apply() { # 값
  local c
  for c in "${CONTAINERS[@]}"; do
    if [ "$MODE" = mem ]; then
      docker update --memory "${1}m" --memory-swap "${1}m" "$c" >/dev/null \
        || echo "!! $c 메모리 한계 변경 실패 (${1}m)" >&2
    else
      docker update --cpus "$1" "$c" >/dev/null \
        || echo "!! $c CPU 한계 변경 실패 ($1)" >&2
    fi
  done
}

if [ "$NO_WAIT" -ne 1 ]; then
  echo "Locust 를 시작한 직후 Enter 를 누르세요 (기록 시각을 부하와 맞추기 위함)."
  read -r _
fi
echo "[$(date +%T)] 기준 단계 시작"
hold base
i=0
for v in "${LEVELS[@]}"; do
  i=$((i + 1))
  echo "[$(date +%T)] 단계 $i: $MODE=$v"
  apply "$v"
  hold "$i"
done
echo "[$(date +%T)] 모든 단계 끝"
