import json

from ai_monitor import noc_more


def _row(labels: dict, v: float) -> dict:
    return {"metric": labels, "value": [0, str(v)]}


def test_services_err_ratio_and_missing():
    m = {k: [] for k in noc_more.QUERIES}
    m["svc_up"] = [_row({"service": "user"}, 1)]
    m["svc_all"] = [_row({"service": "user"}, 2)]
    m["svc_rps"] = [_row({"service": "user"}, 10)]
    m["svc_err"] = [_row({"service": "user"}, 0.5)]
    out = {s["id"]: s for s in noc_more._services(m)}
    assert out["user"]["up"] == 1 and out["user"]["total"] == 2
    assert abs(out["user"]["err"] - 0.05) < 1e-9
    assert out["game"]["rps"] is None and out["game"]["err"] is None


def test_ops_budget_and_db_roles():
    m = {k: None for k in noc_more.QUERIES}
    m["budget_err"] = [_row({}, 0.001)]
    m["mysql_ro"] = [_row({"instance": "pr"}, 0), _row({"instance": "re"}, 1)]
    o = noc_more._ops(m)
    assert abs(o["budget_left"] - 0.8) < 1e-9
    assert o["mysql"]["primary"] == 1 and o["mysql"]["replica"] == 1


def test_access_line_parsed():
    text = json.dumps(
        {
            "remote_addr": "10.0.0.7",
            "method": "GET",
            "uri": "/api/games",
            "status": "502",
            "request_time": "0.123",
            "user_agent": "Mozilla/5.0 Chrome/120 Safari/537",
        }
    )
    row = noc_more._line(
        {"service": "gateway", "log_type": "access"}, "1765350000000000000", text, "access"
    )
    assert row["ip"] == "10.0.0.7" and row["status"] == "502" and row["ms"] == 123
    assert row["browser"] == "Chrome"


def test_plain_line_strips_ansi():
    row = noc_more._line(
        {"service": "api", "level": "error"}, "1765350000000000000", "\x1b[31mboom\x1b[0m", "bad"
    )
    assert row["text"] == "boom" and row["level"] == "error"


def test_access_line_nginx_combined():
    text = (
        '10.20.0.2 - - [10/Dec/2026:08:38:21 +0000] "GET /api/games?size=6 HTTP/1.1" 200 832 '
        '"http://192.168.56.210/" "Mozilla/5.0 (Windows NT 10.0) Chrome/158.0 Safari/537.36" "-"'
    )
    row = noc_more._line(
        {"service": "frontend", "log_type": "access"}, "1765350000000000000", text, "access"
    )
    assert row["ip"] == "10.20.0.2" and row["path"] == "/api/games?size=6"
    assert row["status"] == "200" and row["browser"] == "Chrome" and row["method"] == "GET"


def test_access_line_forwarded_for_is_real_client():
    text = (
        '10.20.0.2 - - [10/Dec/2026:08:38:21 +0000] "GET / HTTP/1.1" 200 1 "-" "curl/8.18.0" '
        '"203.0.113.7, 10.20.0.9"'
    )
    row = noc_more._line(
        {"service": "frontend", "log_type": "access"}, "1765350000000000000", text, "access"
    )
    assert row["ip"] == "203.0.113.7" and row["via"] == "10.20.0.2" and row["browser"] == "curl"


def test_narrow_adds_service_and_node_filters():
    q = noc_more._narrow('{service=~".+", level=~"error|warn"}', "^(api|user-svc)$", "data3")
    assert q == '{service=~".+", level=~"error|warn", service=~"^(api|user-svc)$", node="data3"}'
    assert noc_more._narrow('{a="b"}', 'x"} or {', "") == '{a="b"}'  # 이상한 값은 무시


def test_infra_places_containers_by_log_node(monkeypatch):
    import asyncio

    async def fake_instant(_client, q):
        if q.startswith("up"):
            return [_row({"instance": "app1"}, 1), _row({"instance": "data3"}, 0)]
        return [_row({"instance": "app1"}, 40)]

    async def fake_place():
        return {"user-svc": ["app1"], "mariadb-re": ["data3"]}

    monkeypatch.setattr(noc_more.prom, "instant", fake_instant)
    monkeypatch.setattr(noc_more, "_placement", fake_place)
    cts = [{"name": "user-svc"}, {"name": "mariadb-re"}, {"name": "collector-igdb"}]
    out = asyncio.run(noc_more.infra(cts))
    hosts = {h["name"]: h for h in out["hosts"]}
    assert hosts["app1"]["containers"] == ["user-svc"] and hosts["data3"]["up"] == 0
    assert out["unplaced"] == ["collector-igdb"] and cts[0]["nodes"] == ["app1"]


def test_infra_places_silent_containers_by_cadvisor_node_id(monkeypatch):
    """로그를 안 남기는 컨테이너도 cAdvisor 의 노드 ID 로 노드를 알아낸다."""
    import asyncio

    async def fake_instant(_client, q):
        if q.startswith("up"):
            return [_row({"instance": "app1"}, 1), _row({"instance": "data1"}, 1)]
        if "swarm_node_id" in q:
            svc = "container_label_com_docker_swarm_service_name"
            nid = "container_label_com_docker_swarm_node_id"
            return [
                _row({svc: "gamenuri_user-svc", nid: "N-APP"}, 1),
                _row({svc: "gamenuri_mysqld-exporter-pr", nid: "N-DATA"}, 1),
                _row({svc: "gamenuri_mariadb-pr", nid: "N-DATA"}, 1),
                _row({svc: "gamenuri_lonely", nid: "N-UNKNOWN"}, 1),
            ]
        return [_row({"instance": "app1"}, 40)]

    async def fake_place():  # 로그에는 user-svc 와 mariadb-pr 만 있다
        return {"user-svc": ["app1"], "mariadb-pr": ["data1"]}

    monkeypatch.setattr(noc_more.prom, "instant", fake_instant)
    monkeypatch.setattr(noc_more, "_placement", fake_place)
    cts = [{"name": n} for n in ("user-svc", "mariadb-pr", "mysqld-exporter-pr", "lonely", "gone")]
    out = asyncio.run(noc_more.infra(cts))
    hosts = {h["name"]: h for h in out["hosts"]}
    assert "mysqld-exporter-pr" in hosts["data1"]["containers"]  # 로그 없이 노드 ID 로 찾음
    assert out["where"]["mysqld-exporter-pr"] == ["data1"]
    why = {u["name"]: u["why"] for u in out["unplaced_why"]}
    assert set(why) == {"lonely", "gone"}
    assert "cAdvisor" in why["lonely"] and "최근에 없음" in why["gone"]


def test_learn_node_names_needs_one_node_one_id():
    place = {"a": ["app1"], "b": ["app1", "app2"], "c": ["data1"]}
    nids = {"a": {"X"}, "b": {"X", "Y"}, "c": {"Z", "W"}}
    # a 만 짝이 분명하다 (b · c 는 노드나 ID 가 둘 이상이라 추측하지 않는다)
    assert noc_more._learn_node_names(place, nids) == {"X": "app1"}


def test_log_env_filter(monkeypatch):
    s = noc_more.get_settings()
    monkeypatch.setattr(s, "noc_log_filter", 'project="gamenuri-dev"')
    q = noc_more._env_metric('sum by (service) (count_over_time({level="error"}[1h]))')
    assert q == 'sum by (service) (count_over_time({level="error", project="gamenuri-dev"}[1h]))'
    assert (
        noc_more._narrow('{log_type="access"}', "", "")
        == '{log_type="access", project="gamenuri-dev"}'
    )


def test_access_logs_skip_env_filter(monkeypatch):
    s = noc_more.get_settings()
    monkeypatch.setattr(s, "noc_log_filter", 'project="gamenuri-dev"')
    assert noc_more._narrow('{log_type="access"}', "", "", env=False) == '{log_type="access"}'


# ── 알려진 소음 숨기기 ──────────────────────────────────────────────

REAL_NOISE = [  # 운영 NOC 로그 탭에서 실제로 보인 줄 (12/17)
    "ts=2026-12-17T00:36:06.648Z caller=spanlogger.go:152 middleware=QueryShard.astMapperware "
    'level=warn msg="failed mapping AST" err="context canceled"',
    "[WARN ][plugins.securitySolution.telemetry_events.sender] Error pinging telemetry services "
    "Error: getaddrinfo EAI_AGAIN telemetry.elastic.co",
    '{"s":"W","c":"ACCESS","msg":"Client has attempted to reauthenticate as a single user",'
    '"attr":{"user":{"user":"__system","db":"local"}}}',
]
REAL_ERRORS = [  # 진짜 오류는 가려지면 안 된다
    "ERROR connection refused to mariadb-pr:3306",
    "java.net.SocketTimeoutException: Read timed out",
    'level=error msg="context canceled" while writing chunk',  # AST 문구가 없는 취소는 남긴다
    "Error pinging database",  # telemetry 문구가 아닌 비슷한 오류
    '{"msg":"Authentication failed","user":"app"}',
]


def test_noise_patterns_match_known_lines_only():
    import re

    rx = re.compile(noc_more.NOISE_RX)
    assert all(rx.search(line) for line in REAL_NOISE)
    assert not any(rx.search(line) for line in REAL_ERRORS)


def test_noise_has_no_broad_words():
    broad = {"error", "warn", "timeout", "refused", "denied", "failed", "canceled", "exception"}
    assert not any(n.strip().lower() in broad for n in noc_more.NOISE)


def test_quiet_adds_filter_after_first_selector():
    sel = noc_more._quiet('{service=~".+", level=~"error|warn"}')
    assert sel.startswith('{service=~".+", level=~"error|warn"} !~ `')
    m = noc_more._quiet('topk(5, sum by (service) (count_over_time({level="error"}[1h])))')
    assert '{level="error"} !~ `' in m and m.endswith("[1h])))")
    assert noc_more._quiet("vector(0)") == "vector(0)"  # 선택자가 없으면 그대로


class _Resp:
    def __init__(self, result):
        self._result = result

    def raise_for_status(self):
        pass

    def json(self):
        return {"data": {"result": self._result}}


def _fake_client(queries: list[str]):
    class _C:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None):
            q = (params or {}).get("query", "")
            queries.append(q)
            if "|~" in q:  # 숨긴 소음 줄 수
                return _Resp([_row({}, 7)])
            return _Resp([])

    return _C


def _run_logs(monkeypatch, **kw):
    import asyncio

    queries: list[str] = []
    s = noc_more.get_settings()
    monkeypatch.setattr(s, "loki_url", "http://loki:3100")
    monkeypatch.setattr(s, "noc_log_filter", "")
    monkeypatch.setattr(noc_more.httpx, "AsyncClient", _fake_client(queries))
    noc_more._logs_cache.clear()
    out = asyncio.run(noc_more.logs("bad", **kw))
    return out, queries


def test_logs_hide_known_noise_by_default(monkeypatch):
    out, queries = _run_logs(monkeypatch)
    lines_q = next(q for q in queries if q.startswith("{") and "level=~" in q)
    assert "!~ `" in lines_q  # 줄 목록에서 제외
    assert any("sum by (level)" in q and "!~ `" in q for q in queries)  # 집계에서도 제외
    assert any("topk(5" in q and "!~ `" in q for q in queries)
    assert out["hidden"] == 7 and out["noise"] is False


def test_logs_include_noise_when_asked(monkeypatch):
    out, queries = _run_logs(monkeypatch, noise=True)
    assert not any("!~ `" in q for q in queries)  # 아무 질의에도 소음 필터가 없다
    assert out["hidden"] == 0 and out["noise"] is True


def test_error_rate_excludes_noise(monkeypatch):
    import asyncio

    queries: list[str] = []
    s = noc_more.get_settings()
    monkeypatch.setattr(s, "loki_url", "http://loki:3100")
    monkeypatch.setattr(s, "noc_log_filter", "")
    monkeypatch.setattr(noc_more.httpx, "AsyncClient", _fake_client(queries))
    noc_more._err.update({"at": 0.0, "by": {}})
    asyncio.run(noc_more.error_rate())
    assert queries and "!~ `" in queries[0]
