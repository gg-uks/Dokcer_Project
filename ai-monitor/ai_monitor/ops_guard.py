"""현업 운영 장치 — 런북 링크 · 감시 시스템 자체 감시(Watchdog) · 경보 잠시 끄기(silence).

- 런북: 경보 이름 → docs/runbooks/alerts.md 의 그 경보 절 (RUNBOOK_BASE_URL)
- Watchdog: Prometheus 의 늘 울리는 경보가 Alertmanager → POST /heartbeat 로 1분마다 온다.
  끊기면(Prometheus · Alertmanager 가 죽음) '조용함 = 정상' 착각을 막으려고 Slack 에 직접 알린다.
- 잠시 끄기: Slack [🔕 1시간 조용히] → Alertmanager silence (경보 규칙) 또는 자동 점검 알림 음소거
"""

import asyncio
import time
from datetime import UTC, datetime, timedelta

import httpx

from ai_monitor.config import get_settings

WATCH_ANCHOR = "watchautocheck"  # ai-monitor 자동 점검 알림의 런북 절

_heartbeat = {"last": 0.0, "lost": False}
_started = time.time()


# ── 런북 ─────────────────────────────────────────────────────────────


def runbook_url(alertname: str) -> str:
    base = get_settings().runbook_base_url
    return f"{base}#{alertname.lower()}" if base and alertname else ""


def runbook_line(alertname: str) -> str:
    """Slack mrkdwn 한 줄 (주소를 안 정했으면 빈 문자열)."""
    url = runbook_url(alertname)
    return f"📖 *대응 절차* <{url}|{alertname} 런북 열기>" if url else ""


# ── Watchdog ─────────────────────────────────────────────────────────


def heartbeat() -> None:
    _heartbeat["last"] = time.time()


def heartbeat_age() -> float:
    """마지막 심장 박동 이후 초 (한 번도 없으면 ai-monitor 시작 이후)."""
    return time.time() - (_heartbeat["last"] or _started)


async def watchdog_loop() -> None:
    """심장 박동이 WATCHDOG_TIMEOUT_SEC 넘게 없으면 Slack 에 직접 (Alertmanager 를 거치지 않음)."""
    timeout = get_settings().watchdog_timeout_sec
    if timeout <= 0:
        return
    from ai_monitor.main import send  # 순환 import 방지

    while True:
        await asyncio.sleep(15)
        age = heartbeat_age()
        try:
            if age > timeout and not _heartbeat["lost"]:
                _heartbeat["lost"] = True
                await send(
                    f"🚨 *감시 시스템 응답 없음* — Prometheus → Alertmanager 신호 "
                    f"{int(age)}초째 끊김\n"
                    "지금은 다른 경보도 오지 않는다 (조용해도 정상이 아님).\n"
                    "확인: `docker service ps gamenuri_prometheus gamenuri_alertmanager` · "
                    "Alertmanager 설정의 Watchdog 경로\n" + runbook_line("Watchdog"),
                    [],
                )
            elif age <= timeout and _heartbeat["lost"]:
                _heartbeat["lost"] = False
                await send(
                    "✅ *감시 시스템 복구* — Prometheus → Alertmanager 신호가 다시 들어옴", []
                )
        except Exception as e:  # noqa: BLE001
            print(f"[watchdog] 알림 실패 {type(e).__name__}: {e}")


# ── 잠시 끄기 ─────────────────────────────────────────────────────────


def mute_target(labels: dict[str, str]) -> dict:
    """경보 라벨 → silence 대상 (경보 이름 + 무엇에 대한 것인지 하나)."""
    m = {"alertname": labels.get("alertname", "")}
    for k in ("service", "instance", "name", "topic", "connector"):
        if labels.get(k):
            m[k] = labels[k]
            break
    return {"kind": "alertmanager", "matchers": m}


async def silence(matchers: dict[str, str], minutes: int, user: str) -> str:
    """Alertmanager silence 를 만들고 id 를 돌려준다."""
    now = datetime.now(UTC)
    body = {
        "matchers": [
            {"name": k, "value": v, "isRegex": False, "isEqual": True}
            for k, v in matchers.items()
            if v
        ],
        "startsAt": now.isoformat(),
        "endsAt": (now + timedelta(minutes=minutes)).isoformat(),
        "createdBy": f"slack:{user}",
        "comment": f"Slack 에서 {minutes}분 조용히 (ai-monitor)",
    }
    async with httpx.AsyncClient(timeout=5) as client:
        r = await client.post(f"{get_settings().alertmanager_url}/api/v2/silences", json=body)
        r.raise_for_status()
        return r.json().get("silenceID", "")
