"""현업 운영 장치: 런북 링크 · Watchdog · 잠시 끄기 · 배포 지표."""

import asyncio

import pytest
from ai_monitor import main, ops, ops_guard, watch
from ai_monitor.config import get_settings


def test_runbook_link_only_when_base_url_set(monkeypatch: pytest.MonkeyPatch) -> None:
    assert ops_guard.runbook_line("BackendServiceDown") == ""
    monkeypatch.setenv("RUNBOOK_BASE_URL", "https://git.example/docs/runbooks/alerts.md")
    get_settings.cache_clear()
    assert ops_guard.runbook_url("BackendServiceDown").endswith("alerts.md#backendservicedown")
    assert "BackendServiceDown 런북" in ops_guard.runbook_line("BackendServiceDown")


def test_alert_section_has_runbook(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RUNBOOK_BASE_URL", "https://git.example/rb.md")
    get_settings.cache_clear()
    text = main.alert_section({"labels": {"alertname": "ValkeyDown"}, "annotations": {}})
    assert "rb.md#valkeydown" in text


def test_mute_target_picks_one_subject() -> None:
    t = ops_guard.mute_target({"alertname": "NodeDiskLow", "instance": "n1", "severity": "x"})
    assert t == {"kind": "alertmanager", "matchers": {"alertname": "NodeDiskLow", "instance": "n1"}}


def test_silence_posts_to_alertmanager(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict = {}

    class Resp:
        def raise_for_status(self) -> None: ...

        def json(self) -> dict:
            return {"silenceID": "abc12345-xyz"}

    class Client:
        def __init__(self, **_k) -> None: ...  # noqa: ANN003

        async def __aenter__(self):  # noqa: ANN204
            return self

        async def __aexit__(self, *a) -> None: ...  # noqa: ANN002

        async def post(self, url: str, json: dict) -> Resp:
            seen["url"], seen["body"] = url, json
            return Resp()

    monkeypatch.setattr(ops_guard.httpx, "AsyncClient", Client)
    sid = asyncio.run(ops_guard.silence({"alertname": "ValkeyDown"}, 60, "U1"))
    assert sid.startswith("abc12345")
    assert seen["url"].endswith("/api/v2/silences")
    assert seen["body"]["matchers"][0] == {
        "name": "alertname",
        "value": "ValkeyDown",
        "isRegex": False,
        "isEqual": True,
    }
    assert seen["body"]["createdBy"] == "slack:U1"


def test_watch_mute() -> None:
    assert not watch.muted()
    watch.mute(60)
    assert watch.muted()
    watch.mute(0)


def test_metrics_heartbeat_and_deploys() -> None:
    ops_guard.heartbeat()
    ops.record_deploy("price-svc", 'v1"bad')
    text = asyncio.run(main.metrics())
    assert "ai_monitor_heartbeat_age_seconds 0" in text
    assert 'ai_monitor_deploy_timestamp_seconds{service="price-svc",version="v1bad"}' in text
