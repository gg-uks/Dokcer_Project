"""Slack 버튼으로 실행할 수 있는 조치.

여기 정의된 조치만, 허용된 대상에만 실행한다. AI 가 만든 명령 문자열은 절대 실행하지 않는다.
AI 는 아래 목록 중에서 (조치, 대상)을 고르기만 하고, 실행 직전에 다시 검사한다.

  ACTION_MODE=off      조치 기능 끔 (기본값 — 운영 stack 은 그대로)
  ACTION_MODE=compose  개발 compose: 같은 프로젝트의 컨테이너만 재시작
  ACTION_MODE=swarm    운영 Swarm: 서비스 강제 재배포 · 개수 +1 (manager 노드에서만 동작)
디스크 정리는 dangling 이미지 · 빌드 캐시만 지운다 (쓰는 이미지 · 볼륨 · 데이터는 그대로).
삭제 · 초기화 · DB 재시작 같은 위험한 조치는 넣지 않는다 (CLAUDE.md 규칙 6).
"""

import asyncio
import logging
import re
from dataclasses import dataclass

import httpx

from ai_monitor.config import get_settings

log = logging.getLogger("ai_monitor.actions")

# 조치 이름 → 화면에 보일 설명
CATALOG: dict[str, str] = {
    "restart": "재시작",
    "scale_up": "개수 1개 늘리기",
    "connect_restart": "Kafka Connect 실패 작업 재시작",
    "disk_cleanup": "디스크 정리 (안 쓰는 이미지 조각 · 빌드 캐시만)",
}
CONNECTOR_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
stats = {"actions_run": 0, "actions_fail": 0, "actions_denied": 0}


@dataclass(frozen=True)
class Proposal:
    action: str
    target: str

    @property
    def value(self) -> str:
        return f"{self.action}:{self.target}"

    @property
    def label(self) -> str:
        name = CATALOG.get(self.action, self.action)
        if self.action == "restart" and get_settings().action_mode == "swarm":
            name = (
                "재실행"  # Swarm: 0개로 꺼졌으면 다시 켜고, 떠 있으면 새로 교체 (Single 은 재시작)
            )
        return f"{self.target} {name}"


def parse(value: str) -> Proposal | None:
    action, _, target = value.partition(":")
    return Proposal(action, target) if action and target else None


def _split(csv: str) -> list[str]:
    return [x.strip() for x in csv.split(",") if x.strip()]


def services() -> set[str]:
    return set(_split(get_settings().action_services))


def available() -> list[str]:
    """지금 모드에서 쓸 수 있는 조치."""
    mode = get_settings().action_mode
    if mode == "swarm":
        return ["restart", "scale_up", "connect_restart", "disk_cleanup"]
    if mode == "compose":
        # compose 는 개수 조절을 API 로 못 한다
        return ["restart", "connect_restart", "disk_cleanup"]
    return []


def normalize(target: str) -> str:
    """라벨 값('price' · 'gamenuri_price-svc')을 허용 목록의 서비스 이름으로 맞춘다."""
    s = get_settings()
    t = target.strip()
    prefix = f"{s.action_stack}_"
    if t.startswith(prefix):
        t = t[len(prefix) :]
    allowed = services()
    if t not in allowed and f"{t}-svc" in allowed:
        t = f"{t}-svc"
    return aliases().get(t, t)


def aliases() -> dict[str, str]:
    """ACTION_ALIASES 'user-svc=api,game-svc=api' → 실제로 재시작할 서비스 이름."""
    out = {}
    for pair in _split(get_settings().action_aliases):
        k, _, v = pair.partition("=")
        if k.strip() and v.strip():
            out[k.strip()] = v.strip()
    return out


def validate(p: Proposal) -> bool:
    if p.action not in available():
        return False
    if p.action == "connect_restart":
        return bool(CONNECTOR_RE.match(p.target))
    if p.action == "disk_cleanup":
        # Docker 소켓이 닿는 노드(ai-monitor 가 도는 노드)만 정리할 수 있다
        return p.target == get_settings().action_local_node
    return p.target in services()


def catalog_text() -> str:
    """AI 프롬프트에 넣을 '고를 수 있는 조치' 설명."""
    acts = available()
    if not acts:
        return "없음 — remediations 는 빈 배열로 둔다"
    lines = [f"- {a}: {CATALOG[a]}" for a in acts]
    lines.append(f"  restart · scale_up 의 target 은 다음 중 하나: {', '.join(sorted(services()))}")
    if "connect_restart" in acts:
        lines.append("  connect_restart 의 target 은 경보 라벨의 connector 값")
    return "\n".join(lines)


def from_alert(labels: dict[str, str]) -> list[Proposal]:
    """경보 규칙(deploy/config/prometheus/rules)별 기본 조치.

    규칙 파일은 고치지 않고 라벨만 읽는다.
    """
    out: list[Proposal] = []
    # 1) 서비스를 가리키는 라벨 → 재시작
    svc = (
        labels.get("container_label_com_docker_swarm_service_name")
        or labels.get("service")  # backend 규칙: service=price → price-svc
        or labels.get("name")  # KafkaServiceNotActive: name=kafka-connect
    )
    if svc:
        out.append(Proposal("restart", normalize(svc)))
    # 2) Connect 작업 실패 → 실패한 작업만 재시작
    if labels.get("connector"):
        out.append(Proposal("connect_restart", labels["connector"]))
    # 3) Consumer 밀림 → 그 그룹을 읽는 쪽 재시작 (connect-* = Kafka Connect, refiner = 정제)
    group = labels.get("consumergroup", "")
    if group.startswith("connect-"):
        out.append(Proposal("connect_restart", group.removeprefix("connect-")))
        out.append(Proposal("restart", "kafka-connect"))
    elif group == "refiner":
        out.append(Proposal("restart", "refiner"))
    return out


def propose(labels: dict[str, str], ai: dict | None) -> list[Proposal]:
    """AI 추천 + 경보 라벨에서 바로 나오는 기본 조치. 검사를 통과한 것만, 최대 5개."""
    out: list[Proposal] = []
    for r in (ai or {}).get("remediations") or []:
        if isinstance(r, dict):
            action = str(r.get("action", ""))
            target = str(r.get("target", ""))
            if action != "connect_restart":
                target = normalize(target)
            out.append(Proposal(action, target))
    # AI 가 없어도(키 없음 · 쿨다운 · 실패) 경보 종류 · 라벨로 기본 버튼은 띄운다
    out += from_alert(labels)
    unique: list[Proposal] = []
    for p in out:
        if validate(p) and p not in unique:
            unique.append(p)
    return unique[:5]


# ── 실행 ─────────────────────────────────────────────────────────────


def _docker():  # noqa: ANN202 — docker 패키지는 조치를 켤 때만 필요
    import docker

    return docker.from_env()


def _compose_restart(svc: str) -> str:
    s = get_settings()
    labels = [f"com.docker.compose.project={s.action_compose_project}"]
    labels.append(f"com.docker.compose.service={svc}")
    # 꺼진(exited) 컨테이너도 찾아야 '죽어서 응답 없음'을 살릴 수 있다
    found = _docker().containers.list(all=True, filters={"label": labels})
    if not found:
        return f"{svc}: 이 프로젝트에 그 서비스 컨테이너가 없음 (프로필이 꺼져 있을 수 있음)"
    started = [c for c in found if c.status != "running"]
    for c in found:
        if c.status == "running":
            c.restart(timeout=3)  # 정상 종료를 3초까지만 기다린다 (기본 10초)
        else:
            c.start()  # 꺼진 컨테이너는 바로 시작
    note = f" (꺼져 있던 {len(started)}개 시작)" if started else ""
    return f"{svc}: 컨테이너 {len(found)}개 재시작{note}"


def _swarm_service(svc: str):  # noqa: ANN202
    return _docker().services.get(f"{get_settings().action_stack}_{svc}")


def _swarm_restart(svc: str) -> str:
    """재실행: 0개로 꺼져 있으면 마지막 정상 개수로 다시 켜고, 떠 있으면 새로 교체한다."""
    from ai_monitor import swarm_events

    service = _swarm_service(svc)
    mode = service.attrs["Spec"]["Mode"]
    now = int((mode.get("Replicated") or {}).get("Replicas", 1))
    if "Replicated" in mode and now == 0:
        target = swarm_events.normal_desired.get(svc) or 2
        service.scale(target)
        return f"{svc}: 꺼져 있어서 다시 켬 (0개 → {target}개)"
    service.force_update()
    return f"{svc}: 새로 교체 시작 (docker service ps {get_settings().action_stack}_{svc})"


def _swarm_scale_up(svc: str) -> str:
    service = _swarm_service(svc)
    mode = service.attrs["Spec"]["Mode"]
    if "Replicated" not in mode:
        return f"{svc}: global 모드라 개수를 바꿀 수 없음"
    now = int(mode["Replicated"].get("Replicas", 1))
    limit = get_settings().action_scale_max
    if now >= limit:
        return f"{svc}: 이미 {now}개 (상한 ACTION_SCALE_MAX={limit})"
    # 0개까지 내려간 서비스는 정상 개수(2개)로 한 번에 되돌린다 (restart 는 0개를 못 살린다)
    target = 2 if now == 0 else now + 1
    service.scale(target)
    return f"{svc}: {now}개 → {target}개"


def _disk_cleanup(node: str) -> str:
    """이름 없는 이미지 조각(dangling)과 빌드 캐시만 지운다.

    쓰는 이미지 · 볼륨 · 컨테이너는 건드리지 않는다.
    """
    client = _docker()
    images = client.images.prune(filters={"dangling": True})
    builds = client.api.prune_builds()
    freed = (images.get("SpaceReclaimed") or 0) + (builds.get("SpaceReclaimed") or 0)
    return f"{node}: 이미지 조각 · 빌드 캐시 정리 → {freed / 1e9:.2f}GB 확보"


async def _connect_restart(connector: str) -> str:
    url = f"{get_settings().kafka_connect_url}/connectors/{connector}/restart"
    async with httpx.AsyncClient() as client:
        r = await client.post(
            url, params={"includeTasks": "true", "onlyFailed": "true"}, timeout=15
        )
    if r.is_success:
        return f"{connector}: 실패 작업 재시작 요청 ({r.status_code})"
    return f"{connector}: 실패 {r.status_code} {r.text[:100]}"


async def execute(p: Proposal, user: str) -> str:
    """검사 → 실행 → 감사 로그. 예외는 결과 문자열로 돌려준다 (ai-monitor 를 멈추지 않는다)."""
    if not validate(p):
        stats["actions_denied"] += 1
        log.warning("[action] 거부 user=%s %s", user, p.value)
        return f"{p.label}: 허용되지 않은 조치라 실행하지 않음"
    mode = get_settings().action_mode
    try:
        if p.action == "connect_restart":
            result = await _connect_restart(p.target)
        elif p.action == "disk_cleanup":
            result = await asyncio.to_thread(_disk_cleanup, p.target)
        elif p.action == "restart":
            fn = _swarm_restart if mode == "swarm" else _compose_restart
            result = await asyncio.to_thread(fn, p.target)
        else:
            result = await asyncio.to_thread(_swarm_scale_up, p.target)
        stats["actions_run"] += 1
    except Exception as e:  # noqa: BLE001
        stats["actions_fail"] += 1
        result = f"{p.label}: 오류 {type(e).__name__}: {str(e)[:150]}"
    log.warning("[action] user=%s %s → %s", user, p.value, result)
    print(f"[action] user={user} {p.value} → {result}")
    return result
