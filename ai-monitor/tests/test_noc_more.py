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
