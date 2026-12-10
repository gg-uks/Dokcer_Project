"""자동 감시 — WATCH_INTERVAL_SEC 마다 종합 점검을 돌려, 상태가 바뀔 때만 Slack 으로 알린다.

  정상 → 이상      : 🔴/🟡 경보 (판단 · AI 해석 · 조치 체크박스)  ← 바로 알림
  이상 → 더 나빠짐 : 새 항목이 생기거나 🟡 → 🔴 이면 다시 경보
  같은 이상 지속   : WATCH_REMIND_MIN 마다 '아직 이상' 알림 (조용히 묻히지 않게)
  이상 → 정상      : 처음 경보 메시지 스레드에 ✅ 복구 답글

순간적인 튐(재시작 직후 CPU 등)에 울리지 않도록 같은 이상이 WATCH_CONFIRM 번 연속이어야 알린다.
Prometheus 경보 규칙(Alertmanager → /alerts)과 따로 돈다: 규칙이 없는 항목도 여기서 잡힌다.
"""

import asyncio
import contextlib
import time

from ai_monitor import diagnose, ops_guard
from ai_monitor.config import get_settings

FINGERPRINT = "watch"  # 해결 알림을 처음 경보 스레드에 달 때 쓰는 키
_state: dict = {"problems": {}, "streak": 0, "pending": {}, "alerted_at": 0.0}
stats = {"watch_runs": 0, "watch_alerts": 0, "watch_recovered": 0}
# 마지막 점검 결과 (0 정상 · 1 주의 · 2 위험) — /metrics 로 내보내 관제 현황판 배너가 바로 바뀌게
level = {"value": 0, "tick_sec": 0.0}
last: dict = {"d": None, "at": 0.0}  # 마지막 종합 점검 결과 (관제 화면 /noc 이 읽음)
_wake = asyncio.Event()
_muted_until = {
    "t": 0.0
}  # Slack [🔕 조용히] — 이 시각까지 이상 · 다시 알림을 보내지 않는다 (복구는 보냄)


def mute(seconds: float) -> None:
    _muted_until["t"] = time.time() + seconds


def muted() -> bool:
    return time.time() < _muted_until["t"]  # 빠른 확인이 이상/복구를 보면 종합 점검을 바로 깨운다


def problems(d: diagnose.Diagnosis) -> dict[str, str]:
    """{항목: 상태} — 🟡 · 🔴 인 것만."""
    items = d.resources + d.request_path + d.data_path
    out = {i.name: i.status for i in items if i.status in (diagnose.WARN, diagnose.CRIT)}
    if d.oom:
        out["OOM"] = diagnose.WARN
    return out


def decide(now: dict[str, str], prev: dict[str, str], last_alert: float, t: float) -> str:
    """'alert' · 'remind' · 'recovered' · '' (아무것도 안 함)."""
    s = get_settings()
    if not now:
        return "recovered" if prev else ""
    if not prev:
        return "alert"
    worse = any(k not in prev or (v == diagnose.CRIT and prev[k] != v) for k, v in now.items())
    if worse:
        return "alert"
    if s.watch_remind_min > 0 and t - last_alert >= s.watch_remind_min * 60:
        return "remind"
    return ""


PENDING = {
    "severity_ko": "분석 중",
    "cause": "🤖 AI 가 로그 · 지표를 읽고 있습니다 — 몇 초 뒤 여기에 채워집니다",
}


async def _ai_followup(d: diagnose.Diagnosis, now: dict[str, str], title: str) -> None:
    """AI 해석을 받아 먼저 보낸 경보 메시지를 고친다. 못 고치면 스레드 답글로."""
    from ai_monitor import incidents, logs, report, slack_ui
    from ai_monitor.main import _ai_once, send

    try:
        log_text = await logs.collect([p.target for p in d.proposals if p.action == "restart"])
        ai = await _ai_once(
            "watch:" + ",".join(sorted(now)),
            "자동 점검에서 이상이 보인다.",
            d.as_metrics(),
            log_text,
        )
        incidents.set_ai(FINGERPRINT, ai)
        if ai is None:
            ai = {"severity_ko": "AI 없음", "cause": "AI 응답이 없어 규칙 판단만 표시합니다"}
        rb = ops_guard.runbook_line("WatchAutoCheck")
        if not await slack_ui.update_alert(
            FINGERPRINT, report.text(d, title, rb, ai), d.proposals, report.blocks(d, title, rb, ai)
        ):
            await send(
                "\n".join(report._ai_lines(ai)), [], thread_ts=slack_ui.thread_of(FINGERPRINT)
            )
    except Exception as e:  # noqa: BLE001
        print(f"[watch] AI 후속 실패 {type(e).__name__}: {e}")


async def tick() -> str:
    """점검 1번. 무엇을 했는지 돌려준다 (테스트 · 로그용)."""
    from ai_monitor import incidents, report, slack_ui
    from ai_monitor.main import post_incident_report, send  # 순환 import 방지

    stats["watch_runs"] += 1
    t0 = time.monotonic()
    d = await diagnose.run()
    level["tick_sec"] = round(time.monotonic() - t0, 2)  # 점검 자체에 걸린 시간 (/metrics)
    last.update(d=d, at=time.time())
    now = problems(d)
    level["value"] = 2 if diagnose.CRIT in now.values() else 1 if now else 0

    # 같은 이상이 WATCH_CONFIRM 번 연속일 때만 확정 (정상 복귀는 바로 확정)
    if now and now == _state["pending"]:
        _state["streak"] += 1
    else:
        _state["pending"], _state["streak"] = now, 1
    # 🔴(백엔드 다운 · DB 쓰기 실패 등)는 첫 감지에 바로, 🟡는 WATCH_CONFIRM 번 연속일 때
    crit_now = diagnose.CRIT in now.values() and get_settings().watch_crit_immediate
    if now and not crit_now and _state["streak"] < get_settings().watch_confirm:
        return ""

    action = decide(now, _state["problems"], _state["alerted_at"], time.time())
    if action == "recovered":
        stats["watch_recovered"] += 1
        fixed = ", ".join(_state["problems"])
        title = f"✅ 정상 복구 — {fixed}"
        await send(
            f"*{title}*\n" + report.text(d, report.title_for(d)),
            [],
            FINGERPRINT,
            resolved=True,
        )
        if inc := incidents.close(FINGERPRINT, title):  # ① 장애 보고서
            asyncio.create_task(post_incident_report(inc))
    elif action in ("alert", "remind") and muted():
        print(f"[watch] {action} — 조용히 중이라 Slack 생략")
        ai = None
    elif action in ("alert", "remind"):
        stats["watch_alerts"] += 1
        prefix = "겜누리 아직" if action == "remind" else "겜누리"
        title = report.title_for(d, prefix)
        # ① 규칙 판단 + 조치 체크박스를 먼저 바로 보낸다 (AI 를 기다리지 않음 — 목표 3초)
        rb = ops_guard.runbook_line("WatchAutoCheck")
        await send(
            report.text(d, title, rb, PENDING),
            d.proposals,
            FINGERPRINT,
            blocks=report.blocks(d, title, rb, PENDING),
            mute={"kind": "watch"},
        )
        # ② AI 해석은 뒤에서 돌려 같은 메시지에 채운다 (몇 초 뒤)
        asyncio.create_task(_ai_followup(d, now, title))
        ai = None
        _state["alerted_at"] = time.time()
        # ① 장애 기록: 처음이면 열고, 악화 · 재알림이면 타임라인에 추가
        if _state["problems"]:
            incidents.event(FINGERPRINT, "악화" if action == "alert" else "재알림", title)
        else:
            incidents.open_incident(FINGERPRINT, title, d.findings, ai)
        incidents.link_thread(FINGERPRINT, slack_ui.thread_of(FINGERPRINT))
    _state["problems"] = now
    return action


async def loop() -> None:
    interval = get_settings().watch_interval_sec
    if interval <= 0:
        return
    await asyncio.sleep(30)  # 시작 직후에는 지표가 덜 쌓여 있다
    while True:
        started = time.monotonic()
        try:
            action = await tick()
            if action:
                print(f"[watch] {action} ({time.monotonic() - started:.1f}초)")
        except Exception as e:  # noqa: BLE001 — 감시가 ai-monitor 를 멈추지 않게
            print(f"[watch] 점검 실패 {type(e).__name__}: {e}")
        # 다음 점검: 간격(시작 시각 기준)이 지나거나, 빠른 확인이 깨우면 바로
        # (점검 중에 깨웠으면 바로 다시 — 그래서 clear 는 깬 뒤에)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(
                _wake.wait(), timeout=max(0.5, interval - (time.monotonic() - started))
            )
        _wake.clear()


def wake() -> None:
    """종합 점검을 바로 한 번 돌린다 (조치 직후 등)."""
    _wake.set()


async def probe_loop() -> None:
    """FAST_PROBE_SEC 마다 프론트 · 백엔드 응답만 본다. 죽음/살아남이 바뀌면 종합 점검을 깨운다."""
    sec = get_settings().fast_probe_sec
    if sec <= 0 or get_settings().watch_interval_sec <= 0:
        return
    await asyncio.sleep(30)
    last: frozenset[str] = frozenset()
    while True:
        try:
            dead = await diagnose.probe()
            if dead != last:
                print(f"[probe] 응답 없음 {sorted(dead) or '없음'} → 바로 점검")
                if dead:
                    level["value"] = 2  # 화면(배너)도 종합 점검을 기다리지 않고 바로
                _wake.set()
            last = dead
        except Exception as e:  # noqa: BLE001
            print(f"[probe] 실패 {type(e).__name__}: {e}")
        await asyncio.sleep(sec)
