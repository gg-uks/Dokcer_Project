import asyncio

import pytest
from ai_monitor import actions, slack_ui
from ai_monitor.actions import Proposal
from ai_monitor.config import get_settings


@pytest.fixture(autouse=True)
def compose_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("ACTION_MODE", "compose")
    monkeypatch.setenv("ACTION_SERVICES", "api,price-svc,refiner")
    monkeypatch.setenv("SLACK_ACTION_USERS", "U1")
    yield
    get_settings.cache_clear()


def test_validate_only_allowlisted() -> None:
    assert actions.validate(Proposal("restart", "api"))
    assert not actions.validate(Proposal("restart", "mariadb"))  # 목록 밖
    assert not actions.validate(Proposal("scale_up", "api"))  # compose 에선 없음
    assert not actions.validate(Proposal("rm -rf", "api"))
    assert not actions.validate(Proposal("connect_restart", "x; curl evil"))


def test_propose_merges_ai_and_labels_and_normalizes() -> None:
    ai = {
        "remediations": [
            {"action": "restart", "target": "gamenuri_price-svc"},
            {"action": "restart", "target": "mariadb-pr"},  # 거부
            {"action": "drop_db", "target": "api"},  # 거부
        ]
    }
    got = actions.propose({"service": "price", "connector": "jdbc-sink-games"}, ai)
    assert got == [Proposal("restart", "price-svc"), Proposal("connect_restart", "jdbc-sink-games")]


def test_off_mode_has_no_proposals(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACTION_MODE", "off")
    get_settings.cache_clear()
    assert actions.propose({"service": "api"}, None) == []
    assert "빈 배열" in actions.catalog_text()


def test_execute_rejects_without_running(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "_docker", lambda: pytest.fail("실행되면 안 됨"))
    out = asyncio.run(actions.execute(Proposal("restart", "mariadb"), "U1"))
    assert "허용되지 않은" in out


def test_compose_restart_filters_by_project(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict = {}

    class C:
        status = "exited"

        def restart(self, timeout: int) -> None:
            seen["restarted"] = True

        def start(self) -> None:  # 꺼진 컨테이너는 restart 대신 바로 start
            seen["restarted"] = "start"

    class Containers:
        def list(self, all: bool, filters: dict) -> list:  # noqa: A002
            seen["all"], seen["filters"] = all, filters
            return [C()]

    class D:
        containers = Containers()

    monkeypatch.setattr(actions, "_docker", lambda: D())
    out = asyncio.run(actions.execute(Proposal("restart", "api"), "U1"))
    assert seen["restarted"] == "start" and seen["all"] and "꺼져 있던 1개 시작" in out
    assert "com.docker.compose.project=gamenuri-dev" in seen["filters"]["label"]


def test_blocks_and_selection_roundtrip() -> None:
    blocks = slack_ui.build_blocks("본문", [Proposal("restart", "api")])
    assert blocks[1]["accessory"]["type"] == "checkboxes"
    assert [e["action_id"] for e in blocks[2]["elements"]] == ["run", "dismiss", "recheck"]
    body = {
        "state": {"values": {"pick": {"pick": {"selected_options": [{"value": "restart:api"}]}}}}
    }
    assert slack_ui.selected(body) == ["restart:api"]
    assert slack_ui.build_blocks("본문", []) == blocks[:1]
    assert slack_ui.allowed_users() == {"U1"}


def test_from_alert_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACTION_MODE", "swarm")
    monkeypatch.setenv("ACTION_SERVICES", "price-svc,refiner,kafka-connect")
    get_settings.cache_clear()
    degraded = actions.propose({"alertname": "BackendDegraded", "service": "price"}, None)
    assert degraded == [Proposal("restart", "price-svc")]  # swarm 에선 '재실행' 하나
    assert Proposal("restart", "price-svc").label == "price-svc 재실행"
    down = actions.propose({"alertname": "BackendServiceDown", "service": "price"}, None)
    assert down == [Proposal("restart", "price-svc")]
    monkeypatch.setenv("ACTION_MODE", "compose")
    get_settings.cache_clear()
    assert Proposal("restart", "price-svc").label == "price-svc 재시작"
    lag = actions.propose({"alertname": "KafkaConsumerLagHigh", "consumergroup": "refiner"}, None)
    assert lag == [Proposal("restart", "refiner")]
    connect = actions.propose(
        {"alertname": "KafkaConsumerLagHigh", "consumergroup": "connect-jdbc-sink-games"}, None
    )
    assert Proposal("connect_restart", "jdbc-sink-games") in connect
    broker = actions.propose({"alertname": "KafkaServiceNotActive", "name": "kafka1"}, None)
    assert broker == []  # 브로커는 허용 목록 밖


def test_resolved_goes_to_first_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    class Client:
        async def chat_postMessage(self, **kw: object) -> dict:
            calls.append(kw)
            return {"ok": True, "ts": f"t{len(calls)}"}

    class App:
        client = Client()

    monkeypatch.setenv("SLACK_CHANNEL", "C1")
    get_settings.cache_clear()
    monkeypatch.setattr(slack_ui, "_app", App())
    asyncio.run(slack_ui.post_alert("경보", [], "fp1"))
    asyncio.run(slack_ui.post_alert("해결", [], "fp1", resolved=True))
    assert calls[0].get("thread_ts") is None and calls[1]["thread_ts"] == "t1"


def test_dev_aliases_merge_service_buttons(monkeypatch):
    from ai_monitor import actions
    from ai_monitor.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "action_mode", "compose")
    monkeypatch.setattr(s, "action_services", "api,user-svc,game-svc")
    monkeypatch.setattr(s, "action_aliases", "user-svc=api,game-svc=api")
    out = []
    for svc in ["user", "game"]:
        out += actions.propose({"alertname": "BackendHigh5xx", "service": svc}, None)
    assert {p.value for p in out} == {"restart:api"}
