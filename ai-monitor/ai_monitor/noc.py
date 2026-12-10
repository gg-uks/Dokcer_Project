"""직접 만든 관제 화면 — GET /noc (화면) · GET /noc/data (2초마다 읽는 JSON).

Grafana 와 같은 데이터(Prometheus · 자동 점검 · 장애 기록)를 겜누리 디자인으로 그린다.
흐름도의 각 칸은 '사용자 요청 경로'와 '데이터 경로'의 한 단계이고, 상태는 가장 나쁜 근거를 따른다:
자동 점검 결과(1초 · 5~15초) → Prometheus 지표 → 지금 울리는 경보(service 라벨).
"""

import asyncio
import hashlib
import re
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

from ai_monitor import diagnose, incidents, noc_more, ops_guard, prom, watch
from ai_monitor.config import get_settings
from ai_monitor.diagnose import CRIT, NA, OK, WARN

PAGE = Path(__file__).parent / "static" / "noc.html"
_page_ver: dict = {"mtime": None, "ver": ""}


def page_version() -> str:
    """화면 파일이 바뀌면 달라지는 짧은 값 — 열려 있는 화면이 보고 스스로 새로고침한다."""
    mtime = PAGE.stat().st_mtime
    if _page_ver["mtime"] != mtime:
        _page_ver.update(mtime=mtime, ver=hashlib.sha1(PAGE.read_bytes()).hexdigest()[:10])
    return _page_ver["ver"]


RANK = {NA: 0, OK: 1, WARN: 2, CRIT: 3}

# 흐름도 칸 (id, 이름, 설명) — 화면의 배치는 noc.html 이 정한다
NODES = {
    "user": ("사용자", "브라우저"),
    "entry": ("입구", "HAProxy · HTTPS"),
    "front": ("프론트", "nginx · React"),
    "backend": ("백엔드", "API 5개"),
    "mariadb": ("MariaDB", "가격 · 게임 · 사용자"),
    "valkey": ("Valkey", "세션 · 캐시"),
    "es": ("Elasticsearch", "검색"),
    "collector": ("수집기", "ITAD · IGDB · Steam · 다나와"),
    "kafka": ("Kafka", "raw → refined"),
    "refiner": ("정제", "중복 · 원화 · ID 통합"),
    "connect": ("Kafka Connect", "DB 로 저장"),
    "mongo": ("MongoDB", "원본 JSON · 리뷰"),
    "monstache": ("Monstache", "Mongo → ES"),
}

# 칸 → 그룹 (이벤트 현황 표의 줄)
NODE_GROUP = {
    "user": "웹",
    "entry": "웹",
    "front": "웹",
    "backend": "API",
    "mariadb": "데이터",
    "valkey": "데이터",
    "es": "데이터",
    "mongo": "데이터",
    "monstache": "데이터",
    "collector": "파이프라인",
    "kafka": "파이프라인",
    "refiner": "파이프라인",
    "connect": "파이프라인",
}
GROUPS = ["웹", "API", "데이터", "파이프라인", "모니터링"]
BOOT_SEC = 90  # 컨테이너가 시작된 지 이만큼 안 됐으면 '부팅 중' (화면에 애니메이션)

# 경보의 service · name 라벨 · 컨테이너 이름 → 흐름도 칸
ALERT_NODE = [
    ("haproxy", "entry"),
    ("frontend", "front"),
    ("gateway", "front"),
    ("api", "backend"),
    ("backend", "backend"),
    ("-svc", "backend"),
    ("user", "backend"),
    ("game", "backend"),
    ("price", "backend"),
    ("review", "backend"),
    ("event", "backend"),
    ("mariadb", "mariadb"),
    ("valkey", "valkey"),
    ("elasticsearch", "es"),
    ("monstache", "monstache"),
    ("mongo", "mongo"),
    ("collector", "collector"),
    ("refiner", "refiner"),
    ("connect", "connect"),
    ("kafka", "kafka"),
]

QUERIES = {
    "entry": 'min(probe_success{job="blackbox-https"})',
    "mysql": "min(mysql_up)",
    "mongo": "min(mongodb_up)",
    "valkey": "min(redis_up)",
    "es": 'max(elasticsearch_cluster_health_status{color="yellow"})'
    ' + 2 * max(elasticsearch_cluster_health_status{color="red"})',
    "es_up": "min(elasticsearch_cluster_health_up)",
    "gap": 'max(mongodb_collstats_storageStats_count{collection="games"})'
    ' - max(elasticsearch_indices_docs_primary{index="games"})',
    "raw24h": 'sum(increase(kafka_topic_partition_current_offset{topic=~"raw\\\\..+"}[24h]))',
    "avail": "1 - sum(increase(" + prom.REQ_5XX + "[7d])) / sum(increase(" + prom.REQ + "[7d]))",
    "rps": "sum(rate(" + prom.REQ + "[2m]))",
    "err": "(sum(rate(" + prom.REQ_5XX + "[2m])) or vector(0)) / sum(rate(" + prom.REQ + "[2m]))",
    "p95": "histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket[5m])))",
    "containers": "count(time() - container_last_seen{name!=''} < 60)",
    "nodes": 'count(up{job="node"} == 1)',
    "alerts": 'ALERTS{alertstate="firing", alertname!="Watchdog"}',
    "starts": 'min by (name) (time() - container_start_time_seconds{name!=""})',
    "cpu": '100 * max(1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[1m])))',
    "mem": "100 * max(1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)",
    "disk": '100 * max(1 - node_filesystem_avail_bytes{mountpoint="/"}'
    ' / node_filesystem_size_bytes{mountpoint="/"})',
}
# 1시간 그래프 (1분 간격)
SERIES = {
    "rps": "sum(rate(" + prom.REQ + "[2m]))",
    "err": "(sum(rate(" + prom.REQ_5XX + "[2m])) or vector(0)) / sum(rate(" + prom.REQ + "[2m]))",
}

# ── 전체 컨테이너 ──
# 컨테이너 이름 → 그룹 (Grafana 관제 현황판과 같은 규칙)
CT_GROUPS = [
    ("웹", r"frontend|gateway|haproxy|nginx"),
    ("API", r"api|-svc$|^(user|game|price|review|event)"),
    ("데이터", r"mariadb|mongo|valkey|redis|elasticsearch|elk|kibana|monstache|^es-|backup"),
    ("파이프라인", r"kafka|refiner|collector|connect"),
    (
        "모니터링",
        r"prometheus|grafana|loki|alloy|alertmanager|ai-monitor|cadvisor|node-exporter"
        r"|portainer|exporter|pushgateway",
    ),
]
SVC_LABEL = "container_label_com_docker_swarm_service_name"


def _by_svc(expr: str) -> str:
    """컨테이너 이름(dev) 또는 Swarm 서비스 이름(운영)으로 묶는다."""
    return (
        f'label_replace(label_replace({expr}, "svc", "$1", "name", "(.+)"), '
        f'"svc", "$1", "{SVC_LABEL}", "(.+)")'
    )


def _ct_queries() -> dict[str, str]:
    f = get_settings().noc_container_filter
    sel = "{" + ", ".join(x for x in ('name!=""', f) if x) + "}"
    return {
        "seen": f"max by (svc) ({_by_svc(f'max_over_time(container_last_seen{sel}[30m])')})",
        "running": f"count by (svc) ({_by_svc(f'time() - container_last_seen{sel} < 60')})",
        "cpu": f"sum by (svc) ({_by_svc(f'rate(container_cpu_usage_seconds_total{sel}[1m])')})",
        "mem": f"sum by (svc) ({_by_svc(f'container_memory_working_set_bytes{sel}')})",
        "limit": f"sum by (svc) ({_by_svc(f'container_spec_memory_limit_bytes{sel} > 0')})",
        "uptime": f"min by (svc) ({_by_svc(f'time() - container_start_time_seconds{sel}')})",
        "expected": "gamenuri:service_replicas_expected",
    }


def _short(svc: str) -> str:
    """gamenuri_user-svc → user-svc, gamenuri-dev-api-1 → api."""
    s = re.sub(r"^gamenuri[_-](dev-)?", "", svc)
    return re.sub(r"[-.]\d+$", "", s)


async def containers() -> list[dict]:
    async with httpx.AsyncClient() as client:

        async def one(q: str) -> list[dict]:
            try:
                return await prom.instant(client, q)
            except Exception:  # noqa: BLE001
                return []

        qs = _ct_queries()
        rows = dict(zip(qs, await asyncio.gather(*(one(q) for q in qs.values())), strict=True))

    def val(key: str) -> dict[str, float]:
        return {
            r["metric"].get("svc", r["metric"].get("service", "")): float(r["value"][1])
            for r in rows[key]
        }

    seen, running, cpu, mem, limit, up = (
        val(k) for k in ("seen", "running", "cpu", "mem", "limit", "uptime")
    )
    expected = {r["metric"].get("service", ""): float(r["value"][1]) for r in rows["expected"]}
    now = time.time()
    out = []
    # 운영(Swarm)이면 떠 있어야 할 서비스 중 30분 넘게 안 보인 것도 '멈춤' 으로 넣는다
    swarm = any(k.startswith("gamenuri_") for k in seen)
    names = set(seen) | ({f"gamenuri_{s}" for s in expected} if swarm else set())
    for svc in sorted(names):
        name = _short(svc)
        n = int(running.get(svc, 0))
        want = int(expected.get(name, 0)) or None
        age = up.get(svc)
        if n == 0:
            status, note = CRIT, f"멈춤 {int((now - seen.get(svc, now)) // 60)}분 전"
        elif want and n < want:
            status, note = WARN, f"{n}/{want} 실행"
        else:
            status, note = OK, ""
        group = next((g for g, rx in CT_GROUPS if re.search(rx, name)), "기타")
        out.append(
            {
                "name": name,
                "group": group,
                "status": status,
                "note": note,
                "running": n,
                "want": want,
                "cpu": round(cpu.get(svc, 0) * 100, 1) if n else None,
                "mem": mem.get(svc) if n else None,
                "limit": limit.get(svc),
                "uptime": age if n else None,
                "boot": round(age) if n and age is not None and age < BOOT_SEC else None,
            }
        )
    return out


_cache: dict = {"at": 0.0, "data": None}
_lock = asyncio.Lock()


def _worse(a: str, b: str) -> str:
    return a if RANK[a] >= RANK[b] else b


def _num(rows: list[dict] | None) -> float | None:
    try:
        v = float(rows[0]["value"][1]) if rows else None
    except (KeyError, IndexError, ValueError):
        return None
    return None if v != v else v  # NaN → 없음


async def _metrics() -> dict[str, list[dict] | None]:
    async with httpx.AsyncClient() as client:

        async def one(q: str) -> list[dict] | None:
            try:
                return await prom.instant(client, q)
            except Exception:  # noqa: BLE001 — 한 칸이 실패해도 화면은 그린다
                return None

        async def series(q: str) -> list[list[float]]:
            end = time.time()
            try:
                r = await client.get(
                    f"{get_settings().prometheus_url}/api/v1/query_range",
                    params={"query": q, "start": end - 3600, "end": end, "step": 60},
                    timeout=10,
                )
                res = r.json()["data"]["result"]
                return [[float(t), float(v)] for t, v in res[0]["values"]] if res else []
            except Exception:  # noqa: BLE001
                return []

        rows, lines = await asyncio.gather(
            asyncio.gather(*(one(q) for q in QUERIES.values())),
            asyncio.gather(*(series(q) for q in SERIES.values())),
        )
    out = dict(zip(QUERIES, rows, strict=True))
    out["series"] = dict(zip(SERIES, lines, strict=True))
    return out


def _node_of(text: str) -> str | None:
    text = text.lower()
    return next((n for key, n in ALERT_NODE if key in text), None)


async def _diagnosis() -> tuple[diagnose.Diagnosis, float]:
    """자동 점검의 마지막 결과 (없거나 20초 넘게 지났으면 지금 점검)."""
    last = watch.last
    if last["d"] is not None and time.time() - last["at"] < 20:
        return last["d"], last["at"]
    d = await diagnose.run()
    return d, time.time()


def _flow(d: diagnose.Diagnosis, m: dict) -> dict[str, dict]:
    flow = {k: {"label": n, "sub": s, "status": NA, "detail": ""} for k, (n, s) in NODES.items()}

    def put(node: str, status: str, detail: str) -> None:
        f = flow[node]
        if RANK[status] >= RANK[f["status"]]:
            f["detail"] = detail or f["detail"]
        f["status"] = _worse(f["status"], status)

    flow["user"].update(status=OK, detail="")
    items = {i.name: i for i in d.request_path + d.data_path}
    for name, node in (
        ("프론트", "front"),
        ("백엔드", "backend"),
        ("MariaDB 쓰기", "mariadb"),
        ("MariaDB 읽기", "mariadb"),
        ("Valkey", "valkey"),
        ("Elasticsearch", "es"),
        ("Kafka", "kafka"),
        ("밀린 메시지", "refiner"),
        ("Connect", "connect"),
    ):
        if (i := items.get(name)) and i.status != NA:
            put(node, i.status, i.summary)

    if (v := _num(m["entry"])) is not None:
        put("entry", OK if v == 1 else CRIT, "HTTPS 정상" if v == 1 else "HTTPS 응답 없음")
    if (v := _num(m["mysql"])) is not None:
        put("mariadb", OK if v == 1 else CRIT, "동작 중" if v == 1 else "응답 없음")
    if (v := _num(m["mongo"])) is not None:
        put("mongo", OK if v == 1 else CRIT, "동작 중" if v == 1 else "응답 없음")
    if (v := _num(m["valkey"])) is not None:
        put("valkey", OK if v == 1 else CRIT, "동작 중" if v == 1 else "응답 없음")
    if _num(m["es_up"]) == 0:
        put("es", CRIT, "응답 없음")
    elif (v := _num(m["es"])) is not None:
        put("es", (OK, WARN, CRIT)[int(v)], ("green", "yellow", "red")[int(v)])
    if (v := _num(m["gap"])) is not None:
        put("monstache", OK if v <= 100 else WARN, f"검색에 없는 게임 {max(v, 0):.0f}개")
    if (v := _num(m["raw24h"])) is not None:
        put("collector", OK if v > 0 else WARN, f"24시간 {v:,.0f}건 수집")

    # 방금 시작한 컨테이너 → 그 칸은 '부팅 중' (몇 초째인지)
    for r in m["starts"] or []:
        age = float(r["value"][1])
        node = _node_of(r["metric"].get("name", ""))
        if node and age < BOOT_SEC:
            f = flow[node]
            f["boot"] = min(f.get("boot", BOOT_SEC), round(age))

    for a in m["alerts"] or []:
        lb = a["metric"]
        node = _node_of(" ".join(lb.get(k, "") for k in ("service", "name", "job")))
        if node:
            sev = CRIT if lb.get("severity") == "critical" else WARN
            put(node, sev, incidents.ALERT_KO.get(lb.get("alertname", ""), lb.get("alertname")))
    return flow


async def data() -> dict:
    """화면 한 장에 필요한 것 전부 (2초 캐시 — 여러 화면이 열려도 Prometheus 를 덜 두드림)."""
    async with _lock:
        if _cache["data"] and time.time() - _cache["at"] < 2:
            return _cache["data"]
        (d, checked_at), m, cts, more = await asyncio.gather(
            _diagnosis(), _metrics(), containers(), noc_more.extras(None)
        )
        more["pipeline"]["gap"] = _num(m["gap"])
        flow = _flow(d, m)
        level = max(RANK[f["status"]] for f in flow.values())
        level = max(level, {OK: 1, NA: 1, WARN: 2, CRIT: 3}[d.status])
        events = {g: {"crit": 0, "warn": 0, "open": 0} for g in GROUPS}
        for a in m["alerts"] or []:
            lb = a["metric"]
            node = _node_of(" ".join(lb.get(k, "") for k in ("service", "name", "job")))
            group = NODE_GROUP.get(node or "", "모니터링")
            events[group]["crit" if lb.get("severity") == "critical" else "warn"] += 1
        board = incidents.board(10)
        for i in board:
            if i["state"] == "처리 중":
                events[NODE_GROUP.get(_node_of(i["service"] + " " + i["title"]) or "", "모니터링")][
                    "open"
                ] += 1
        lines = {"req": ["user", "entry", "front", "backend", "valkey", "mariadb", "es"]}
        lines["data"] = ["collector", "kafka", "refiner", "connect", "mongo", "monstache"]
        lines_count = {
            k: {
                "up": sum(flow[n]["status"] in (OK, WARN) for n in ns),
                "down": sum(flow[n]["status"] == CRIT for n in ns),
                "na": sum(flow[n]["status"] == NA for n in ns),
            }
            for k, ns in lines.items()
        }
        alerts = [
            {
                "name": incidents.ALERT_KO.get(a["metric"].get("alertname", ""), "")
                or a["metric"].get("alertname", ""),
                "severity": a["metric"].get("severity", ""),
                "target": a["metric"].get("service") or a["metric"].get("instance", ""),
            }
            for a in (m["alerts"] or [])
        ]
        out = {
            "now": datetime.now(UTC).isoformat(),
            "env": get_settings().ai_environment.split(".")[0][:60],
            "level": {1: "ok", 2: "warn", 3: "crit"}.get(level, "ok"),
            "headline": d.headline,
            "findings": d.findings[:4],
            "flow": flow,
            "resources": [
                {"name": i.name, "status": i.status, "summary": i.summary} for i in d.resources
            ],
            "events": events,
            "containers": cts,
            "lines": lines_count,
            "series": m["series"],
            "usage": {"cpu": _num(m["cpu"]), "mem": _num(m["mem"]), "disk": _num(m["disk"])},
            "kpi": {
                "avail": _num(m["avail"]),
                "rps": _num(m["rps"]),
                "err": _num(m["err"]),
                "p95": _num(m["p95"]),
                "containers": _num(m["containers"]),
                "nodes": _num(m["nodes"]),
            },
            "alerts": sorted(alerts, key=lambda a: a["severity"] != "critical")[:8],
            "incidents": board,
            "checked_ago": round(time.time() - checked_at, 1),
            "heartbeat_age": round(ops_guard.heartbeat_age()),
            **more,
        }
        _cache.update(at=time.time(), data=out)
        return out
