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
    html = asyncio.run(main.noc_page())
    assert "겜<b>누리</b>" in html and "/data" in html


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
