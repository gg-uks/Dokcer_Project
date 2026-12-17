#!/bin/bash
# 부하 테스트 시작 전에 서버 환경을 한 번 기록한다 (WM4-11, 싱글·스웜 비교표 1장 조건표용).
# 서비스가 도는 VM 에서 실행한다. 읽기만 하고 아무것도 바꾸지 않는다.
#
#   scripts/load/collect-env.sh [출력 접두어]
#   예) scripts/load/collect-env.sh ~/load/night
#       → ~/load/night_env.txt (VM 사양) , ~/load/night_env_containers.csv (컨테이너별 이미지 · 한계)
#
# 컨테이너의 환경 변수는 키·비밀번호가 들어 있을 수 있어서 읽지 않는다 (이미지 이름과 한계만).

set -u

OUT="${1:-$HOME/load/env-$(date +%Y%m%d-%H%M%S)}"
mkdir -p "$(dirname "$OUT")"

{
  echo "기록 시각: $(date '+%F %T %Z') (epoch $(date +%s))"
  echo "호스트: $(hostname)"
  echo "OS: $(. /etc/os-release 2>/dev/null && echo "$PRETTY_NAME")"
  echo "CPU 코어 수: $(nproc)"
  echo "CPU 모델: $(awk -F: '/model name/{print $2; exit}' /proc/cpuinfo | sed 's/^ *//')"
  echo "메모리 전체(MB): $(free -m | awk '/^Mem:/{print $2}')"
  echo "디스크(루트): $(df -h / | awk 'NR==2{print $2" 중 "$3" 사용"}')"
  echo "Docker: $(docker version --format '{{.Server.Version}}' 2>/dev/null)"
  echo "실행 중 컨테이너 수: $(docker ps -q | wc -l)"
  echo "VM 시간 동기(NTP): $(timedatectl show -p NTPSynchronized --value 2>/dev/null || echo 확인 못 함)"
} > "${OUT}_env.txt"

echo "name,image,mem_limit_mb,cpu_limit_cores,restart_policy" > "${OUT}_env_containers.csv"
docker ps -q | xargs -r docker inspect \
  -f '{{.Name}},{{.Config.Image}},{{.HostConfig.Memory}},{{.HostConfig.NanoCpus}},{{.HostConfig.RestartPolicy.Name}}' \
  | sed 's|^/||' \
  | awk -F, '{printf "%s,%s,%d,%s,%s\n", $1, $2, $3/1048576, ($4==0?0:$4/1000000000), $5}' \
  >> "${OUT}_env_containers.csv"

cat "${OUT}_env.txt"
echo "--- 컨테이너 ${OUT}_env_containers.csv (mem_limit_mb, cpu_limit_cores 0 = 한계 없음) ---"
column -s, -t "${OUT}_env_containers.csv" 2>/dev/null || cat "${OUT}_env_containers.csv"
