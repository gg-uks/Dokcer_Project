"""종합 점검 — '지금 겜누리가 괜찮은가'를 사람이 바로 읽을 수 있게 정리한다.

  ① 4대 리소스 (노드별): CPU · 메모리 · 디스크 · 네트워크  ← node_exporter (job="node")
  ② 컨테이너: 메모리 · CPU 많이 쓰는 것, 최근 OOM          ← cadvisor (job="cadvisor")
  ③ 요청 경로: 프론트 → 백엔드 5개 → MariaDB 쓰기/읽기 · Valkey · ES  ← 각 서비스 /api/health
  ④ 데이터 경로: Kafka 브로커 → refiner 밀림 → Connect 실패      ← kafka · connect exporter
  ⑤ 판단: 규칙으로 '무엇이 문제인지' 정하고, 그에 맞는 조치 버튼을 고른다 (AI 없이도 동작)

지표가 없는 항목(그 exporter 가 없는 환경)은 '측정 안 함'으로 두고 문제로 보지 않는다.
원본 로그 · 사용자 데이터는 읽지 않는다 (숫자 지표와 상태 문자열만).
"""

import asyncio
import re
from dataclasses import dataclass, field

import httpx

from ai_monitor import actions, prom
from ai_monitor.actions import Proposal
from ai_monitor.config import get_settings

OK, WARN, CRIT, NA = "ok", "warn", "crit", "na"
ICON = {OK: "🟢", WARN: "🟡", CRIT: "🔴", NA: "⚪"}
RANK = {NA: 0, OK: 1, WARN: 2, CRIT: 3}

# 사용률 기준 (주의, 위험)
LIMITS = {"CPU": (0.75, 0.90), "메모리": (0.80, 0.90), "디스크": (0.80, 0.90)}

NODE = 'job="node"'
FS = 'fstype!~"tmpfs|overlay|squashfs|nsfs",mountpoint=~"/|/var/lib/docker|/BACKUP.*"'
NIC = 'device!~"lo|veth.*|docker.*|br-.*|vxlan.*|cali.*|flannel.*"'
CPU_Q = f'1 - avg by (instance) (rate(node_cpu_seconds_total{{{NODE},mode="idle"}}[1m]))'
MEM_Q = f"1 - node_memory_MemAvailable_bytes{{{NODE}}} / node_memory_MemTotal_bytes{{{NODE}}}"
DISK_Q = (
    f"max by (instance) (1 - node_filesystem_avail_bytes{{{NODE},{FS}}}"
    f" / node_filesystem_size_bytes{{{NODE},{FS}}})"
)
# 지금 추세면 24시간 안에 0 이 되는 파일시스템
DISK_FULL_Q = (
    f"min by (instance) (predict_linear(node_filesystem_avail_bytes{{{NODE},{FS}}}[6h], 86400))"
)
NET_ERR_Q = (
    f"sum by (instance) (rate(node_network_receive_errs_total{{{NODE},{NIC}}}[5m])"
    f" + rate(node_network_transmit_errs_total{{{NODE},{NIC}}}[5m])"
    f" + rate(node_network_receive_drop_total{{{NODE},{NIC}}}[5m]))"
)
NET_MB_Q = (
    f"sum by (instance) (rate(node_network_receive_bytes_total{{{NODE},{NIC}}}[5m])"
    f" + rate(node_network_transmit_bytes_total{{{NODE},{NIC}}}[5m])) / 1e6"
)
# 컨테이너는 swarm 이면 서비스 라벨, compose 면 compose 서비스 라벨로 묶는다
# cAdvisor 가 compose 라벨을 안 남기는 환경(node0)도 있어 컨테이너 이름(name)으로도 묶는다
SVC = (
    "container_label_com_docker_swarm_service_name,container_label_com_docker_compose_service,name"
)
CT = 'job="cadvisor",name!=""'
TOP_MEM_Q = f"topk(3, sum by ({SVC}) (container_memory_working_set_bytes{{{CT}}}))"
TOP_CPU_Q = f"topk(3, sum by ({SVC}) (rate(container_cpu_usage_seconds_total{{{CT}}}[1m])))"
OOM_Q = f"sum by ({SVC}) (increase(container_oom_events_total{{{CT}}}[30m])) > 0"


@dataclass
class Item:
    name: str
    status: str
    summary: str  # 한 줄 (예: '최대 93% · data2')
    detail: str = ""  # 노드별 값 등


@dataclass
class Diagnosis:
    resources: list[Item] = field(default_factory=list)
    request_path: list[Item] = field(default_factory=list)
    data_path: list[Item] = field(default_factory=list)
    top_mem: list[str] = field(default_factory=list)
    top_cpu: list[str] = field(default_factory=list)
    oom: list[str] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)  # 사람이 읽을 판단 (문제 순)
    checks: list[str] = field(default_factory=list)  # 먼저 볼 것
    proposals: list[Proposal] = field(default_factory=list)

    @property
    def status(self) -> str:
        items = self.resources + self.request_path + self.data_path
        worst = max((RANK[i.status] for i in items), default=0)
        if self.oom:
            worst = max(worst, RANK[WARN])
        return next(k for k, v in RANK.items() if v == worst) if worst else NA

    @property
    def headline(self) -> str:
        if self.status in (OK, NA):
            return "정상 작동 중"
        bad = [
            i.name
            for i in self.resources + self.request_path + self.data_path
            if i.status in (WARN, CRIT)
        ]
        return ("이상 감지" if self.status == CRIT else "주의 필요") + " — " + ", ".join(bad[:3])

    def as_metrics(self) -> dict[str, str]:
        """AI 에 넘길 요약 (숫자 · 상태 문자열만)."""
        out = {f"리소스 {i.name}": f"{i.status} {i.summary} {i.detail}" for i in self.resources}
        out |= {f"요청경로 {i.name}": f"{i.status} {i.summary}" for i in self.request_path}
        out |= {f"데이터경로 {i.name}": f"{i.status} {i.summary}" for i in self.data_path}
        out["메모리 상위 컨테이너"] = ", ".join(self.top_mem) or "측정 안 함"
        out["CPU 상위 컨테이너"] = ", ".join(self.top_cpu) or "측정 안 함"
        out["최근 30분 OOM"] = ", ".join(self.oom) or "없음"
        out["규칙 판단"] = " / ".join(self.findings) or "이상 없음"
        return out


# ── 조회 도우미 ─────────────────────────────────────────────────────


def _level(value: float, kind: str) -> str:
    warn, crit = LIMITS[kind]
    return CRIT if value >= crit else WARN if value >= warn else OK


def _svc_name(metric: dict[str, str]) -> str:
    raw = metric.get("container_label_com_docker_swarm_service_name") or metric.get(
        "container_label_com_docker_compose_service", ""
    )
    if not raw:  # gamenuri-compose-refiner-1 · gamenuri-dev-api-1 → refiner · api
        name = metric.get("name", "")
        m = re.match(r"^gamenuri-(?:compose|dev)-(.+)-\d+$", name)
        raw = m.group(1) if m else name or "?"
    return actions.normalize(raw)


async def _q(client: httpx.AsyncClient, query: str) -> list[dict] | None:
    try:
        return await prom.instant(client, query)
    except Exception:  # noqa: BLE001 — Prometheus 가 안 되면 그 항목만 '측정 안 함'
        return None


def _by_instance(result: list[dict] | None) -> dict[str, float]:
    return {r["metric"].get("instance", "?"): float(r["value"][1]) for r in result or []}


def _missing(result: list[dict] | None) -> str:
    return "Prometheus 조회 실패" if result is None else "측정 안 함 (node_exporter 없음)"


def _usage_item(kind: str, values: dict[str, float], result: list[dict] | None) -> Item:
    if not values:
        return Item(kind, NA, _missing(result))
    inst, top = max(values.items(), key=lambda kv: kv[1])
    detail = " · ".join(f"{k} {v:.0%}" for k, v in sorted(values.items()))
    return Item(kind, _level(top, kind), f"최대 {top:.0%} ({inst})", detail)


def _mb(v: float) -> str:
    return f"{v / 1e9:.1f}GB" if v >= 1e9 else f"{v / 1e6:.0f}MB"


# ── ① 4대 리소스 ────────────────────────────────────────────────────


async def _resources(client: httpx.AsyncClient, d: Diagnosis) -> None:
    cpu, mem, disk, full, err, mb = await asyncio.gather(
        *(_q(client, q) for q in (CPU_Q, MEM_Q, DISK_Q, DISK_FULL_Q, NET_ERR_Q, NET_MB_Q))
    )
    cpu_i = _usage_item("CPU", _by_instance(cpu), cpu)
    mem_i = _usage_item("메모리", _by_instance(mem), mem)
    disk_i = _usage_item("디스크", _by_instance(disk), disk)
    soon_full = [k for k, v in _by_instance(full).items() if v <= 0]
    if soon_full:
        disk_i.status = CRIT if disk_i.status == CRIT else WARN
        disk_i.summary += f" · 24시간 안에 가득 찰 추세: {', '.join(soon_full)}"
    errs, mbs = _by_instance(err), _by_instance(mb)
    if not mbs:
        net_i = Item("네트워크", NA, _missing(mb))
    else:
        bad = {k: v for k, v in errs.items() if v > 0.1}
        inst, top = max(mbs.items(), key=lambda kv: kv[1])
        net_i = Item(
            "네트워크",
            (CRIT if max(bad.values()) > 10 else WARN) if bad else OK,
            (
                f"오류·드롭 {', '.join(f'{k} {v:.1f}/초' for k, v in bad.items())}"
                if bad
                else "오류 0"
            )
            + f" · 최대 {top:.1f}MB/s ({inst})",
            " · ".join(f"{k} {v:.1f}MB/s" for k, v in sorted(mbs.items())),
        )
    d.resources = [cpu_i, mem_i, disk_i, net_i]

    top_mem, top_cpu, oom = await asyncio.gather(
        _q(client, TOP_MEM_Q), _q(client, TOP_CPU_Q), _q(client, OOM_Q)
    )
    d.top_mem = [f"{_svc_name(r['metric'])} {_mb(float(r['value'][1]))}" for r in top_mem or []]
    d.top_cpu = [f"{_svc_name(r['metric'])} {float(r['value'][1]):.2f}코어" for r in top_cpu or []]
    d.oom = [f"{_svc_name(r['metric'])} {float(r['value'][1]):.0f}회" for r in oom or []]

    # 규칙 판단 + 조치
    if mem_i.status in (WARN, CRIT):
        who = d.top_mem[0] if d.top_mem else "확인 불가"
        d.findings.append(f"메모리 부족: {mem_i.summary}. 가장 많이 쓰는 컨테이너 {who}")
        d.checks.append("free -h · docker stats --no-stream (해당 노드)")
        if top_mem:
            d.proposals.append(Proposal("restart", _svc_name(top_mem[0]["metric"])))
    if d.oom:
        d.findings.append(f"메모리 한도 초과로 재시작됨(OOM): {', '.join(d.oom)} → 한도 상향 검토")
    if cpu_i.status in (WARN, CRIT):
        who = d.top_cpu[0] if d.top_cpu else "확인 불가"
        d.findings.append(f"CPU 과부하: {cpu_i.summary}. 가장 많이 쓰는 컨테이너 {who}")
        d.checks.append("top · docker stats --no-stream (해당 노드)")
        if top_cpu:
            svc = _svc_name(top_cpu[0]["metric"])
            d.proposals += [Proposal("scale_up", svc), Proposal("restart", svc)]
    if disk_i.status in (WARN, CRIT):
        d.findings.append(f"디스크 부족: {disk_i.summary}")
        d.checks.append("df -h · docker system df (해당 노드)")
        d.proposals.append(Proposal("disk_cleanup", get_settings().action_local_node))
    if net_i.status in (WARN, CRIT):
        d.findings.append(f"네트워크 이상: {net_i.summary} → 케이블·VM NIC·MTU(오버레이 1450) 확인")
        d.checks.append("ip -s link · ping 다른 노드 (해당 노드)")


# ── ③ 요청 경로 ─────────────────────────────────────────────────────


async def _get(client: httpx.AsyncClient, url: str) -> tuple[int, dict]:
    try:
        r = await client.get(url, timeout=get_settings().check_timeout_sec)
        try:
            body = r.json()
        except ValueError:
            body = {}
        return r.status_code, body if isinstance(body, dict) else {}
    except httpx.HTTPError:
        return 0, {}


async def probe() -> frozenset[str]:
    """빠른 확인 — 응답 없는 프론트 · 백엔드 이름 (1초마다 불려도 가볍게: HTTP 몇 번뿐)."""
    s = get_settings()
    t = min(1.0, s.check_timeout_sec)
    urls = {"프론트": s.path_front_url} if s.path_front_url else {}
    for b in (b.strip() for b in s.path_backends.split(",") if b.strip()):
        urls[b] = f"http://{b}:{s.path_backend_port}/api/health"
    async with httpx.AsyncClient(timeout=t) as client:
        codes = await asyncio.gather(*(_get(client, u) for u in urls.values()))
    return frozenset(n for n, (c, _) in zip(urls, codes, strict=True) if c not in (200, 503))


async def _request_path(client: httpx.AsyncClient, d: Diagnosis) -> None:
    s = get_settings()
    path: list[Item] = []
    if s.path_front_url:
        code, _ = await _get(client, s.path_front_url)
        path.append(
            Item(
                "프론트",
                OK if code == 200 else CRIT,
                "응답 정상" if code == 200 else f"응답 없음({code})",
            )
        )
    backends = [b.strip() for b in s.path_backends.split(",") if b.strip()]
    if not backends:
        d.request_path = path
        return
    results = await asyncio.gather(
        *(_get(client, f"http://{b}:{s.path_backend_port}/api/health") for b in backends)
    )
    alive = [
        (b, body) for b, (code, body) in zip(backends, results, strict=True) if code in (200, 503)
    ]
    dead = [b for b, (code, _) in zip(backends, results, strict=True) if code not in (200, 503)]
    n = len(backends)
    path.append(
        Item(
            "백엔드",
            OK if not dead else (CRIT if not alive else WARN),
            f"{n - len(dead)}/{n} 응답" + (f" · 응답 없음: {', '.join(dead)}" if dead else ""),
        )
    )
    # 의존 서비스는 살아 있는 백엔드들의 /api/health 를 모아서 판단
    for key, label in (
        ("db_write", "MariaDB 쓰기"),
        ("db_read", "MariaDB 읽기"),
        ("valkey", "Valkey"),
        ("es", "Elasticsearch"),
    ):
        if key in {x.strip() for x in s.path_skip.split(",")}:
            path.append(Item(label, NA, "점검 제외 (이 환경에 없음 · PATH_SKIP)"))
            continue
        states = [body.get(key) for _, body in alive if body.get(key)]
        if not states:
            path.append(Item(label, NA, "확인 불가 (응답한 백엔드 없음)"))
            continue
        down = states.count("down")
        crit = CRIT if key == "db_write" else WARN  # 쓰기만 안 되면 서비스 전체가 멈춘다
        path.append(
            Item(
                label,
                OK if not down else crit,
                "정상" if not down else f"연결 실패 ({down}/{len(states)} 백엔드에서)",
            )
        )
    d.request_path = path

    for i in path:
        if i.status not in (WARN, CRIT):
            continue
        if i.name == "프론트":
            d.findings.append("요청 경로 ① 프론트(nginx)가 응답하지 않음 → 화면 전체 접속 불가")
            d.proposals.append(Proposal("restart", "frontend"))
        elif i.name == "백엔드":
            d.findings.append(f"요청 경로 ② 백엔드 일부/전체 응답 없음: {i.summary}")
            d.proposals += [Proposal("restart", b) for b in dead]
        else:
            d.findings.append(f"요청 경로 ③ 백엔드 → {i.name} {i.summary}")
            d.checks.append(f"{i.name} 컨테이너 상태 · 로그 (DB 는 버튼으로 재시작하지 않음)")


# ── ④ 데이터 경로 ───────────────────────────────────────────────────


async def _data_path(client: httpx.AsyncClient, d: Diagnosis) -> None:
    brokers, lag, failed = await asyncio.gather(
        _q(client, "kafka_brokers"),
        _q(client, "max by (consumergroup) (kafka_consumergroup_lag_sum)"),
        _q(client, "sum by (connector) (kafka_connect_task_failed) > 0"),
    )
    if not brokers:
        why = "Prometheus 조회 실패" if brokers is None else "측정 안 함 (kafka-exporter 없음)"
        d.data_path = [Item("Kafka", NA, why)]
        return
    want = get_settings().path_kafka_brokers
    n = int(float(brokers[0]["value"][1]))
    path = [Item("Kafka", OK if n >= want else (CRIT if n < 2 else WARN), f"브로커 {n}/{want}")]
    lags = {r["metric"].get("consumergroup", "?"): float(r["value"][1]) for r in lag or []}
    worst = max(lags.items(), key=lambda kv: kv[1], default=("-", 0.0))
    path.append(
        Item(
            "밀린 메시지",
            OK if worst[1] < 10000 else (WARN if worst[1] < 100000 else CRIT),
            f"최대 {worst[1]:.0f}건 ({worst[0]})",
        )
    )
    bad = [r["metric"].get("connector", "?") for r in failed or []]
    path.append(
        Item(
            "Connect", CRIT if bad else OK, f"실패 작업: {', '.join(bad)}" if bad else "실패 작업 0"
        )
    )
    d.data_path = path

    if path[0].status != OK:
        d.findings.append(
            f"데이터 경로 ① Kafka {path[0].summary} → 수집 · 정제 · 저장이 멈출 수 있음"
        )
    if path[1].status != OK:
        d.findings.append(f"데이터 경로 ② 처리 지연: {path[1].summary}")
        d.proposals += actions.from_alert({"consumergroup": worst[0]})
    if bad:
        d.findings.append(f"데이터 경로 ③ Connect 저장 실패: {', '.join(bad)} → DB 에 안 들어감")
        d.proposals += [Proposal("connect_restart", c) for c in bad]


# ── 전체 ───────────────────────────────────────────────────────────


async def run() -> Diagnosis:
    d = Diagnosis()
    async with httpx.AsyncClient() as client:
        await asyncio.gather(_resources(client, d), _request_path(client, d), _data_path(client, d))
    # 허용 목록 · 모드 검사를 통과한 것만, 중복 없이
    unique: list[Proposal] = []
    for p in d.proposals:
        if actions.validate(p) and p not in unique:
            unique.append(p)
    d.proposals = unique[:5]
    return d
