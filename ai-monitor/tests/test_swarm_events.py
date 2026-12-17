"""Swarm: manager 의 task 상태로 컨테이너 멈춤을 바로 안다 (swarm_events.py)."""

import asyncio
from datetime import UTC, datetime

import pytest
from ai_monitor import docker_events, swarm_events

NOW = 1_800_000_000.0


def _ts(sec_ago: float) -> str:
    t = datetime.fromtimestamp(NOW - sec_ago, UTC)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + "317855891Z"  # Docker 는 소수 9자리


def _task(tid: str, sid: str, state: str, *, ago: float = 1, code: int = 1, err: str = "") -> dict:
    return {
        "ID": tid,
        "ServiceID": sid,
        "Slot": 1,
        "Status": {
            "Timestamp": _ts(ago),
            "State": state,
            "Err": err,
            "ContainerStatus": {"ExitCode": code},
        },
    }


def _services(*rows: tuple[str, str, int, int]) -> list[dict]:
    return [
        {
            "ID": sid,
            "Spec": {"Name": "gamenuri_" + name},
            "ServiceStatus": {"RunningTasks": run, "DesiredTasks": want},
        }
        for sid, name, run, want in rows
    ]


NAMES = swarm_events.service_names(
    _services(
        ("s1", "user-svc", 1, 1),
        ("s2", "collector-igdb", 0, 0),
        ("s3", "backup", 0, 0),
        ("s4", "kafka1", 0, 1),
    ),
    "gamenuri",
)


def test_service_names_strip_stack_prefix() -> None:
    assert NAMES["s1"] == {"name": "user-svc", "running": 1, "desired": 1}
    assert NAMES["s4"]["running"] == 0


def test_epoch_reads_nine_digit_fraction() -> None:
    assert swarm_events._epoch(_ts(0)) == pytest.approx(NOW, abs=1)
    assert swarm_events._epoch("엉망") == 0.0


def test_failed_task_becomes_die_with_exit_code() -> None:
    ev = swarm_events.task_events([_task("t1", "s1", "failed", code=137)], NAMES, set(), NOW)
    assert ev == [("die", "user-svc", {"exitCode": "137", "name": "user-svc.1"})]


def test_oom_message_adds_oom_before_die() -> None:
    err = "task: non-zero exit (137): OOM killed container"
    ev = swarm_events.task_events(
        [_task("t1", "s1", "failed", code=137, err=err)], NAMES, set(), NOW
    )
    assert [e[0] for e in ev] == ["oom", "die"]


def test_same_task_is_reported_once() -> None:
    seen: set[str] = set()
    t = [_task("t1", "s1", "failed")]
    assert len(swarm_events.task_events(t, NAMES, seen, NOW)) == 1
    assert swarm_events.task_events(t, NAMES, seen, NOW) == []


def test_baseline_and_old_failures_are_history() -> None:
    seen: set[str] = set()
    t = [_task("t1", "s1", "failed")]
    assert swarm_events.task_events(t, NAMES, seen, NOW, baseline=True) == []
    assert "t1" in seen  # 처음 본 것은 기록으로만 → 나중에 다시 알리지 않는다
    assert swarm_events.task_events(t, NAMES, seen, NOW) == []
    old = [_task("t2", "s1", "failed", ago=swarm_events.FRESH_SEC + 60)]
    assert swarm_events.task_events(old, NAMES, set(), NOW) == []


@pytest.mark.parametrize("state", ["running", "shutdown", "starting", "pending"])
def test_other_states_are_not_down(state: str) -> None:
    assert swarm_events.task_events([_task("t1", "s1", state)], NAMES, set(), NOW) == []


def test_service_that_finishes_by_itself_is_down() -> None:
    ev = swarm_events.task_events([_task("t1", "s1", "complete", code=0)], NAMES, set(), NOW)
    assert ev[0][:2] == ("die", "user-svc")


@pytest.mark.parametrize("sid", ["s2", "s3"])
def test_jobs_finishing_or_failing_are_not_watched(sid: str) -> None:
    for state, code in (("complete", 0), ("failed", 1)):
        assert (
            swarm_events.task_events([_task("t" + state, sid, state, code=code)], NAMES, set(), NOW)
            == []
        )


def test_unknown_service_is_ignored() -> None:
    assert swarm_events.task_events([_task("t1", "zz", "failed")], NAMES, set(), NOW) == []


def _names(**desired: int) -> dict[str, dict]:
    return {f"id-{n}": {"name": n, "running": d, "desired": d} for n, d in desired.items()}


def test_scale_to_zero_is_down_once_seen_running() -> None:
    last: dict[str, int] = {}
    assert swarm_events.scaled_to_zero(_names(**{"event-svc": 2}), last, baseline=True) == []
    assert swarm_events.scaled_to_zero(_names(**{"event-svc": 2}), last, baseline=False) == []
    assert swarm_events.scaled_to_zero(_names(**{"event-svc": 0}), last, baseline=False) == [
        "event-svc"
    ]


def test_scale_to_one_is_not_zero() -> None:
    last = {"event-svc": 2}
    assert swarm_events.scaled_to_zero(_names(**{"event-svc": 1}), last, baseline=False) == []


def test_already_zero_at_start_is_left_to_prometheus() -> None:
    last: dict[str, int] = {}
    assert swarm_events.scaled_to_zero(_names(**{"event-svc": 0}), last, baseline=True) == []
    assert swarm_events.scaled_to_zero(_names(**{"event-svc": 0}), last, baseline=False) == []


def test_jobs_at_zero_are_normal() -> None:
    last = {"collector-igdb": 1, "backup": 1}
    names = _names(**{"collector-igdb": 0, "backup": 0})
    assert swarm_events.scaled_to_zero(names, last, baseline=False) == []


@pytest.fixture
def fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("down", "_recent", "_pending", "stopping", "_handlers"):
        monkeypatch.setattr(docker_events, name, {})
    monkeypatch.setattr(docker_events, "GRACE_SEC", 0.02)
    monkeypatch.setattr(swarm_events.time, "time", lambda: NOW)


class _Resp:
    def __init__(self, data: list[dict]) -> None:
        self._d = data

    def raise_for_status(self) -> None: ...

    def json(self) -> list[dict]:
        return self._d


class _Client:
    def __init__(self, services: list[dict], tasks: list[dict]) -> None:
        self.services, self.tasks = services, tasks

    async def get(self, path: str, params: dict | None = None) -> _Resp:  # noqa: ARG002
        return _Resp(self.services if path == "/services" else self.tasks)


def test_down_then_recovered_goes_through_docker_events(fresh: None) -> None:
    calls: list[tuple[str, str, dict]] = []

    async def record(kind: str, svc: str, info: dict) -> None:
        calls.append((kind, svc, info))

    docker_events.on("down", lambda s, i: record("down", s, i))
    docker_events.on("up", lambda s, i: record("up", s, i))

    async def main() -> None:
        seen: set[str] = set()
        dead = _Client(_services(("s1", "user-svc", 0, 1)), [_task("t1", "s1", "failed", code=137)])
        await swarm_events.tick(dead, seen, baseline=False)
        await asyncio.sleep(0.1)  # GRACE_SEC 가 지나야 '멈춤'
        assert calls[0][:2] == ("down", "user-svc") and calls[0][2]["exit"] == "137"
        # 아직 개수가 안 채워졌으면 복구 아님
        await swarm_events.tick(dead, seen, baseline=False)
        assert len(calls) == 1
        # 새 task 가 떠서 1/1 이 되면 복구
        back = _Client(_services(("s1", "user-svc", 1, 1)), [_task("t1", "s1", "failed")])
        await swarm_events.tick(back, seen, baseline=False)
        assert calls[1][:2] == ("up", "user-svc")

    asyncio.run(main())


def test_quick_restart_within_grace_is_not_reported(
    fresh: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(docker_events, "GRACE_SEC", 0.5)
    calls: list[str] = []

    async def record(svc: str, info: dict) -> None:  # noqa: ARG001
        calls.append(svc)

    docker_events.on("down", record)

    async def main() -> None:
        seen: set[str] = set()
        c = _Client(_services(("s1", "user-svc", 0, 1)), [_task("t1", "s1", "failed")])
        await swarm_events.tick(c, seen, baseline=False)
        back = _Client(_services(("s1", "user-svc", 1, 1)), [_task("t1", "s1", "failed")])
        await swarm_events.tick(back, seen, baseline=False)
        await asyncio.sleep(0.6)

    asyncio.run(main())
    assert calls == []


def test_enabled_needs_flag_and_proxy_address(monkeypatch: pytest.MonkeyPatch) -> None:
    from ai_monitor.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "swarm_events", False)
    monkeypatch.setattr(s, "docker_host", "tcp://socket-proxy:2375")
    assert not swarm_events.enabled()
    monkeypatch.setattr(s, "swarm_events", True)
    assert swarm_events.enabled()
    monkeypatch.setattr(s, "docker_host", "")
    assert not swarm_events.enabled()
