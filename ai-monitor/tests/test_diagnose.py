import asyncio

import pytest
from ai_monitor import diagnose, report
from ai_monitor.actions import Proposal
from ai_monitor.config import get_settings


def _v(value: float, **labels: str) -> dict:
    return {"metric": labels, "value": [0, str(value)]}


def _fake_prom(values: dict[str, list[dict]]):  # noqa: ANN202
    async def instant(_client, query: str) -> list[dict]:  # noqa: ANN001
        for key, result in values.items():
            if key in query:
                return result
        return []

    return instant


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("ACTION_MODE", "compose")
    monkeypatch.setenv("ACTION_SERVICES", "api,elasticsearch-x,refiner")
    monkeypatch.setenv("ACTION_LOCAL_NODE", "dev-vm")
    monkeypatch.setenv("PATH_BACKENDS", "api")
    yield
    get_settings.cache_clear()


def _health(code: int, body: dict):  # noqa: ANN202
    async def get(_client, _url: str) -> tuple[int, dict]:  # noqa: ANN001
        return code, body

    return get


HEALTHY = {"db_write": "ok", "db_read": "ok", "valkey": "ok", "es": "ok"}


def test_all_normal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        diagnose.prom,
        "instant",
        _fake_prom(
            {
                'mode="idle"': [_v(0.2, instance="dev-vm")],
                "MemAvailable": [_v(0.4, instance="dev-vm")],
                "predict_linear": [_v(5e10, instance="dev-vm")],
                "node_filesystem_avail_bytes": [_v(0.3, instance="dev-vm")],
                "errs_total": [_v(0, instance="dev-vm")],
                "bytes_total": [_v(1.2, instance="dev-vm")],
            }
        ),
    )
    monkeypatch.setattr(diagnose, "_get", _health(200, HEALTHY))
    d = asyncio.run(diagnose.run())
    assert d.status == diagnose.OK and d.headline == "정상 작동 중"
    assert [i.name for i in d.resources] == ["CPU", "메모리", "디스크", "네트워크"]
    assert d.findings == [] and d.proposals == []
    assert d.data_path[0].status == diagnose.NA  # Kafka exporter 없는 개발 환경
    text = report.text(d, report.title_for(d), "", None)
    assert "🟢 겜누리 정상 작동 중" in text and "조치할 것이 없습니다" in text


def test_memory_and_disk_problem_proposes_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        diagnose.prom,
        "instant",
        _fake_prom(
            {
                'mode="idle"': [_v(0.3, instance="dev-vm")],
                "MemAvailable": [_v(0.95, instance="dev-vm")],
                "predict_linear": [_v(-1, instance="dev-vm")],
                "node_filesystem_avail_bytes": [_v(0.85, instance="dev-vm")],
                "errs_total": [_v(0, instance="dev-vm")],
                "bytes_total": [_v(1, instance="dev-vm")],
                "working_set": [_v(2.1e9, container_label_com_docker_compose_service="api")],
            }
        ),
    )
    monkeypatch.setattr(diagnose, "_get", _health(200, HEALTHY | {"es": "down"}))
    d = asyncio.run(diagnose.run())
    assert d.status == diagnose.CRIT
    assert "메모리" in d.headline and "디스크" in d.headline
    assert Proposal("restart", "api") in d.proposals
    assert Proposal("disk_cleanup", "dev-vm") in d.proposals
    assert any("Elasticsearch" in f for f in d.findings)
    blocks = report.blocks(d, report.title_for(d), "", None)
    assert blocks[0]["type"] == "header" and "🔴" in blocks[0]["text"]["text"]
    assert len(blocks[3]["fields"]) == 4


def test_backend_down_is_critical(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(diagnose.prom, "instant", _fake_prom({}))
    monkeypatch.setattr(diagnose, "_get", _health(0, {}))
    d = asyncio.run(diagnose.run())
    backend = next(i for i in d.request_path if i.name == "백엔드")
    assert backend.status == diagnose.CRIT and Proposal("restart", "api") in d.proposals


def test_path_skip_marks_es_excluded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH_SKIP", "es")
    get_settings.cache_clear()
    monkeypatch.setattr(diagnose.prom, "instant", _fake_prom({}))
    monkeypatch.setattr(diagnose, "_get", _health(200, HEALTHY | {"es": "down"}))
    d = asyncio.run(diagnose.run())
    es = next(i for i in d.request_path if i.name == "Elasticsearch")
    assert es.status == diagnose.NA and not any("Elasticsearch" in f for f in d.findings)
