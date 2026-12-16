"""직접 만든 관제 화면: /noc 페이지 · /noc/data 집계."""

import asyncio

import pytest
from ai_monitor import diagnose, main, noc, prom
from ai_monitor.diagnose import CRIT, OK, Diagnosis, Item


def _fake(values: dict[str, float]):  # noqa: ANN202
    async def instant(_client, query: str) -> list[dict]:  # noqa: ANN001
        for key, q in noc.QUERIES.items():
            if q == query and key in values:
                if key == "alerts":
                    return values[key]
                return [{"metric": {}, "value": [0, str(values[key])]}]
        return []

    return instant


def test_page_served() -> None:
    html = asyncio.run(main.noc_page()).body.decode()
    assert "겜누리 서비스 관제상황판" in html and "/data" in html


def test_flow_marks_failed_station_and_alert(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> Diagnosis:
        return Diagnosis(
            request_path=[Item("프론트", OK, "응답 정상"), Item("백엔드", CRIT, "0/5 응답")],
            data_path=[Item("Kafka", OK, "브로커 3/3")],
        )

    noc._cache.update(at=0.0, data=None)
    monkeypatch.setattr(diagnose, "run", run)
    alerts = [{"metric": {"alertname": "ValkeyDown", "severity": "critical", "service": "valkey"}}]
    monkeypatch.setattr(
        prom, "instant", _fake({"mysql": 1, "valkey": 0, "rps": 4.2, "alerts": alerts})
    )
    d = asyncio.run(noc.data())
    assert d["level"] == "crit"
    assert d["flow"]["backend"]["status"] == CRIT and d["flow"]["backend"]["detail"] == "0/5 응답"
    assert d["flow"]["front"]["status"] == OK
    assert d["flow"]["mariadb"]["status"] == OK
    assert d["flow"]["valkey"]["status"] == CRIT
    assert d["flow"]["mongo"]["status"] == "na"  # 지표가 없으면 회색
    assert d["alerts"][0]["name"] == "Valkey 다운"
    assert d["kpi"]["rps"] == 4.2


def test_containers_marks_stopped_booting_and_short_names(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 1_000_000.0
    monkeypatch.setattr(noc.time, "time", lambda: now)
    data = {
        "seen": {
            "gamenuri-dev-api-1": now - 120,
            "gamenuri-dev-valkey-1": now,
            "gamenuri-dev-loki-1": now,
        },
        "running": {"gamenuri-dev-valkey-1": 1, "gamenuri-dev-loki-1": 1},
        "cpu": {"gamenuri-dev-valkey-1": 0.031},
        "mem": {"gamenuri-dev-valkey-1": 50 * 2**20},
        "limit": {},
        "uptime": {"gamenuri-dev-valkey-1": 12, "gamenuri-dev-loki-1": 9000},
        "expected": {},
    }
    queries = noc._ct_queries()

    async def instant(_client, query: str) -> list[dict]:  # noqa: ANN001
        key = next(k for k, q in queries.items() if q == query)
        return [{"metric": {"svc": s}, "value": [0, str(v)]} for s, v in data[key].items()]

    monkeypatch.setattr(prom, "instant", instant)
    cts = {c["name"]: c for c in asyncio.run(noc.containers())}
    assert cts["api"]["status"] == CRIT and cts["api"]["note"] == "멈춤 2분 전"
    assert cts["api"]["group"] == "API"
    assert cts["valkey"]["boot"] == 12 and cts["valkey"]["cpu"] == 3.1
    assert cts["loki"]["status"] == OK and cts["loki"]["boot"] is None
    assert cts["loki"]["group"] == "모니터링"


def test_page_version_and_no_cache():
    from ai_monitor import noc
    from ai_monitor.main import app
    from fastapi.testclient import TestClient

    v = noc.page_version()
    assert len(v) == 10 and v == noc.page_version()
    r = TestClient(app).get("/noc")
    assert r.headers["cache-control"] == "no-store"


def test_apply_containers_counts_and_dead():
    from ai_monitor import noc

    flow = {
        k: {"label": n, "sub": s, "status": "na", "detail": ""} for k, (n, s) in noc.NODES.items()
    }
    cts = [
        {"name": "kafka1", "status": "ok", "running": 1, "want": 1, "note": ""},
        {"name": "kafka2", "status": "crit", "running": 0, "want": 1, "note": "멈춤 2분 전"},
        {"name": "kafka-connect", "status": "ok", "running": 1, "want": 1, "note": ""},
        {"name": "collector-igdb", "status": "na", "running": 0, "want": None, "note": "대기"},
    ]
    noc._apply_containers(flow, cts)
    assert flow["kafka"]["count"] == "1/2 실행" and flow["kafka"]["status"] == "warn"
    assert "kafka2" in flow["kafka"]["detail"]
    assert flow["connect"]["status"] == "ok"
    assert flow["collector"]["status"] == "na" and flow["collector"]["count"] == "작업 1개 대기"


def test_apply_more_exporter_vip_jobs_kafka():
    from ai_monitor import noc

    flow = {
        k: {"label": n, "sub": s, "status": "ok", "detail": ""} for k, (n, s) in noc.NODES.items()
    }
    flow["kafka"]["count"] = "5/5 실행"
    more = {
        "exporters": [{"node": "mariadb", "name": "mysqld-exporter", "up": False}],
        "kafka": {"brokers": 2, "want": 3},
        "probes": [
            {"job": "blackbox-vip", "name": "Swarm 입구 VIP .243", "own": "true", "ok": False},
            {"job": "blackbox-vip", "name": "Single 입구 VIP .244", "own": "false", "ok": False},
        ],
        "jobs": [{"name": "collector-igdb", "late": True, "ago": 140000}],
    }
    noc._apply_more(flow, more)
    assert flow["mariadb"]["status"] == "warn" and "mysqld-exporter" in flow["mariadb"]["detail"]
    assert (
        flow["kafka"]["count"] == "브로커 2/3, 노드 5/5 실행" and flow["kafka"]["status"] == "warn"
    )
    assert flow["entry"]["status"] == "crit" and ".243" in flow["entry"]["detail"]
    assert flow["collector"]["status"] == "warn" and "collector-igdb" in flow["collector"]["detail"]


def test_apply_errors_marks_node_warn():
    from ai_monitor import noc

    flow = {
        k: {"label": n, "sub": s, "status": "ok", "detail": ""} for k, (n, s) in noc.NODES.items()
    }
    noc._apply_errors(flow, {"api": 32, "loki": 3})
    assert flow["backend"]["status"] == "warn" and "32줄" in flow["backend"]["detail"]
    assert flow["loki"]["status"] == "ok"  # 기준(10줄) 아래


def test_apply_5xx_levels():
    from ai_monitor import noc

    def fresh():
        return {
            k: {"label": n, "sub": s, "status": "ok", "detail": ""}
            for k, (n, s) in noc.NODES.items()
        }

    f = fresh()
    noc._apply_5xx(f, 7.0, 0.374, [{"name": "user-svc", "err": 0.37}])
    assert f["backend"]["status"] == "crit" and "37%" in f["backend"]["detail"]
    f = fresh()
    noc._apply_5xx(f, 7.0, 0.08, [])
    assert f["backend"]["status"] == "warn"
    f = fresh()
    noc._apply_5xx(f, 0.05, 0.9, [])  # 요청이 거의 없으면 판단 안 함
    assert f["backend"]["status"] == "ok"


def test_group_alerts_merges_same_alert():
    from ai_monitor import noc

    rows = [
        {"metric": {"alertname": "BackendHigh5xx", "severity": "critical", "service": s}}
        for s in ["user", "game", "price"]
    ] + [{"metric": {"alertname": "MariaDBDown", "severity": "critical", "instance": "mariadb"}}]
    out = noc._group_alerts(rows)
    assert len(out) == 2
    b = next(a for a in out if a["name"] == "백엔드 5xx 급증")
    assert b["target"] == "user, game, price"


def test_monitoring_tools_need_more_error_lines():
    from ai_monitor import noc

    flow = {
        k: {"label": n, "sub": s, "status": "ok", "detail": ""} for k, (n, s) in noc.NODES.items()
    }
    noc._apply_errors(flow, {"loki": 10, "api": 10})
    assert flow["loki"]["status"] == "ok"  # 모니터링 도구는 60줄부터
    assert flow["backend"]["status"] == "warn"


def test_writes_only_from_internal_network():
    from ai_monitor import main

    assert (
        main._internal("10.20.50.7")
        and main._internal("172.30.10.1")
        and main._internal("127.0.0.1")
    )
    assert not main._internal("192.168.56.1")  # 관리자 PC: 화면은 보되 POST 는 거절
    assert main._internal("testclient")


def test_short_names_for_compose_and_run_containers() -> None:
    assert noc._short("gamenuri-compose-refiner-1") == "refiner"
    assert noc._short("gamenuri-compose-kafka-connect-1") == "kafka-connect"
    assert noc._short("gamenuri-compose-collector-igdb-run-db13a6ffd3bf") == "collector-igdb"
    assert noc._short("gamenuri-dev-api-1") == "api"
    assert noc._short("gamenuri_user-svc") == "user-svc"


def test_compose_run_job_container_is_waiting_not_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 1_000_000.0
    monkeypatch.setattr(noc.time, "time", lambda: now)
    run = "gamenuri-compose-collector-steam-players-run-6ff0fd230423"
    data = {
        "seen": {run: now - 60, "gamenuri-compose-refiner-1": now - 300},
        "running": {},
        "cpu": {},
        "mem": {},
        "limit": {},
        "uptime": {},
        "expected": {},
    }
    queries = noc._ct_queries()

    async def instant(_client, query: str) -> list[dict]:  # noqa: ANN001
        key = next(k for k, q in queries.items() if q == query)
        return [{"metric": {"svc": s}, "value": [0, str(v)]} for s, v in data[key].items()]

    monkeypatch.setattr(prom, "instant", instant)
    cts = {c["name"]: c for c in asyncio.run(noc.containers())}
    assert cts["collector-steam-players"]["status"] == noc.NA
    assert cts["collector-steam-players"]["note"] == "대기 (1분 전 실행)"
    assert cts["refiner"]["status"] == CRIT  # 작업이 아닌 서비스는 그대로 멈춤
