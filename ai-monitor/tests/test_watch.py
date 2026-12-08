import asyncio

import pytest
from ai_monitor import diagnose, main, watch
from ai_monitor.config import get_settings
from ai_monitor.diagnose import CRIT, OK, WARN, Diagnosis, Item


@pytest.fixture(autouse=True)
def reset(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("WATCH_CONFIRM", "2")
    monkeypatch.setenv("WATCH_REMIND_MIN", "30")
    watch._state.update(problems={}, streak=0, pending={}, alerted_at=0.0)
    yield
    get_settings.cache_clear()


def test_decide() -> None:
    assert watch.decide({}, {}, 0, 0) == ""
    assert watch.decide({"메모리": WARN}, {}, 0, 0) == "alert"
    assert watch.decide({"메모리": CRIT}, {"메모리": WARN}, 0, 0) == "alert"  # 악화
    assert watch.decide({"메모리": WARN}, {"메모리": WARN}, 0, 60) == ""  # 그대로
    assert watch.decide({"메모리": WARN}, {"메모리": WARN}, 0, 1800) == "remind"
    assert watch.decide({}, {"메모리": WARN}, 0, 0) == "recovered"


def test_tick_confirms_then_alerts_then_recovers(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple] = []
    state = {"mem": WARN}

    async def fake_run() -> Diagnosis:
        return Diagnosis(resources=[Item("메모리", state["mem"], "최대 85% (dev-vm)")])

    async def fake_send(text, proposals, fingerprint="", resolved=False, **kw):  # noqa: ANN001, ANN003, ANN202
        sent.append((text, resolved))

    async def no_ai(*_a):  # noqa: ANN002, ANN202
        return None

    monkeypatch.setattr(diagnose, "run", fake_run)
    monkeypatch.setattr(main, "send", fake_send)
    monkeypatch.setattr(main, "_ai_once", no_ai)

    assert asyncio.run(watch.tick()) == ""  # 1번째: 확인 대기
    assert asyncio.run(watch.tick()) == "alert"  # 2번 연속 → 알림
    assert asyncio.run(watch.tick()) == ""  # 같은 상태 → 조용히
    state["mem"] = OK
    assert asyncio.run(watch.tick()) == "recovered"
    assert sent[-1][1] is True and "정상 복구" in sent[-1][0]
    assert len(sent) == 2


def test_alerts_grouped_into_one_message(monkeypatch: pytest.MonkeyPatch) -> None:
    from ai_monitor import slack_ui

    sent: list[tuple] = []

    async def fake_send(text, proposals, fingerprint="", resolved=False, **kw):  # noqa: ANN001, ANN003, ANN202
        sent.append((text, resolved))

    monkeypatch.setattr(main, "send", fake_send)
    monkeypatch.setattr(slack_ui, "_threads", {})
    resolved = [
        {
            "status": "resolved",
            "fingerprint": f"f{s}",
            "labels": {"alertname": "BackendServiceDown", "service": s},
        }
        for s in ("user", "game", "price")
    ]
    groups = main.group_alerts(resolved)
    assert len(groups) == 1
    asyncio.run(main.handle_group(groups[0]))
    assert len(sent) == 1 and "user, game, price" in sent[0][0] and sent[0][1] is True
