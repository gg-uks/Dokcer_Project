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

    async def run_all() -> list[str]:
        out = []
        for n in range(4):
            if n == 3:
                state["mem"] = OK  # 4번째 점검에서 정상으로
            out.append(await watch.tick())
        await asyncio.sleep(0.05)  # 복구 후 보고서 작업이 끝날 때까지
        return out

    # 1번째: 확인 대기 → 2번째: 2번 연속이라 알림 → 3번째: 같은 상태라 조용히 → 4번째: 복구
    assert asyncio.run(run_all()) == ["", "alert", "", "recovered"]
    recovered = [t for t, resolved in sent if resolved]
    assert len(recovered) == 1 and "정상 복구" in recovered[0]
    # ① 복구되면 장애 보고서가 이어서 붙는다 (AI 없이 타임라인으로)
    assert any("장애 보고서" in t for t, _ in sent)


def test_crit_alerts_immediately(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_run() -> Diagnosis:
        return Diagnosis(request_path=[Item("백엔드", CRIT, "0/1 응답")])

    async def fake_send(*_a, **_k) -> None:  # noqa: ANN002, ANN003
        return None

    async def no_ai(*_a):  # noqa: ANN002, ANN202
        return None

    monkeypatch.setattr(diagnose, "run", fake_run)
    monkeypatch.setattr(main, "send", fake_send)
    monkeypatch.setattr(main, "_ai_once", no_ai)
    assert asyncio.run(watch.tick()) == "alert"  # 🔴 는 첫 감지에 바로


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
