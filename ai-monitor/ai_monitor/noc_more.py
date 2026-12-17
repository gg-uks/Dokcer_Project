"""관제상황판에 더 보이는 것 — API 서비스별 · 데이터 수집 · AI 자동 조치 · 운영 점검 · 로그.

/noc/data 에 services · pipeline · ai · ops 를 더하고, 로그 탭은 /noc/logs 가 따로 준다
(로그는 Loki 를 읽어서 무거우니 로그 탭을 볼 때만 5초마다).
"""

import asyncio
import json
import re
import time
from collections import Counter
from datetime import datetime

import httpx

from ai_monitor import incidents, ops_guard, prom
from ai_monitor.config import get_settings

SERVICES = ["user", "game", "price", "review", "event"]
# Prometheus job → (관제 칸, 측정 도구 이름)
EXPORTERS = {
    "mariadb": ("mariadb", "mysqld-exporter"),
    "mongodb": ("mongo", "mongodb-exporter"),
    "kafka": ("kafka", "kafka-exporter"),
    "kafka-connect": ("connect", "connect-exporter"),
    "elasticsearch": ("es", "elasticsearch-exporter"),
    "valkey": ("valkey", "valkey-exporter"),
    "pushgateway": ("backup", "pushgateway"),
    "alloy": ("loki", "alloy"),
    "cadvisor": ("", "cadvisor"),
}
SVC_LABEL_NAME = "container_label_com_docker_swarm_service_name"
SVC_KO = {"user": "회원", "game": "게임", "price": "가격", "review": "리뷰", "event": "이벤트"}
HIST = "http_request_duration_seconds_bucket{" + prom.USER_REQ + "}"

QUERIES = {
    # API 서비스별 (service 라벨: dev 는 정적 라벨, 운영은 tasks.<이름>-svc 에서 뽑음)
    "svc_up": 'sum by (service) (up{job="backend"})',
    "svc_all": 'count by (service) (up{job="backend"})',
    "svc_rps": "sum by (service) (rate(" + prom.REQ + "[2m]))",
    "svc_err": "sum by (service) (rate(" + prom.REQ_5XX + "[2m]))",
    "svc_p95": "histogram_quantile(0.95, sum by (service, le) (rate(" + HIST + "[5m])))",
    # 데이터 수집
    "topics": "sum by (topic) (increase("
    'kafka_topic_partition_current_offset{topic=~"raw\\\\..+"}[24h]))',
    "lag": "sum by (consumergroup) (kafka_consumergroup_lag_sum)",
    # 운영 점검
    "backup_ok": "max(gamenuri_backup_last_run_success)",
    "backup_at": "max(gamenuri_backup_last_success_timestamp_seconds)",
    "cert_days": '(min(probe_ssl_earliest_cert_expiry{job="blackbox-https"}) - time()) / 86400',
    "budget_err": "(sum(increase(" + prom.REQ_5XX + "[7d])) or vector(0))"
    " / sum(increase(" + prom.REQ + "[7d]))",
    "mysql_ro": "max by (instance) (mysql_global_variables_read_only)",
    "mysql_io": "min(mysql_slave_status_slave_io_running)",
    "mysql_sql": "min(mysql_slave_status_slave_sql_running)",
    "mongo_ok": "count(mongodb_rs_members_health == 1)",
    "mongo_all": "count(mongodb_rs_members_health)",
    # 바깥 확인(blackbox): 게이트웨이 · VIP · CI/CD
    "probe_ok": 'probe_success{job=~"blackbox-.+"}',
    "probe_ms": 'probe_duration_seconds{job=~"blackbox-.+"}',
    "probe_cert": '(probe_ssl_earliest_cert_expiry{job=~"blackbox-.+"} - time()) / 86400',
    # 측정 도구(exporter) — 죽으면 그 칸은 '모름' 이 된다
    "exp_up": 'up{job=~"' + "|".join(EXPORTERS) + '"}',
    # 정해진 작업 (platform.rules.yml jobs · replicas.rules.yml jobs-expected)
    "job_last": "gamenuri:job_last_seen_timestamp",
    "job_int": "gamenuri:job_interval_seconds",
    # Kafka: 데이터를 받는 broker 수 (controller 전용 노드는 빼고)
    "brokers": "max(kafka_brokers)",
    "brokers_want": "max(gamenuri:kafka_brokers_expected)",
}
FAST_KEYS = {
    "svc_up",
    "svc_all",
    "svc_rps",
    "svc_err",
    "svc_p95",
    "lag",
    "probe_ok",
    "exp_up",
    "brokers",
}  # 나머지는 30초에 한 번
SLOW_SEC = 30
_slow: dict = {"at": 0.0, "m": {}}
SLO_ERR = 0.005  # 오류 예산: 7일 5xx 비율 0.5% (platform.rules.yml 의 SLO 와 같음)


def _num(rows: list[dict] | None) -> float | None:
    try:
        return float(rows[0]["value"][1]) if rows else None
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _by(rows: list[dict] | None, label: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for r in rows or []:
        try:
            v = float(r["value"][1])
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        if v == v:  # NaN 제외
            out[r["metric"].get(label, "")] = v
    return out


async def _query(keys: list[str]) -> dict[str, list[dict] | None]:
    async with httpx.AsyncClient() as client:

        async def one(q: str) -> list[dict] | None:
            try:
                return await prom.instant(client, q)
            except Exception:  # noqa: BLE001 — 한 칸이 실패해도 화면은 그린다
                return None

        rows = await asyncio.gather(*(one(QUERIES[k]) for k in keys))
    return dict(zip(keys, rows, strict=True))


def _services(m: dict) -> list[dict]:
    up, total = _by(m["svc_up"], "service"), _by(m["svc_all"], "service")
    rps, err, p95 = (_by(m[k], "service") for k in ("svc_rps", "svc_err", "svc_p95"))
    out = []
    for s in SERVICES:
        r = rps.get(s)
        out.append(
            {
                "id": s,
                "name": f"{s}-svc",
                "ko": SVC_KO[s],
                "up": up.get(s),
                "total": total.get(s),
                "rps": r,
                "err": (err.get(s, 0.0) / r) if r else (0.0 if r == 0 else None),
                "p95": p95.get(s),
            }
        )
    return out


def _pipeline(m: dict, gap: float | None) -> dict:
    topics = sorted(_by(m["topics"], "topic").items(), key=lambda kv: kv[0])
    lag = _by(m["lag"], "consumergroup")
    return {
        "topics": [{"topic": t, "count": round(v)} for t, v in topics],
        "lag": sum(lag.values()) if lag else None,
        "lag_groups": [{"group": g, "lag": round(v)} for g, v in sorted(lag.items())],
        "gap": gap,
    }


def _ai() -> dict:
    """장애 기록에서: 오늘 장애 · 처리 중 · 평균 복구 · 첫 조치까지 걸린 시간 · 버튼 조치 수."""
    items = incidents.recent(200)
    now = time.time()
    midnight = datetime.fromtimestamp(now, incidents.KST).replace(hour=0, minute=0, second=0)
    today = [i for i in items if i["started_at"] >= midnight.timestamp()]
    week = [i for i in items if i["started_at"] >= now - 7 * 86400]
    closed = [i for i in week if i["ended_at"]]
    first_act = []
    for i in week:
        acts = [e["t"] for e in i.get("events", []) if e.get("kind") == "조치"]
        if acts:
            first_act.append(min(acts) - i["started_at"])
    buttons = sum(1 for i in week for e in i.get("events", []) if e.get("kind") == "조치")
    avg = lambda xs: round(sum(xs) / len(xs), 1) if xs else None  # noqa: E731
    return {
        "today": len(today),
        "open": sum(1 for i in items if i["ended_at"] is None),
        "week": len(week),
        "recover_sec": avg([i["ended_at"] - i["started_at"] for i in closed]),
        "first_action_sec": avg(first_act),
        "buttons": buttons,
        "heartbeat_age": round(ops_guard.heartbeat_age()),
    }


def _ops(m: dict) -> dict:
    err = _num(m["budget_err"])
    ro = _by(m["mysql_ro"], "instance")
    return {
        "backup_ok": _num(m["backup_ok"]),
        "backup_age_h": (time.time() - b) / 3600 if (b := _num(m["backup_at"])) else None,
        "cert_days": _num(m["cert_days"]),
        "budget_left": None if err is None else max(0.0, 1 - err / SLO_ERR),
        "mysql": {
            "primary": sum(1 for v in ro.values() if v == 0),
            "replica": sum(1 for v in ro.values() if v == 1),
            "io": _num(m["mysql_io"]),
            "sql": _num(m["mysql_sql"]),
        },
        "mongo": {"ok": _num(m["mongo_ok"]), "all": _num(m["mongo_all"])},
    }


def _probes(m: dict) -> list[dict]:
    ms = {r["metric"].get("instance"): float(r["value"][1]) for r in m.get("probe_ms") or []}
    cert = {r["metric"].get("instance"): float(r["value"][1]) for r in m.get("probe_cert") or []}
    out = []
    for r in m.get("probe_ok") or []:
        lb, inst = r["metric"], r["metric"].get("instance", "")
        out.append(
            {
                "job": lb.get("job", ""),
                "name": lb.get("name") or inst,
                "target": inst,
                "own": lb.get("own", ""),
                "ok": float(r["value"][1]) == 1,
                "ms": round(ms[inst] * 1000) if inst in ms else None,
                "cert_days": round(cert[inst]) if inst in cert else None,
            }
        )
    order = {"blackbox-vip": 0, "blackbox-https": 1, "blackbox-devops": 2}
    return sorted(out, key=lambda p: (order.get(p["job"], 9), p["name"]))


def _exporters(m: dict) -> list[dict]:
    out = []
    for r in m.get("exp_up") or []:
        job = r["metric"].get("job", "")
        node, name = EXPORTERS.get(job, ("", job))
        out.append(
            {
                "job": job,
                "name": name,
                "node": node,
                "instance": r["metric"].get("instance", ""),
                "up": float(r["value"][1]) == 1,
            }
        )
    return sorted(out, key=lambda e: (e["up"], e["name"], e["instance"]))


def _jobs(m: dict) -> list[dict]:
    last = _by(m.get("job_last"), "service")
    now = time.time()
    out = []
    for name, sec in sorted(_by(m.get("job_int"), "service").items()):
        ago = now - last[name] if name in last else None
        out.append(
            {
                "name": name,
                "interval": sec,
                "ago": round(ago) if ago is not None else None,
                "late": ago is not None and ago > sec * 1.5 + 900,
            }
        )
    return out


async def extras(gap: float | None) -> dict:
    slow = time.time() - _slow["at"] > SLOW_SEC
    m = await _query([k for k in QUERIES if slow or k in FAST_KEYS])
    if slow:
        _slow.update(at=time.time(), m={k: v for k, v in m.items() if k not in FAST_KEYS})
    m = {**_slow["m"], **m}
    return {
        "services": _services(m),
        "pipeline": _pipeline(m, gap),
        "ai": _ai(),
        "ops": _ops(m),
        "probes": _probes(m),
        "exporters": _exporters(m),
        "jobs": _jobs(m),
        "kafka": {"brokers": _num(m.get("brokers")), "want": _num(m.get("brokers_want"))},
    }


# ── 인프라(노드) 탭 ────────────────────────────────────────────────

HOST_Q = {
    "up": 'up{job="node"}',
    "cpu": '100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[1m])))',
    "mem": "100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)",
    "disk": '100 * (1 - node_filesystem_avail_bytes{mountpoint="/"}'
    ' / node_filesystem_size_bytes{mountpoint="/"})',
    "boot": "time() - node_boot_time_seconds",
}
HOST_ROLE = [
    (r"^gw", "게이트웨이 (HAProxy)"),
    (r"^mgr", "Swarm 매니저"),
    (r"^app", "앱 (웹 · API · 정제)"),
    (r"^data", "데이터 (DB · Kafka · 검색)"),
    (r"^(mon|ops)", "모니터링"),
    (r"^backup", "백업 저장소"),
    (r"^devops", "DevOps (CI · 레지스트리)"),
    (r"^dev", "개발 VM (전부 한 대)"),
]
NODE_NAMES: dict[str, str] = {}  # Swarm 노드 ID → 이름 (infra() 가 배워 둔다. 배포 탭이 같이 씀)
_place: dict = {"at": 0.0, "map": {}}  # 서비스 → 노드 (Loki 로그 라벨에서, 30초 캐시)


async def _placement() -> dict[str, list[str]]:
    """Alloy 가 로그에 붙이는 node 라벨로 서비스가 도는 노드를 알아낸다 (최근 3시간)."""
    url = get_settings().loki_url
    if not url or time.time() - _place["at"] < 30:
        return _place["map"]
    now = int(time.time())
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            r = await client.get(
                f"{url}/loki/api/v1/series",
                params={
                    "match[]": '{service=~".+", node=~".+"}',
                    "start": now - 3 * 3600,
                    "end": now,
                },
            )
            r.raise_for_status()
        out: dict[str, set[str]] = {}
        for lb in r.json().get("data", []):
            out.setdefault(lb.get("service", ""), set()).add(lb.get("node", ""))
        _place.update(at=time.time(), map={k: sorted(v) for k, v in out.items()})
    except Exception:  # noqa: BLE001 — 못 읽으면 지난 값 (또는 노드 1대면 전부 그 노드)
        _place["at"] = time.time()
    return _place["map"]


_NODE_ID = "container_label_com_docker_swarm_node_id"
_NID_Q = (
    f"max by ({SVC_LABEL_NAME}, {_NODE_ID}) "
    f'((time() - container_last_seen{{{_NODE_ID}!=""}}) < 600)'
)


def _stackless(svc: str) -> str:
    """gamenuri_mysqld-exporter-pr → mysqld-exporter-pr (Loki service 라벨과 같은 이름)."""
    return re.sub(r"^gamenuri[_-](dev-|compose-)?", "", svc)


async def _node_ids(client: httpx.AsyncClient) -> dict[str, set[str]]:
    """cAdvisor 가 본 서비스 → 그 컨테이너가 도는 Swarm 노드 ID.
    로그를 안 남기는 컨테이너도 cAdvisor 에는 잡히므로 노드를 알아내는 보충 수단이다."""
    try:
        rows = await prom.instant(client, _NID_Q)
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, set[str]] = {}
    for r in rows:
        svc, nid = r["metric"].get(SVC_LABEL_NAME, ""), r["metric"].get(_NODE_ID, "")
        if svc and nid:
            out.setdefault(_stackless(svc), set()).add(nid)
    return out


def _learn_node_names(place: dict[str, list[str]], nids: dict[str, set[str]]) -> dict[str, str]:
    """노드 ID → 노드 이름. 로그로 노드를 아는 서비스가 한 노드에만 있을 때 둘을 짝짓는다."""
    learned: dict[str, str] = {}
    for svc, nodes in place.items():
        ids = nids.get(svc, set())
        if len(nodes) == 1 and len(ids) == 1:
            learned[next(iter(ids))] = nodes[0]
    return learned


async def infra(cts: list[dict]) -> dict:
    """노드(VM)별 상태 · CPU · 메모리 · 디스크 · 그 노드에 뜬 컨테이너."""
    async with httpx.AsyncClient() as client:

        async def one(q: str) -> list[dict]:
            try:
                return await prom.instant(client, q)
            except Exception:  # noqa: BLE001
                return []

        rows, place, nids = await asyncio.gather(
            asyncio.gather(*(one(q) for q in HOST_Q.values())), _placement(), _node_ids(client)
        )
    m = dict(zip(HOST_Q, rows, strict=True))
    vals = {k: _by(m[k], "instance") for k in ("cpu", "mem", "disk", "boot")}
    hosts = []
    for r in m["up"]:
        name = r["metric"].get("instance", "?")
        role = next((t for rx, t in HOST_ROLE if re.search(rx, name)), r["metric"].get("role", ""))
        hosts.append(
            {
                "name": name,
                "role": role,
                "up": int(float(r["value"][1])),
                **{k: (round(v[name], 1) if name in v else None) for k, v in vals.items()},
                "containers": [],
            }
        )
    hosts.sort(key=lambda h: re.sub(r"\d+", lambda x: x.group().zfill(4), h["name"]))
    by = {h["name"]: h for h in hosts}
    single = hosts[0]["name"] if len(hosts) == 1 else None
    names = _learn_node_names(place, nids)
    NODE_NAMES.update(names)
    where: dict[str, list[str]] = {}  # 서비스 → 노드 (측정 도구 위치 표시에도 쓴다)
    unplaced: list[dict] = []
    for c in cts:
        nodes = [n for n in place.get(c["name"], []) if n in by]
        if not nodes:  # 로그에 노드가 없으면 cAdvisor 가 본 노드 ID 로 보충
            ids = nids.get(c["name"], set())
            nodes = sorted({names[i] for i in ids if names.get(i) in by})
            if not nodes:
                nodes = [single] if single else []
        c["nodes"] = nodes
        where[c["name"]] = nodes
        for n in nodes:
            by[n]["containers"].append(c["name"])
        if not nodes:
            why = (
                "cAdvisor 로는 보이지만 어느 노드인지 알 수 없음"
                if c["name"] in nids
                else "로그도 측정값도 최근에 없음 (멈췄거나 아직 안 뜸)"
            )
            unplaced.append({"name": c["name"], "why": why})
    return {
        "hosts": hosts,
        "unplaced": [u["name"] for u in unplaced],
        "unplaced_why": unplaced,
        "where": where,
    }


# ── 로그 탭 ────────────────────────────────────────────────────────

KINDS = {
    "bad": '{service=~".+", level=~"error|warn"}',
    "ok": '{service=~".+", log_type!="access"} | level!~"error|warn"',
    "access": '{log_type="access"}',
}
# 알려진 무해한 로그 문구 — 로그 탭 '비정상' 에서 숨긴다.
# Loki 에는 그대로 있고, 화면의 '소음 포함' 을 켜면 보인다.
# 문구는 구체적으로 쓴다. error · timeout 같은 넓은 단어는 넣지 않는다.
NOISE: tuple[str, ...] = (
    # loki: NOC 의 조회가 시간 안에 끝나지 않아 취소될 때 Loki 가 남기는 경고
    "failed mapping AST",
    # kibana: 사용 통계를 elastic.co 로 보내려다 인터넷이 막혀 실패 (EAI_AGAIN)
    "Error pinging telemetry services",
    # mongodb: 복제 구성원 내부 계정(__system)이 다시 인증할 때 나오는 알려진 경고
    "attempted to reauthenticate as a single user",
)
NOISE_RX = "|".join(re.escape(n) for n in NOISE)


def _quiet(q: str) -> str:
    """질의의 첫 {...} 바로 뒤에 '소음 줄 제외' 필터를 붙인다 (선택자 · count_over_time 모두)."""
    j = q.find("}")
    return q if j < 0 else f"{q[: j + 1]} !~ `{NOISE_RX}`{q[j + 1 :]}"


ANSI = re.compile(r"\x1b\[[0-9;]*m")
# nginx 기본(combined) 형식 + 끝에 X-Forwarded-For 가 붙는 형식(main)
COMBINED = re.compile(
    r'^(?P<ip>\S+) \S+ \S+ \[[^\]]+\] "(?P<method>[A-Z]+) (?P<path>\S+)[^"]*" (?P<status>\d{3}) \S+'
    r'(?: "[^"]*" "(?P<ua>[^"]*)")?(?: "(?P<xff>[^"]*)")?'
)
_logs_cache: dict[str, tuple[float, dict]] = {}


def _browser(ua: str) -> str:
    ua = ua or ""
    for key, name in (
        ("Edg/", "Edge"),
        ("Chrome/", "Chrome"),
        ("Firefox/", "Firefox"),
        ("Safari/", "Safari"),
        ("curl/", "curl"),
        ("python", "Python"),
        ("locust", "Locust"),
    ):
        if key.lower() in ua.lower():
            return name
    return ua[:20] or "-"


def _line(stream: dict, ts: str, text: str, kind: str) -> dict:
    t = datetime.fromtimestamp(int(ts) / 1e9, incidents.KST).strftime("%H:%M:%S")
    text = ANSI.sub("", text).strip()
    row = {
        "t": t,
        "service": stream.get("service", "?"),
        "level": stream.get("level") or "info",
    }
    if kind == "access" or stream.get("log_type") == "access":
        row.update(access=True, **_access(stream, text))
    else:
        row["text"] = text[:300]
    return row


def _access(stream: dict, text: str) -> dict:
    """접속 로그 한 줄 → IP · 경로 · 코드 · 응답 시간 · 브라우저. JSON · nginx 기본 형식 둘 다."""
    j: dict = {}
    if text.startswith("{"):
        try:
            j = json.loads(text)
        except ValueError:
            j = {}
    if j:
        ip, ua = j.get("remote_addr", ""), j.get("user_agent", "")
        method, path, status = j.get("method", ""), j.get("uri", ""), j.get("status", "")
        ms = round(float(j["request_time"]) * 1000) if j.get("request_time") else None
        xff = j.get("x_forwarded_for", "")
    elif m := COMBINED.match(text):
        ip, method, path, status = m["ip"], m["method"], m["path"], m["status"]
        ua, xff, ms = m["ua"] or "", m["xff"] or "", None
    else:
        ip = ua = xff = method = path = status = ""
        ms = None
    # 프록시(HAProxy 등) 뒤라면 X-Forwarded-For 의 맨 앞이 실제 접속자
    real = xff.split(",")[0].strip() if xff and xff != "-" else ""
    return {
        "ip": real or ip,
        "via": ip if real else "",
        "method": method or stream.get("method", ""),
        "path": (path or stream.get("path", ""))[:80],
        "status": status or stream.get("status", ""),
        "ms": ms,
        "browser": _browser(ua),
        "text": "" if (ip or path) else text[:200],
    }


SAFE_RX = re.compile(r"^[A-Za-z0-9_.|()^$*+?\\-]{1,200}$")


def _env(selector: str) -> str:
    """NOC_LOG_FILTER (예: project="gamenuri-dev") 를 모든 로그 질의의 {...} 안에 더한다."""
    f = get_settings().noc_log_filter.strip()
    if not f:
        return selector
    head, rest = selector.split("}", 1)
    return head + ", " + f + "}" + rest


def _narrow(selector: str, service: str, node: str, env: bool = True) -> str:
    """{...} 안에 service · node 조건을 더한다 (상세 창: 그 구성요소 · 그 노드의 로그만)."""
    if env:
        selector = _env(selector)
    extra = []
    if service and SAFE_RX.match(service):
        extra.append(f'service=~"{service}"')
    if node and re.match(r"^[A-Za-z0-9_.-]{1,60}$", node):
        extra.append(f'node="{node}"')
    if not extra:
        return selector
    head, rest = selector.split("}", 1)
    return head + ", " + ", ".join(extra) + "}" + rest


ERR_PER_MIN = 10  # Loki 경보 LogErrorBurst 와 같은 기준 (1분 10줄)
# 모니터링 도구 자신은 평소에도 에러 줄이 잦다 (취소된 질의 등) → 기준을 높게
ERR_PER_MIN_MON = 60
MON_SERVICES = re.compile(
    r"^(loki|alloy|prometheus|grafana|alertmanager|cadvisor|.*-exporter|pushgateway)$"
)
_err: dict = {"at": 0.0, "by": {}}


async def error_rate() -> dict[str, int]:
    """서비스별 최근 1분 에러 로그 줄 수 (5초 캐시). 경보가 울리기 전에도 화면이 바로 바뀌게."""
    url = get_settings().loki_url
    if not url or time.time() - _err["at"] < 5:
        return _err["by"]
    q = _quiet(_env_metric('sum by (service) (count_over_time({level="error"}[1m]))'))
    try:
        # 짧게 끊으면 Loki 가 '취소된 질의' 에러를 남기고 그게 다시 세어진다 → 넉넉히
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(f"{url}/loki/api/v1/query", params={"query": q})
            r.raise_for_status()
        _err["by"] = {
            x["metric"].get("service", "?"): round(float(x["value"][1]))
            for x in r.json()["data"]["result"]
        }
    except Exception:  # noqa: BLE001 — 못 읽으면 지난 값
        pass
    _err["at"] = time.time()
    return _err["by"]


def _env_metric(q: str) -> str:
    """집계 질의 안의 첫 {...} 에 환경 필터를 더한다."""
    i = q.find("{")
    j = q.find("}", i)
    return q if i < 0 or j < 0 else q[:i] + _env(q[i : j + 1]) + q[j + 1 :]


async def logs(
    kind: str, service: str = "", node: str = "", limit: int = 60, noise: bool = False
) -> dict:
    """로그 탭: 1시간 집계 + 고른 종류의 최근 줄 (3초 캐시). service · node 로 좁힐 수 있다.

    noise=False(기본)면 NOISE 의 알려진 무해한 줄을 '비정상' 줄 · 오류 집계에서 뺀다.
    몇 줄 뺐는지는 hidden.
    """
    kind = kind if kind in KINDS else "bad"
    hide = not noise
    key = f"{kind}|{service}|{node}|{limit}|{hide}"
    if (hit := _logs_cache.get(key)) and time.time() - hit[0] < 3:
        return hit[1]
    url = get_settings().loki_url
    if not url:
        return {"error": "Loki 주소(LOKI_URL)가 설정되지 않았습니다."}
    now = int(time.time())
    agg_key = f"agg|{hide}"
    agg_hit = _logs_cache.get(agg_key)
    fresh_agg = agg_hit and time.time() - agg_hit[0] < 30  # 1시간 집계는 무거워서 30초에 한 번
    metric_q = {
        "levels": 'sum by (level) (count_over_time({service=~".+"}[1h]))',
        "codes": 'sum by (status_class) (count_over_time({log_type="access"}[1h]))',
        "err_svc": 'topk(5, sum by (service) (count_over_time({level="error"}[1h])))',
        # JSON 이면 "remote_addr":"…", nginx 기본 형식이면 줄 맨 앞이 IP
        "ips": "topk(6, sum by (remote_addr) (count_over_time("
        '{log_type="access"} | regexp `(?:"remote_addr":"|^)(?P<remote_addr>[0-9a-fA-F:.]{3,})`'
        " [1h])))",
        # 숨긴 소음 줄 수 (화면에 '소음 N줄 숨김'). 소음 포함이면 0
        "hidden": (
            f'sum(count_over_time({{service=~".+", level=~"error|warn"}} |~ `{NOISE_RX}` [1h]))'
            if hide
            else "vector(0)"
        ),
    }
    # 오류 · 정상 로그 집계만 환경 필터. 접속 기록(상태 코드 · IP)은 이 VM 으로 들어온 접속 전부
    metric_q = {
        k: (q if k in ("codes", "ips", "hidden") else _env_metric(q)) for k, q in metric_q.items()
    }
    if metric_q["hidden"].startswith("sum("):
        metric_q["hidden"] = _env_metric(metric_q["hidden"])
    if hide:  # 오류 · 경고 집계에서 알려진 소음 제외
        for k in ("levels", "err_svc"):
            metric_q[k] = _quiet(metric_q[k])
    async with httpx.AsyncClient(timeout=20) as client:

        async def instant(q: str) -> list[dict]:
            try:
                r = await client.get(f"{url}/loki/api/v1/query", params={"query": q})
                r.raise_for_status()
                return r.json()["data"]["result"]
            except Exception:  # noqa: BLE001
                return []

        async def lines() -> list[dict] | str:
            q = _narrow(KINDS[kind], service, node, env=kind != "access")
            if hide and kind == "bad":
                q = _quiet(q)
            try:
                r = await client.get(
                    f"{url}/loki/api/v1/query_range",
                    params={
                        "query": q,
                        "start": f"{now - 3600}000000000",
                        "limit": min(max(limit, 1), 200),
                        "direction": "backward",
                    },
                )
                r.raise_for_status()
            except Exception as e:  # noqa: BLE001
                return f"Loki 조회 실패 ({type(e).__name__})"
            rows = [
                (ts, st["stream"], text)
                for st in r.json()["data"]["result"]
                for ts, text in st["values"]
            ]
            rows.sort(key=lambda x: x[0], reverse=True)
            return [_line(st, ts, text, kind) for ts, st, text in rows[:limit]]

        if fresh_agg:
            results = [*agg_hit[1], await lines()]
        else:
            results = await asyncio.gather(*(instant(q) for q in metric_q.values()), lines())
            _logs_cache[agg_key] = (time.time(), list(results[:-1]))
    agg = dict(zip(metric_q, results[:-1], strict=True))
    val = lambda r: round(float(r["value"][1]))  # noqa: E731
    levels: Counter[str] = Counter()
    for r in agg["levels"]:
        lv = r["metric"].get("level") or "info"
        levels["error" if lv == "error" else "warn" if lv == "warn" else "ok"] += val(r)
    out = {
        "kind": kind,
        "levels": dict(levels),
        "codes": {r["metric"].get("status_class", "?"): val(r) for r in agg["codes"]},
        "err_svc": [
            {"service": r["metric"].get("service", "?"), "n": val(r)} for r in agg["err_svc"]
        ],
        "ips": [{"ip": r["metric"].get("remote_addr", "?"), "n": val(r)} for r in agg["ips"]],
        "hidden": sum(val(r) for r in agg["hidden"]),
        "noise": noise,
        "lines": results[-1] if isinstance(results[-1], list) else [],
        "error": results[-1] if isinstance(results[-1], str) else "",
    }
    out["err_svc"].sort(key=lambda x: -x["n"])
    out["ips"].sort(key=lambda x: -x["n"])
    if len(_logs_cache) > 50:
        keep = {k: v for k, v in _logs_cache.items() if k.startswith("agg|")}
        _logs_cache.clear()
        _logs_cache.update(keep)
    _logs_cache[key] = (time.time(), out)
    return out
