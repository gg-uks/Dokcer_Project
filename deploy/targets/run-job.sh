#!/usr/bin/env bash
# Host scheduler: no Docker socket mounted into a general-purpose container.
set -euo pipefail
cd "$(dirname "$0")"
mode="${1:?compose|swarm}"
job="${2:?service}"
case "$job" in collector-*|backend-alerts|backup|connect-apply) ;; *) exit 2;; esac
install -d -m 0700 /run/lock/gamenuri
exec 9>"/run/lock/gamenuri/$job.lock"
flock -n 9 || exit 0
case "$mode" in
  # -T · </dev/null: 터미널을 붙이지 않는다. 손으로 `… | tail` 처럼 돌리면 compose 가 터미널을 잡으려다
  # 일시정지(T, SIGTTIN/SIGTTOU)돼 컨테이너가 끝나도 돌아오지 않았다 — Ctrl+C · kill 도 안 먹고 kill -9 만 됨
  # (12/16 node0-backup.sh). cron 에는 터미널이 없어 원래 괜찮았다. 여기서 부르는 job 은 모두 비대화형
  compose) docker compose --project-name gamenuri-compose --env-file ../.env.compose -f compose.generated.yml run -T --rm --no-deps "$job" </dev/null ;;
  swarm)
    service="gamenuri_$job"
    # One scheduler host; scale from zero and identify only newly created tasks.
    [[ "$(docker service inspect "$service" --format '{{.Spec.Mode.Replicated.Replicas}}')" == 0 ]] || exit 0
    before=$(docker service ps -q --no-trunc "$service")
    docker service scale --detach=true "$service=1" >/dev/null
    trap 'docker service scale --detach=true "$service=0" >/dev/null || true' EXIT
    for ((i=0;i<720;i++)); do
      for task in $(docker service ps -q --no-trunc "$service"); do
        grep -Fxq "$task" <<< "$before" && continue
        state=$(docker inspect --type task --format '{{.Status.State}}' "$task")
        case "$state" in complete) exit 0;; failed|rejected|orphaned) docker service logs --tail 30 "$service" >&2 || true; exit 1;; esac
      done
      sleep 5
    done
    echo "job timeout: $service" >&2; exit 1 ;;
  *) exit 2;;
esac
