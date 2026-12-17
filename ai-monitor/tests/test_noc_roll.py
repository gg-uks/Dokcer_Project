"""NOC 배포 탭: 롤링 업데이트 · 롤백 진행 상황을 읽어 내는 규칙."""

from ai_monitor import noc_roll

IMG = "harbor.gamenuri.internal:8443/gamenuri/ai-monitor"


def _svc(sid, name, state, now, prev, desired=3, mode=None, **us):
    return {
        "ID": sid,
        "Spec": {
            "Name": f"gamenuri_{name}",
            "Mode": mode or {"Replicated": {"Replicas": desired}},
            "TaskTemplate": {"ContainerSpec": {"Image": f"{IMG}:{now}@sha256:aaa"}},
            "UpdateConfig": {
                "Parallelism": 1,
                "Order": "start-first",
                "FailureAction": "rollback",
                "Delay": 5_000_000_000,
            },
        },
        "PreviousSpec": {"TaskTemplate": {"ContainerSpec": {"Image": f"{IMG}:{prev}"}}},
        "ServiceStatus": {"RunningTasks": desired, "DesiredTasks": desired},
        "UpdateStatus": {"State": state, **us} if state else {},
    }


def _task(sid, ver, state):
    return {
        "ServiceID": sid,
        "DesiredState": "running",
        "Status": {"State": state},
        "Spec": {"ContainerSpec": {"Image": f"{IMG}:{ver}@sha256:bbb"}},
    }


def test_version_reads_tag_not_digest():
    assert noc_roll.version(f"{IMG}:1.1.1@sha256:abc") == "1.1.1"
    assert noc_roll.version(f"{IMG}:1.0.5") == "1.0.5"
    assert noc_roll.version("") == ""


def test_active_update_counts_new_and_old_versions():
    services = [
        _svc("s1", "backend", "updating", "1.1.1", "1.1.0", StartedAt="2026-12-17T01:00:00Z")
    ]
    tasks = [
        _task("s1", "1.1.1", "running"),
        _task("s1", "1.1.1", "starting"),
        _task("s1", "1.1.0", "running"),
        _task("s1", "1.1.0", "running"),
    ]
    out = noc_roll.from_api(services, tasks, "gamenuri", 1_781_000_000)
    a = out["active"][0]
    assert a["name"] == "backend" and a["prev"] == "1.1.0" and a["now"] == "1.1.1"
    assert (a["new_running"], a["new_starting"], a["old_running"]) == (1, 1, 2)
    assert a["order"] == "start-first" and a["failure_action"] == "rollback" and a["delay"] == 5.0


def test_rollback_is_listed_first_and_marked():
    services = [
        _svc(
            "a",
            "frontend",
            "completed",
            "1.0.3",
            "1.0.2",
            StartedAt="2026-12-17T02:00:00Z",
            CompletedAt="2026-12-17T02:01:30Z",
        ),
        _svc(
            "b",
            "price-svc",
            "rollback_completed",
            "1.0.5",
            "1.0.6",
            StartedAt="2026-12-17T01:00:00Z",
            CompletedAt="2026-12-17T01:03:00Z",
            Message="rollback completed",
        ),
    ]
    out = noc_roll.from_api(services, [], "gamenuri", 1_781_000_000)
    by = {x["name"]: x for x in out["recent"]}
    assert by["frontend"]["took"] == 90 and by["price-svc"]["took"] == 180
    assert (
        by["price-svc"]["state"] in noc_roll.BAD
        and by["price-svc"]["message"] == "rollback completed"
    )
    assert out["services"][0]["name"] == "price-svc"  # 롤백된 것이 앞에 (눈에 띄게)


def test_scheduled_jobs_and_never_updated_services():
    services = [
        _svc("j", "collector-igdb", "completed", "1.0.0", "1.0.0", mode={"ReplicatedJob": {}}),
        _svc("n", "valkey", "", "8.1", "", desired=1),
    ]
    out = noc_roll.from_api(services, [], "gamenuri", 1_781_000_000)
    assert [x["name"] for x in out["services"]] == ["valkey"]  # 작업은 뺀다
    assert out["recent"] == [] and out["services"][0]["state_ko"] == "업데이트 기록 없음"


def test_rollout_without_swarm_says_so(monkeypatch):
    import asyncio

    monkeypatch.setattr(noc_roll, "_cache", {"at": 0.0, "data": None})
    monkeypatch.setattr(noc_roll.get_settings(), "swarm_events", False, raising=False)
    out = asyncio.run(noc_roll.rollout())
    assert out["mode"] == "none" and out["note"] and out["active"] == []


def _slot_task(slot, ver, state, desired="running", node="NODE-A", ts="2026-12-17T01:00:10Z"):
    t = _task("s1", ver, state)
    t.update(
        Slot=slot,
        NodeID=node,
        DesiredState=desired,
        CreatedAt="2026-12-17T01:00:00Z",
    )
    t["Status"] = {"State": state, "Timestamp": ts}
    return t


def test_phase_names_each_container_state():
    assert noc_roll.phase(_slot_task(1, "1.1.1", "running")) == "running"
    assert noc_roll.phase(_slot_task(1, "1.1.1", "starting")) == "starting"
    assert noc_roll.phase(_slot_task(1, "1.1.1", "pending")) == "starting"
    assert noc_roll.phase(_slot_task(1, "1.1.0", "running", desired="shutdown")) == "stopping"
    assert noc_roll.phase(_slot_task(1, "1.1.0", "shutdown", desired="shutdown")) == "stopped"
    assert noc_roll.phase(_slot_task(1, "1.1.1", "failed", desired="shutdown")) == "failed"


def test_slots_show_old_going_off_and_new_coming_on(monkeypatch):
    monkeypatch.setitem(noc_roll.noc_more.NODE_NAMES, "NODE-A", "app1")
    fresh = "2026-12-17T01:00:10Z"
    ts = noc_roll._epoch(fresh)
    services = [_svc("s1", "frontend", "updating", "1.1.1", "1.1.0", StartedAt=fresh)]
    tasks = [
        _slot_task(1, "1.1.1", "running", node="NODE-A", ts=fresh),
        _slot_task(2, "1.1.0", "running", desired="shutdown", node="NODE-B", ts=fresh),
        _slot_task(2, "1.1.1", "starting", node="NODE-B", ts=fresh),
        _slot_task(1, "1.0.9", "shutdown", desired="shutdown", ts="2026-12-10T00:00:00Z"),
    ]
    out = noc_roll.from_api(services, tasks, "gamenuri", ts + 5)
    slots = out["services"][0]["slots"]
    assert [(s["slot"], s["ver"], s["gen"], s["phase"]) for s in slots] == [
        (1, "1.1.1", "new", "running"),
        (2, "1.1.0", "old", "stopping"),
        (2, "1.1.1", "new", "starting"),
    ]  # 옛날에 꺼진 1.0.9 는 그림에서 빠진다
    assert slots[0]["node"] == "app1"  # 이름을 아는 노드
    assert slots[1]["node"] == "노드 NODE-B"  # 모르는 노드는 ID 앞부분


def test_finished_update_keeps_diagram_only_for_a_while():
    done = "2026-12-17T01:00:30Z"
    services = [
        _svc("s1", "frontend", "completed", "1.1.1", "1.1.0", StartedAt=done, CompletedAt=done)
    ]
    tasks = [_slot_task(1, "1.1.1", "running", ts=done)]
    t0 = noc_roll._epoch(done)
    assert noc_roll.from_api(services, tasks, "gamenuri", t0 + 60)["services"][0]["slots"]
    assert noc_roll.from_api(services, tasks, "gamenuri", t0 + 3600)["services"][0]["slots"] == []
