"""Docker 이벤트로 컨테이너 멈춤 바로 감지 · 짧은 경보 먼저 · warning 은 계속될 때만 Slack."""

import asyncio
import json
import time

import pytest
from ai_monitor import diagnose, docker_events, incidents, main, noc, slack_ui
from ai_monitor.diagnose import Diagnosis

PROJECT = "gamenuri-compose"


def _ev(kind: str, svc: str, project: str = PROJECT, code: str = "0") -> str:
    return json.dumps(
        {
            "Type": "container",
            "Action": kind,
            "Actor": {
                "Attributes": {
                    "com.docker.compose.project": project,
                    "com.docker.compose.service": svc,
                    "name": f"{project}-{svc}-1",
                    "exitCode": code,
                }
            },
        }
    )


@pytest.fixture(autouse=True)
def fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(docker_events, "down", {})
    monkeypatch.setattr(docker_events, "_recent", {})
    monkeypatch.setattr(docker_events, "_pending", {})
    monkeypatch.setattr(docker_events, "stopping", {})
    monkeypatch.setattr(docker_events, "_handlers", {})
    monkeypatch.setattr(docker_events, "GRACE_SEC", 0.02)
    monkeypatch.setattr(main, "_unsent", set())


def test_parse_only_this_project_and_kinds() -> None:
    assert docker_events.parse(_ev("die", "refiner"), PROJECT)[:2] == ("die", "refiner")
    assert docker_events.parse(_ev("die", "refiner", "gamenuri-dev"), PROJECT) is None
    assert docker_events.parse(_ev("exec_start", "refiner"), PROJECT) is None
    assert docker_events.parse("not json", PROJECT) is None


def test_restart_is_not_down_but_stop_is() -> None:
    calls: list[tuple[str, str]] = []

    async def down(svc, info):  # noqa: ANN001, ANN202
        calls.append(("down", svc))

    async def up(svc, info):  # noqa: ANN001, ANN202
        calls.append(("up", svc))

    docker_events.on("down", down)
    docker_events.on("up", up)

    async def go() -> None:
        # docker restart: die → 바로 start → 알리지 않음
        await docker_events.handle(*docker_events.parse(_ev("die", "refiner"), PROJECT))
        await docker_events.handle(*docker_events.parse(_ev("start", "refiner"), PROJECT))
        await asyncio.sleep(0.05)
        assert calls == []
        # docker stop: die 만 → 멈춤, 관제 화면에도 바로
        await docker_events.handle(*docker_events.parse(_ev("die", "refiner", code="137"), PROJECT))
        await asyncio.sleep(0.05)
        assert calls == [("down", "refiner")]
        assert docker_events.down["refiner"]["exit"] == "137"
        assert docker_events.handled("refiner")
        out = [{"name": "refiner", "group": "파이프라인", "status": "ok", "note": "", "running": 1}]
        noc._apply_docker_events(out, docker_events.down["refiner"]["at"] + 5)
        assert out[0]["status"] == noc.CRIT and "Docker 이벤트" in out[0]["note"]
        # 다시 시작 → 복구
        await docker_events.handle(*docker_events.parse(_ev("start", "refiner"), PROJECT))
        assert calls[-1] == ("up", "refiner") and "refiner" not in docker_events.down

    asyncio.run(go())


def test_kill_shows_stopping_right_away() -> None:
    async def go() -> None:
        await docker_events.handle(*docker_events.parse(_ev("kill", "refiner"), PROJECT))
        out = [{"name": "refiner", "group": "파이프라인", "status": "ok", "note": "", "running": 1}]
        noc._apply_docker_events(out, docker_events.stopping["refiner"] + 2)
        assert out[0]["status"] == noc.WARN and "멈추는 중" in out[0]["note"]
        await docker_events.handle(*docker_events.parse(_ev("die", "refiner"), PROJECT))
        assert "refiner" not in docker_events.stopping

    asyncio.run(go())


def test_prometheus_container_alert_skipped_after_docker_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[str] = []

    async def fake_send(text, *_a, **_k) -> None:  # noqa: ANN001, ANN002, ANN003
        sent.append(text)

    monkeypatch.setattr(main, "send", fake_send)
    docker_events._recent["refiner"] = __import__("time").time()
    firing = [
        {
            "status": "firing",
            "fingerprint": "f1",
            "labels": {
                "alertname": "ServiceDownSingle",
                "service": "refiner",
                "severity": "critical",
            },
        }
    ]
    asyncio.run(main.handle_group(firing))
    resolved = [{**firing[0], "status": "resolved"}]
    asyncio.run(main.handle_group(resolved))
    assert sent == []


def test_critical_short_message_first_then_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    order: list[str] = []

    async def fake_run() -> Diagnosis:
        return Diagnosis()

    async def fake_send(text, proposals, fingerprint="", resolved=False, **kw):  # noqa: ANN001, ANN003, ANN202
        order.append(
            "send:"
            + ("분석 중" if "분석 중" in text else "스레드" if kw.get("thread_ts") else "기타")
        )
        if fingerprint:
            slack_ui._threads[fingerprint] = "ts1"

    async def fake_ai(*_a):  # noqa: ANN002, ANN202
        order.append("ai")
        return {"severity_ko": "높음", "cause": "refiner 멈춤", "actions": ["재시작"]}

    async def fake_update(fp, text, proposals, blocks) -> bool:  # noqa: ANN001
        order.append("update:" + ("refiner 멈춤" in text and "ok" or "x"))
        return True

    async def nothing(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        return {}

    from ai_monitor import logs, prom

    monkeypatch.setattr(diagnose, "run", fake_run)
    monkeypatch.setattr(main, "send", fake_send)
    monkeypatch.setattr(main, "_ai_once", fake_ai)
    monkeypatch.setattr(slack_ui, "update_alert", fake_update)
    monkeypatch.setattr(slack_ui, "_threads", {})
    monkeypatch.setattr(logs, "collect", nothing)
    monkeypatch.setattr(prom, "snapshot", nothing)
    group = [
        {
            "status": "firing",
            "fingerprint": "f2",
            "labels": {
                "alertname": "BackendServiceDown",
                "service": "price",
                "severity": "critical",
            },
            "annotations": {"summary": "price 다운"},
        }
    ]
    asyncio.run(main.handle_group(group))
    assert order == ["send:분석 중", "ai", "update:ok", "send:스레드"]


def test_warning_waits_and_stays_quiet_if_recovered(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []
    real_sleep = asyncio.sleep

    async def fake_send(text, *_a, **_k) -> None:  # noqa: ANN001, ANN002, ANN003
        sent.append(text)

    async def quick(_sec: float) -> None:
        await real_sleep(0)

    async def not_firing(_fps):  # noqa: ANN001, ANN202
        return set()

    monkeypatch.setattr(main, "send", fake_send)
    monkeypatch.setattr(main.asyncio, "sleep", quick)
    monkeypatch.setattr(main, "_still_firing", not_firing)
    group = [
        {
            "status": "firing",
            "fingerprint": "w1",
            "labels": {"alertname": "BackendSlow", "service": "price", "severity": "warning"},
            "annotations": {"summary": "느림"},
        }
    ]
    asyncio.run(main.handle_group(group))
    asyncio.run(main.handle_group([{**group[0], "status": "resolved"}]))
    assert sent == []
    assert incidents.open_count() == 0  # 장애 기록은 열렸다가 조용히 닫힘


def test_service_name_from_container_name() -> None:
    assert diagnose._svc_name({"name": "gamenuri-compose-refiner-1"}) == "refiner"
    assert diagnose._svc_name({"container_label_com_docker_compose_service": "valkey"}) == "valkey"


def test_incident_report_is_short_and_skips_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []

    async def fake_send(text, *_a, **_k) -> None:  # noqa: ANN001, ANN002, ANN003
        sent.append(text)

    async def fake_report(inc):  # noqa: ANN001, ANN202
        md = (
            "# t\n\n## 요약\n가격 서비스가 5분 멈췄다.\n\n## 원인\n메모리 부족\n\n"
            "## 타임라인 (KST)\n- a\n- b\n"
        )
        return md, "/state/incidents/x.md"

    monkeypatch.setattr(main, "send", fake_send)
    monkeypatch.setattr(incidents, "report", fake_report)
    inc = {"id": "x", "title": "🚨 price 다운", "started_at": 0, "ended_at": 300, "thread_ts": "t"}
    asyncio.run(main.post_incident_report(inc))
    assert len(sent) == 1 and "요약" in sent[0] and "타임라인" not in sent[0]
    asyncio.run(main.post_incident_report({**inc, "title": "⚠️ SlackTest2 · 시험"}))
    assert len(sent) == 1


@pytest.mark.parametrize(
    "svc",
    ["collector-igdb", "collector-steam-players", "backup", "connect-apply", "backend-alerts"],
)
def test_job_containers_finishing_is_not_down(svc: str) -> None:
    # compose run --rm 으로 띄운 작업은 끝나면 멈추는 게 정상 → 멈춤 알림 · 장애 기록 안 함
    for kind in ("kill", "die", "start", "oom"):
        assert docker_events.parse(_ev(kind, svc, code="0"), PROJECT) is None


def test_backup_prefix_service_is_still_watched() -> None:
    # backup 으로 시작해도 작업이 아닌 서비스(정확히 backup 이 아님)는 계속 본다
    assert docker_events.parse(_ev("die", "backup-agent"), PROJECT) is not None


def test_close_matching_closes_only_old_job_incidents(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(incidents.store, "_cache", {})
    monkeypatch.setattr(incidents.store, "save", lambda *_: None)
    for svc in ("collector-igdb", "backup", "refiner", "backup-agent"):
        incidents.open_incident(f"docker:{svc}", f"{svc} 멈춤", [], None)
    incidents.open_incident("alert:abc", "경보", [], None)  # docker: 가 아닌 key 는 건드리지 않음
    closed = incidents.close_matching("docker:", docker_events.JOB_RX, "정리")
    assert sorted(closed) == ["docker:backup", "docker:collector-igdb"]
    assert set(incidents._all()["open"]) == {"docker:backup-agent", "docker:refiner", "alert:abc"}
    assert incidents.open_count() == 3


def test_handled_matches_prometheus_service_label(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prometheus 라벨은 service=event, 1초 감시는 event-svc → 같은 서비스로 본다."""
    monkeypatch.setattr(docker_events, "_recent", {"event-svc": time.time()})
    assert docker_events.handled("event")
    assert docker_events.handled("event-svc")
    assert not docker_events.handled("price")
    assert not docker_events.handled("")


def test_backend_service_down_is_not_sent_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    """1초 감시가 이미 알린 서비스의 BackendServiceDown 은 Slack 에 또 안 보낸다."""
    sent: list[str] = []

    async def fake_send(text, *_a, **_k) -> None:  # noqa: ANN001, ANN002, ANN003
        sent.append(text)

    monkeypatch.setattr(main, "send", fake_send)
    monkeypatch.setattr(docker_events, "_recent", {"event-svc": time.time()})
    group = [
        {
            "status": "firing",
            "fingerprint": "f9",
            "labels": {
                "alertname": "BackendServiceDown",
                "service": "event",
                "severity": "critical",
            },
            "annotations": {"summary": "event 다운"},
        }
    ]
    asyncio.run(main.handle_group(group))
    assert sent == []
