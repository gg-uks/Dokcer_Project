"""관제상황판 '배포' 탭 — 롤링 업데이트와 롤백이 지금 어디까지 왔는지, 최근에 어땠는지.

읽기 전용 프록시(socket-proxy)가 이미 허용한 요청만 쓴다 (새 권한 없음):
  GET /services?status=true  → 서비스마다 UpdateStatus(진행 상태) · 지금/이전 이미지 · 업데이트 방식
  GET /tasks                 → 어떤 버전의 컨테이너가 몇 개 떠 있는지 (새 버전 n개 · 옛 버전 m개)

UpdateStatus.State 는 Docker 가 정한 값이다:
  updating → completed            정상: 새 버전으로 하나씩(또는 먼저 띄우고) 바꾼 뒤 끝남
  updating → rollback_started → rollback_completed
                                  새 버전이 건강 확인에 실패해서 이전 버전으로 되돌림
  paused / rollback_paused        실패해서 멈춤 (failure_action 이 pause 일 때)
Single(Compose)에는 롤링 업데이트가 없다 (컨테이너를 다시 만든다).
"""

import re
import time

import httpx

from ai_monitor import noc_more
from ai_monitor.config import get_settings
from ai_monitor.swarm_events import _epoch

TTL = 10
STATE_KO = {
    "updating": "새 버전으로 바꾸는 중",
    "completed": "업데이트 완료",
    "rollback_started": "문제가 생겨 이전 버전으로 되돌리는 중",
    "rollback_completed": "이전 버전으로 되돌림 (롤백 완료)",
    "paused": "멈춤 (새 버전이 건강 확인에 실패)",
    "rollback_paused": "롤백도 멈춤 (직접 확인 필요)",
}
ACTIVE = {"updating", "rollback_started"}
BAD = {"rollback_started", "rollback_completed", "paused", "rollback_paused"}
_cache: dict = {"at": 0.0, "data": None}


def image_of(spec: dict | None) -> str:
    return (((spec or {}).get("TaskTemplate") or {}).get("ContainerSpec") or {}).get("Image", "")


def task_image(task: dict) -> str:
    """task 는 서비스와 달리 Spec.ContainerSpec 에 이미지가 있다 (TaskTemplate 없음)."""
    return ((task.get("Spec") or {}).get("ContainerSpec") or {}).get("Image", "")


STARTING = {"new", "pending", "assigned", "accepted", "preparing", "ready", "starting"}
RECENT_SEC = 120  # 꺼진 지 이 시간 안의 옛 컨테이너까지 그림에 남긴다
SHOW_SEC = 600  # 업데이트가 끝난 지 이 시간 안이면 그림을 계속 보여 준다


def phase(task: dict) -> str:
    """task → 칸 모양: starting(시작 중) · running · stopping(끄는 중) · stopped · failed."""
    st = (task.get("Status") or {}).get("State", "")
    if st in ("failed", "rejected"):
        return "failed"
    if st in ("shutdown", "complete", "orphaned", "remove"):
        return "stopped"
    if task.get("DesiredState") != "running":
        return "stopping"
    return "running" if st == "running" else "starting"


def node_label(node_id: str) -> str:
    return noc_more.NODE_NAMES.get(node_id) or (f"노드 {node_id[:6]}" if node_id else "-")


def slots_of(tasks: list[dict], cur_img: str, now: float) -> list[dict]:
    """한 서비스의 task → 복제본 칸(슬롯)별로 어떤 버전이 어느 노드에서 어떤 상태인지."""
    out = []
    for t in tasks:
        ph = phase(t)
        ts = _epoch((t.get("Status") or {}).get("Timestamp", ""))
        if ph in ("stopped", "stopping", "failed") and ts and now - ts > RECENT_SEC:
            continue  # 오래전에 꺼진 옛 task 는 그림에서 뺀다
        if ph in ("stopped", "stopping", "failed") and not ts:
            continue
        img = task_image(t)
        out.append(
            {
                "slot": t.get("Slot") or 0,
                "node": node_label(t.get("NodeID", "")),
                "ver": version(img),
                "gen": "new" if img.split("@")[0] == cur_img.split("@")[0] else "old",
                "phase": ph,
                "err": (t.get("Status") or {}).get("Err", "") if ph == "failed" else "",
                "ts": _epoch(t.get("CreatedAt", "")),
            }
        )
    return sorted(out, key=lambda x: (x["slot"], x["ts"]))


def version(image: str) -> str:
    """harbor…/gamenuri/ai-monitor:1.1.1@sha256:… → 1.1.1 (태그가 없으면 앞 12자)."""
    ref = image.split("@")[0]
    m = re.search(r":([^:/]+)$", ref)
    if m:
        return m.group(1)
    return image.split("@")[-1][:19] if "@" in image else ref


def _ns(v: int | float | None) -> float | None:
    return round(v / 1e9, 1) if isinstance(v, int | float) and v else None


def from_api(services: list[dict], tasks: list[dict], stack: str, now: float) -> dict:
    """/services · /tasks 응답 → 서비스별 업데이트 상태 + 최근 배포 기록."""
    prefix = stack + "_"
    by_svc: dict[str, list[dict]] = {}
    for t in tasks:
        by_svc.setdefault(t.get("ServiceID", ""), []).append(t)
    out: list[dict] = []
    for sv in services:
        spec = sv.get("Spec") or {}
        mode = spec.get("Mode") or {}
        if "Replicated" not in mode and "Global" not in mode:  # 정해진 때 도는 작업은 제외
            continue
        us = sv.get("UpdateStatus") or {}
        cur_img = image_of(spec)
        prev_img = image_of(sv.get("PreviousSpec"))
        cfg = spec.get("UpdateConfig") or {}
        st = sv.get("ServiceStatus") or {}
        run_tasks = [
            t for t in by_svc.get(sv.get("ID", ""), []) if t.get("DesiredState") == "running"
        ]
        new = [t for t in run_tasks if task_image(t).split("@")[0] == cur_img.split("@")[0]]
        started, done = _epoch(us.get("StartedAt", "")), _epoch(us.get("CompletedAt", ""))
        state = us.get("State", "")
        last = done or started
        recent = state in ACTIVE or state.endswith("paused") or (last and now - last < SHOW_SEC)
        slots = slots_of(by_svc.get(sv.get("ID", ""), []), cur_img, now) if recent else []
        out.append(
            {
                "name": spec.get("Name", "").removeprefix(prefix),
                "state": state,
                "state_ko": STATE_KO.get(state, "업데이트 기록 없음"),
                "message": us.get("Message", ""),
                "now": version(cur_img),
                "prev": version(prev_img) if prev_img else "",
                "running": st.get("RunningTasks", 0),
                "desired": st.get("DesiredTasks", 0),
                "new_running": sum(
                    1 for t in new if (t.get("Status") or {}).get("State") == "running"
                ),
                "new_starting": sum(
                    1 for t in new if (t.get("Status") or {}).get("State") != "running"
                ),
                "old_running": len(run_tasks) - len(new),
                "parallelism": cfg.get("Parallelism"),
                "order": cfg.get("Order", ""),
                "failure_action": cfg.get("FailureAction", ""),
                "delay": _ns(cfg.get("Delay")),
                "slots": slots,
                "started": started or None,
                "ended": done or None,
                "took": round(done - started) if started and done and done >= started else None,
                "ago": round(now - (done or started)) if (done or started) else None,
            }
        )
    out.sort(key=lambda x: (x["state"] not in ACTIVE, x["state"] not in BAD, -(x["started"] or 0)))
    recent = sorted((x for x in out if x["state"]), key=lambda x: -(x["started"] or 0))[:15]
    return {
        "mode": "swarm",
        "note": "",
        "active": [x for x in out if x["state"] in ACTIVE],
        "services": out,
        "recent": recent,
    }


async def rollout() -> dict:
    """/noc/rollout — 10초 캐시."""
    if _cache["data"] is not None and time.time() - _cache["at"] < TTL:
        return _cache["data"]
    s = get_settings()
    data: dict
    if not (s.docker_host.startswith("tcp://") and s.swarm_events):
        data = {
            "mode": "none",
            "note": "롤링 업데이트는 Swarm 에만 있습니다 (Single 은 컨테이너를 다시 만듭니다)",
            "active": [],
            "services": [],
            "recent": [],
        }
    else:
        base = "http://" + s.docker_host.removeprefix("tcp://")
        try:
            async with httpx.AsyncClient(base_url=base, timeout=httpx.Timeout(8.0)) as client:
                r1 = await client.get("/services", params={"status": "true"})
                r1.raise_for_status()
                r2 = await client.get("/tasks")
                r2.raise_for_status()
            data = from_api(r1.json(), r2.json(), s.action_stack, time.time())
        except (httpx.HTTPError, ValueError) as e:
            data = {
                "mode": "error",
                "note": f"Docker 에 물어보지 못했습니다 ({type(e).__name__})",
                "active": [],
                "services": [],
                "recent": [],
            }
    _cache.update(at=time.time(), data=data)
    return data
