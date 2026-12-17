"""Swarm 에서 컨테이너(task)가 멈추는 순간을 1초 안에 안다 — docker_events.py 의 Swarm 판.

Single 은 Docker 이벤트(die)를 읽는다. Swarm 은 한 노드의 이벤트로는 그 노드 컨테이너만 보여
9대를 다 보려면 노드마다 에이전트가 필요하다. 대신 manager 에게 "task 가 어떻게 됐나"를
1초마다 묻는다 (클러스터 전체가 한 번에 온다).
죽은 task 는 State=failed 로 바뀌고 종료 코드 · 이유(Err)가 같이 온다.

  GET /services?status=true  → 서비스 이름 · 실행 중 개수(Running) / 있어야 할 개수(Desired)
  GET /tasks                 → 새로 failed · rejected · complete 가 된 task = 멈춤
  개수 0              → scale …=0 으로 내린 서비스도 멈춤 (task 는 shutdown 이라 위에 안 잡힘)
  Running >= Desired 가 되면 복구

멈춤 · 복구는 docker_events.handle() 로 넘긴다. 그래서 Slack · 장애 기록 · 관제 화면 ·
중복 경보 막기가 Single 과 똑같이 동작한다.
읽기 전용 프록시(socket-proxy)만 거치고 쓰기(재시작)는 하지 않는다.
정해진 때 돌고 끝나는 작업(수집기 · backup …)은 끝나서 멈추는 게 정상이라 보지 않는다.
"""

import asyncio
import json
import re
import time
from datetime import datetime

import httpx

from ai_monitor import docker_events
from ai_monitor.config import get_settings

POLL_SEC = 1.0
FRESH_SEC = 120  # 이 시간보다 오래된 failed 는 지난 기록 (시작 직후 · 재연결 뒤 옛 알림 방지)
DOWN_STATES = {
    "failed",
    "rejected",
    "complete",
}  # complete = 계속 떠 있어야 하는 서비스가 스스로 끝남
stats = {"swarm_polls": 0, "swarm_down": 0, "swarm_reconnects": 0}


def enabled() -> bool:
    s = get_settings()
    return s.swarm_events and s.docker_events and s.docker_host.startswith("tcp://")


def _epoch(ts: str) -> float:
    """'2026-12-16T04:25:04.317855891Z' (소수 9자리) → epoch. 못 읽으면 0."""
    try:
        cut = re.sub(r"(\.\d{6})\d*", r"\1", ts).replace("Z", "+00:00")
        return datetime.fromisoformat(cut).timestamp()
    except ValueError:
        return 0.0


def service_names(services: list[dict], stack: str) -> dict[str, dict]:
    """/services?status=true → {서비스 ID: {"name": 짧은 이름, "running": n, "desired": n}}."""
    prefix = stack + "_"
    out: dict[str, dict] = {}
    for sv in services:
        name = (sv.get("Spec") or {}).get("Name", "")
        status = sv.get("ServiceStatus") or {}
        out[sv.get("ID", "")] = {
            "name": name.removeprefix(prefix),
            "running": status.get("RunningTasks", 0),
            "desired": status.get("DesiredTasks", 0),
        }
    return out


def task_events(
    tasks: list[dict],
    names: dict[str, dict],
    seen: set[str],
    now: float,
    *,
    baseline: bool = False,
) -> list[tuple[str, str, dict]]:
    """새로 멈춘 task → docker_events.handle 에 줄 (종류, 서비스, 속성).

    seen 은 이미 본 task ID (여기서 채운다).
    baseline=True 면 지금 있는 것을 본 걸로만 치고 알리지 않는다.
    """
    out: list[tuple[str, str, dict]] = []
    for t in tasks:
        st = (t.get("Status") or {}).get("State", "")
        tid = t.get("ID", "")
        if st not in DOWN_STATES or tid in seen:
            continue
        seen.add(tid)
        svc = (names.get(t.get("ServiceID", "")) or {}).get("name", "")
        if baseline or not svc or re.search(docker_events.JOB_RX, svc):
            continue
        status = t["Status"]
        if now - _epoch(status.get("Timestamp", "")) > FRESH_SEC:
            continue
        code = (status.get("ContainerStatus") or {}).get("ExitCode", "?")
        attrs = {"exitCode": str(code), "name": f"{svc}.{t.get('Slot', '?')}"}
        if "OOM" in (status.get("Err") or "").upper():
            out.append(("oom", svc, attrs))
        out.append(("die", svc, attrs))
    return out


normal_desired: dict[str, int] = {}  # 서비스 → 마지막으로 본 정상 개수 (0 에서 되돌릴 값)


def scaled_to_zero(names: dict[str, dict], last: dict[str, int], *, baseline: bool) -> list[str]:
    """개수가 0 으로 줄어든 서비스 (docker service scale …=0).

    사람이 내린 것이라 task 는 failed 가 아니라 shutdown 으로 끝나 task 감시에 안 잡힌다.
    계속 떠 있어야 하는 서비스가 직전까지 1개 이상이었다가 0 이 되면 멈춤으로 본다.
    정해진 때 돌고 끝나는 작업(JOB_RX)은 0 이 정상이라 뺀다.
    baseline=True(시작 직후)는 지금 값을 기억만 한다 — 이미 0 이던 서비스는 Prometheus 가 맡는다.
    """
    out: list[str] = []
    for v in names.values():
        name, desired = v["name"], v["desired"]
        if not name or re.search(docker_events.JOB_RX, name):
            continue
        if desired == 0 and last.get(name, 0) > 0 and not baseline:
            out.append(name)
        if desired > 0:
            normal_desired[name] = desired
        last[name] = desired
    return out


def recovered(names: dict[str, dict]) -> list[str]:
    """멈춤으로 알린(또는 알리는 중인) 서비스 중 다시 개수가 채워진 것."""
    wait = set(docker_events.down) | set(docker_events._pending)  # noqa: SLF001
    return [
        v["name"]
        for v in names.values()
        if v["name"] in wait and v["desired"] > 0 and v["running"] >= v["desired"]
    ]


async def tick(
    client: httpx.AsyncClient,
    seen: set[str],
    *,
    baseline: bool,
    last: dict[str, int] | None = None,
) -> None:
    stack = get_settings().action_stack
    r = await client.get("/services", params={"status": "true"})
    r.raise_for_status()
    names = service_names(r.json(), stack)
    r = await client.get("/tasks")
    r.raise_for_status()
    stats["swarm_polls"] += 1
    for kind, svc, attrs in task_events(r.json(), names, seen, time.time(), baseline=baseline):
        if kind == "die":
            stats["swarm_down"] += 1
        await docker_events.handle(kind, svc, attrs)
    for svc in scaled_to_zero(names, last if last is not None else {}, baseline=baseline):
        stats["swarm_down"] += 1
        await docker_events.handle("die", svc, {"exitCode": "-", "name": svc, "scaled": "1"})
    for svc in recovered(names):
        await docker_events.handle("start", svc, {})


async def loop() -> None:
    if not enabled():
        return
    base = "http://" + get_settings().docker_host.removeprefix("tcp://")
    delay = 1.0
    seen: set[str] = set()
    last: dict[str, int] = {}  # 서비스 → 직전 desired 개수 (0 으로 줄었는지 보려고)
    baseline = True
    while True:
        try:
            async with httpx.AsyncClient(base_url=base, timeout=httpx.Timeout(10.0)) as client:
                while True:
                    await tick(client, seen, baseline=baseline, last=last)
                    if baseline:
                        print(f"[swarm_events] 연결됨 · 지난 task {len(seen)}개는 기록으로만")
                        baseline = False
                    delay = 1.0
                    await asyncio.sleep(POLL_SEC)
        except asyncio.CancelledError:
            raise
        except (httpx.HTTPError, json.JSONDecodeError, KeyError) as e:
            stats["swarm_reconnects"] += 1
            print(f"[swarm_events] 끊김 {type(e).__name__}: {e} → {delay:.0f}초 뒤 다시")
        await asyncio.sleep(delay)
        delay = min(delay * 2, 30.0)
