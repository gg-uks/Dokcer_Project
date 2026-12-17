"""관제상황판 '네트워크' 탭 — 어떤 서비스가 어떤 망(대역)에 묶여 있는지.

읽기 전용 프록시(socket-proxy)가 이미 허용한 요청만 쓴다 (새 권한 없음):
  Swarm  : GET /services  → 서비스마다 가상 IP(VirtualIPs)의 대역으로 소속 망을 안다
  Single : GET /containers/json → 컨테이너가 붙은 망 이름(NetworkSettings.Networks)

망의 이름 · 용도는 deploy/targets/render.py 의 NAMES 순서와 같다 (대역 세 번째 숫자 = 순서):
  Swarm 10.11.N.0/24 · Single 172.20.N.0/24
  N = 0 front · 1 back · 2 kafka · 3 db · 4 mon · 5 egress · 9 sock
그 밖의 대역(개발용 스택 등)은 이름을 모르는 망으로 대역만 묶어 보여 준다.
"""

import re
import time

import httpx

from ai_monitor.config import get_settings

# 순서(대역 세 번째 숫자) → (망 이름, 쉬운 설명, 밖으로 못 나가는 망인가)
CATALOG: dict[int, tuple[str, str, bool]] = {
    0: ("front", "화면(nginx) ↔ 입구. 사용자 요청이 들어오는 길", False),
    1: ("back", "화면 ↔ API. 쿠키·로그인 정보가 지나감", True),
    2: ("kafka", "수집 → 정제 → 적재. 메시지가 흐르는 길", True),
    3: ("db", "DB · 검색 · 캐시. 비밀번호가 지나감", True),
    4: ("mon", "지표 수집 · 경보 · 로그", True),
    5: ("egress", "인터넷으로 나가는 길 (외부 API · Slack · 메일)", False),
    9: ("sock", "관제(ai-monitor) ↔ Docker 읽기 전용 프록시", True),
}
INGRESS_KO = "Swarm 기본 입구망 (공개 포트가 들어오는 길)"
UNKNOWN_KO = "이름을 알 수 없는 망"
SUBNET = re.compile(r"^(10\.11|172\.20)\.(\d+)\.\d+(?:/\d+)?$")
NAME_NET = re.compile(r"(?:^|_)(front|back|kafka|db|mon|egress|sock)-net$")
TTL = 20
_cache: dict = {"at": 0.0, "data": None}


def _empty(mode: str, note: str) -> dict:
    return {"mode": mode, "note": note, "nets": [], "services": {}}


def _net_entry(key: str, name: str, ko: str, internal: bool, subnet: str) -> dict:
    return {
        "id": key,
        "name": name,
        "ko": ko,
        "internal": internal,
        "subnet": subnet,
        "members": [],
    }


def _by_index(nets: dict[str, dict], idx: int, subnet: str) -> str:
    """대역 세 번째 숫자로 망 칸을 찾거나 만든다 (모르는 숫자면 '기타 대역')."""
    if idx in CATALOG:
        name, ko, internal = CATALOG[idx]
        key = name
    else:
        name, ko, internal, key = f"기타 {subnet}", UNKNOWN_KO, False, f"x{idx}"
    nets.setdefault(key, _net_entry(key, name, ko, internal, subnet))
    return key


def from_services(services: list[dict], stack: str) -> dict:
    """Swarm: /services 응답 → 망별 서비스. 서비스 이름에서 '<스택>_' 은 뗀다."""
    prefix = stack + "_"
    net_subnet: dict[str, str] = {}  # 망 ID → 대역 (가상 IP 에서 배운다)
    for sv in services:
        for vip in (sv.get("Endpoint") or {}).get("VirtualIPs") or []:
            if vip.get("Addr"):
                net_subnet[vip.get("NetworkID", "")] = vip["Addr"]
    nets: dict[str, dict] = {}
    svc_nets: dict[str, list[str]] = {}
    for sv in services:
        name = (sv.get("Spec") or {}).get("Name", "").removeprefix(prefix)
        ids = {v.get("NetworkID", "") for v in (sv.get("Endpoint") or {}).get("VirtualIPs") or []}
        tmpl = (sv.get("Spec") or {}).get("TaskTemplate") or {}
        ids |= {n.get("Target", "") for n in tmpl.get("Networks") or []}
        keys: list[str] = []
        for nid in sorted(i for i in ids if i in net_subnet):
            addr = net_subnet[nid]
            m = SUBNET.match(addr)
            base = ".".join(addr.split("/")[0].split(".")[:3]) + ".0/24"
            if m:
                key = _by_index(nets, int(m.group(2)), base)
            else:  # 10.0.0.x 같은 Swarm 기본 입구(ingress) 등
                ingress = addr.startswith("10.0.0.")
                key = "ingress" if ingress else f"o{base}"
                nets.setdefault(
                    key,
                    _net_entry(
                        key,
                        "ingress" if ingress else f"기타 {base}",
                        INGRESS_KO if ingress else UNKNOWN_KO,
                        False,
                        base,
                    ),
                )
            nets[key]["members"].append(name)
            keys.append(key)
        svc_nets[name] = keys
    return _finish("swarm", nets, svc_nets)


def from_containers(containers: list[dict]) -> dict:
    """Single(Compose): /containers/json 응답 → 망별 서비스."""
    nets: dict[str, dict] = {}
    svc_nets: dict[str, list[str]] = {}
    for c in containers:
        labels = c.get("Labels") or {}
        name = labels.get("com.docker.compose.service") or (c.get("Names") or ["?"])[0].lstrip("/")
        keys: list[str] = []
        for netname, info in ((c.get("NetworkSettings") or {}).get("Networks") or {}).items():
            m = NAME_NET.search(netname)
            ip = (info or {}).get("IPAddress", "")
            if m:
                idx = next(i for i, v in CATALOG.items() if v[0] == m.group(1))
                sub = ".".join(ip.split(".")[:3]) + ".0/24" if ip else ""
                key = _by_index(nets, idx, sub)
                if sub and not nets[key]["subnet"]:
                    nets[key]["subnet"] = sub
            else:
                key = f"o{netname}"
                nets.setdefault(key, _net_entry(key, netname, UNKNOWN_KO, False, ""))
            if name not in nets[key]["members"]:
                nets[key]["members"].append(name)
            keys.append(key)
        svc_nets[name] = keys
    return _finish("single", nets, svc_nets)


def _finish(mode: str, nets: dict[str, dict], svc_nets: dict[str, list[str]]) -> dict:
    order = {v[0]: i for i, v in CATALOG.items()}
    out = sorted(nets.values(), key=lambda n: (order.get(n["id"], 99), n["id"]))
    for n in out:
        n["members"] = sorted(set(n["members"]))
    return {"mode": mode, "note": "", "nets": out, "services": svc_nets}


async def network() -> dict:
    """/noc/network — 20초 캐시 (Docker 에 자주 묻지 않는다)."""
    if _cache["data"] is not None and time.time() - _cache["at"] < TTL:
        return _cache["data"]
    s = get_settings()
    if not s.docker_host.startswith("tcp://"):
        data = _empty("none", "Docker 읽기 전용 프록시가 없어 망 정보를 볼 수 없습니다")
    else:
        base = "http://" + s.docker_host.removeprefix("tcp://")
        try:
            async with httpx.AsyncClient(base_url=base, timeout=httpx.Timeout(8.0)) as client:
                if s.swarm_events:
                    r = await client.get("/services")
                    r.raise_for_status()
                    data = from_services(r.json(), s.action_stack)
                else:
                    r = await client.get("/containers/json")
                    r.raise_for_status()
                    data = from_containers(r.json())
        except (httpx.HTTPError, ValueError) as e:
            data = _empty("error", f"Docker 에 물어보지 못했습니다 ({type(e).__name__})")
    _cache.update(at=time.time(), data=data)
    return data
