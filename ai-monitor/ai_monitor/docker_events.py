"""Docker 이벤트로 컨테이너 멈춤 · 다시 시작을 바로 안다 (Single: ACTION_MODE=compose 일 때만).

Prometheus(cAdvisor)는 '안 보인 지 N초'를 기다려야 해서 경보까지 1분 가까이 걸린다.
Docker 는 컨테이너가 멈추는 순간 die 이벤트를 준다 → 관제 화면 1~2초, Slack 수 초.

  kill  → 관제 화면에 바로 '멈추는 중' (종료 신호를 보낸 순간 · Slack 은 아직 안 보냄)
  die   → GRACE_SEC 안에 같은 서비스의 start 가 없으면 '멈춤' (docker restart · 재시작 정책은 무시)
  oom   → 뒤따르는 die 의 사유를 '메모리 부족'으로
  start → '멈춤'이었으면 복구

socket-proxy 가 GET /events 를 허용한다 (읽기 전용). 이 compose 프로젝트 컨테이너만 본다.
연결이 끊기면 1 → 2 → 4 … 30초 간격으로 다시 붙는다 (ai-monitor 는 계속 돈다).
"""

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable

import httpx

from ai_monitor.config import get_settings

GRACE_SEC = 1.0  # die 뒤 이 시간 안에 start 가 오면 재시작으로 보고 알리지 않는다
HANDLED_SEC = (
    1800  # 이 시간 안에 이벤트로 알린 서비스는 Prometheus 경보(ServiceDownSingle)를 다시 안 보냄
)

# 정해진 때만 돌고 끝나는 작업 (compose run --rm · swarm 0→1→0). 끝나서 멈추는 게 정상이라
# die 를 '멈춤'으로 알리지 않는다. 실패 · 미실행은 JobMissed · RawTopicNoData 경보가 맡는다
JOB_RX = r"^(collector|backup$|connect-apply$|backend-alerts$)"

stopping: dict[str, float] = {}  # 서비스 → 종료 신호를 받은 시각 (아직 안 멈춤)
down: dict[
    str, dict
] = {}  # 서비스 → {"at": 멈춘 시각, "exit": 종료 코드, "oom": bool, "name": 컨테이너}
stats = {"docker_events": 0, "docker_down": 0, "docker_up": 0, "docker_reconnects": 0}
_recent: dict[str, float] = {}  # 서비스 → 마지막으로 '멈춤'을 알린 시각
_oom: dict[str, float] = {}
_pending: dict[str, asyncio.Task] = {}
_handlers: dict[str, Callable[[str, dict], Awaitable[None]]] = {}


def on(kind: str, fn: Callable[[str, dict], Awaitable[None]]) -> None:
    """kind: 'down' · 'up'."""
    _handlers[kind] = fn


def enabled() -> bool:
    s = get_settings()
    return s.docker_events and s.action_mode == "compose" and s.docker_host.startswith("tcp://")


def handled(service: str) -> bool:
    """이 서비스의 멈춤을 Docker 이벤트로 이미 알렸나 (Prometheus 경보 중복 방지)."""
    if not service:
        return False
    now = time.time()
    # Prometheus 라벨은 service=event, Docker · Swarm 이벤트는 event-svc → 같은 서비스로 본다
    return any(now - _recent.get(k, 0) < HANDLED_SEC for k in (service, f"{service}-svc"))


def parse(line: str, project: str) -> tuple[str, str, dict] | None:
    """이벤트 한 줄 → (die · start · oom, 서비스, 속성). 이 프로젝트 컨테이너가 아니면 None."""
    try:
        ev = json.loads(line)
    except ValueError:
        return None
    if not isinstance(ev, dict) or ev.get("Type") != "container":
        return None
    kind = ev.get("Action") or ev.get("status", "")
    attrs = (ev.get("Actor") or {}).get("Attributes") or {}
    if kind not in ("kill", "die", "start", "oom"):
        return None
    if attrs.get("com.docker.compose.project") != project:
        return None
    svc = attrs.get("com.docker.compose.service", "")
    if not svc or re.search(JOB_RX, svc):
        return None
    return kind, svc, attrs


async def _call(kind: str, svc: str, info: dict) -> None:
    if fn := _handlers.get(kind):
        try:
            await fn(svc, info)
        except Exception as e:  # noqa: BLE001 — 알림 실패가 이벤트 읽기를 멈추지 않게
            print(f"[docker_events] {kind} 처리 실패 {svc}: {type(e).__name__}: {e}")


async def _confirm_down(svc: str, attrs: dict) -> None:
    await asyncio.sleep(GRACE_SEC)
    _pending.pop(svc, None)
    if svc in down:
        return
    now = time.time()
    down[svc] = {
        "at": now - GRACE_SEC,
        "exit": attrs.get("exitCode", "?"),
        "oom": now - _oom.pop(svc, 0) < 30,
        "name": attrs.get("name", svc),
        "scaled": attrs.get("scaled") == "1",  # 개수를 0 으로 내려서 멈춤 (장애가 아닐 수도 있음)
    }
    _recent[svc] = now
    stats["docker_down"] += 1
    await _call("down", svc, down[svc])


async def handle(kind: str, svc: str, attrs: dict) -> None:
    stats["docker_events"] += 1
    if kind == "kill":
        stopping.setdefault(svc, time.time())
    elif kind == "oom":
        _oom[svc] = time.time()
    elif kind == "die":
        stopping.pop(svc, None)
        if svc not in down and svc not in _pending:
            _pending[svc] = asyncio.create_task(_confirm_down(svc, attrs))
    elif kind == "start":
        stopping.pop(svc, None)
        if task := _pending.pop(svc, None):
            task.cancel()  # 재시작(die → start)은 알리지 않는다
        if info := down.pop(svc, None):
            stats["docker_up"] += 1
            await _call("up", svc, info)


async def loop() -> None:
    if not enabled():
        return
    s = get_settings()
    project = s.action_compose_project
    base = "http://" + s.docker_host.removeprefix("tcp://")
    filters = {
        "type": ["container"],
        "event": ["kill", "die", "start", "oom"],
        "label": [f"com.docker.compose.project={project}"],
    }
    delay = 1.0
    while True:
        try:
            timeout = httpx.Timeout(10.0, read=None)  # 이벤트는 언제 올지 모른다 → 읽기는 무제한
            async with httpx.AsyncClient(base_url=base, timeout=timeout) as client:
                params = {"filters": json.dumps(filters)}
                async with client.stream("GET", "/events", params=params) as r:
                    r.raise_for_status()
                    print(f"[docker_events] 연결됨 · 프로젝트 {project}")
                    delay = 1.0
                    async for line in r.aiter_lines():
                        if parsed := parse(line, project):
                            await handle(*parsed)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            stats["docker_reconnects"] += 1
            print(f"[docker_events] 끊김 {type(e).__name__}: {e} → {delay:.0f}초 뒤 다시")
        await asyncio.sleep(delay)
        delay = min(delay * 2, 30.0)
