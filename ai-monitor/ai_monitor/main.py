"""ai-monitor — Alertmanager 경보를 받아 지표를 붙이고 AI 해석을 더해 Slack 으로 보낸다.

  POST /alerts   Alertmanager webhook (deploy/config/alertmanager/alertmanager.yml)
  GET  /health   상태 확인
  GET  /metrics  ai-monitor 자체 지표 (AI 호출 수 · 실패 수 · 조치 실행 수)
Slack 토큰이 있으면 경보에 조치 체크박스 · [실행] 버튼을 붙인다 (slack_ui.py · actions.py).
하루 1번(DAILY_REPORT_HOUR_KST) 운영 리포트도 보낸다.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse

from ai_monitor import actions, llm, prom, slack, slack_ui
from ai_monitor.config import get_settings

log = logging.getLogger("ai_monitor")
KST = timezone(timedelta(hours=9))
_last_ai: dict[str, float] = {}  # fingerprint → 마지막 AI 호출 시각
_stats = {"alerts": 0, "ai_calls": 0, "ai_fail": 0, "slack_fail": 0}


def alert_text(a: dict) -> str:
    lb, an = a.get("labels", {}), a.get("annotations", {})
    target = ", ".join(f"{k}={v}" for k, v in lb.items() if k not in ("alertname", "severity"))
    return (
        f"이름: {lb.get('alertname')} / 상태: {a.get('status')} / 심각도: {lb.get('severity')}\n"
        f"대상: {target}\n"
        f"요약: {an.get('summary', '')}\n설명: {an.get('description', '')}\n"
        f"시작: {a.get('startsAt', '')}"
    )


def _useful(items: list) -> list[str]:
    """AI 가 채운 목록에서 빈 값 · '확인 필요' 같은 자리 채우기를 뺀다."""
    return [str(x) for x in items if str(x).strip() and "확인 필요" not in str(x)][:3]


def render(a: dict, metrics: dict[str, str], ai: dict | None) -> str:
    lb, an = a.get("labels", {}), a.get("annotations", {})
    icon = (
        "✅"
        if a.get("status") == "resolved"
        else ("🚨" if lb.get("severity") == "critical" else "⚠️")
    )
    head = f"*[{a.get('status', '').upper()}] {lb.get('alertname')}*"
    lines = [f"{icon} {head} — {an.get('summary', '')}"]
    if ai:
        lines += [
            f"*AI 판단* ({ai.get('severity_ko', '')}) {ai.get('cause', '')}",
            f"*영향* {ai.get('impact', '')}",
        ]
        if checks := _useful(ai.get("checks") or []):
            lines.append("*확인* " + " / ".join(f"`{c}`" for c in checks))
        if actions := _useful(ai.get("actions") or []):
            lines.append("*조치* " + " / ".join(actions))
    else:
        lines.append(f"_AI 해석 없음 (쿨다운·키 없음·호출 실패)_ {an.get('description', '')}")
    # 값이 없는 지표(그 구성요소가 없는 환경 등)는 메시지에서 뺀다 — AI 에는 그대로 보낸다
    shown = [(k, v) for k, v in metrics.items() if v not in (prom.EMPTY, prom.FAILED)][:6]
    if shown:
        lines.append("*지표* " + " · ".join(f"{k}={v}" for k, v in shown))
    return "\n".join(lines)


async def send(
    text: str, proposals: list[actions.Proposal], fingerprint: str = "", resolved: bool = False
) -> None:
    """대화형(체크박스 · 버튼)이 켜져 있으면 봇으로, 아니거나 실패하면 웹훅으로.
    같은 경보의 해결(resolved) 알림은 처음 경보 메시지의 스레드에 단다."""
    sent = slack_ui.enabled() and await slack_ui.post_alert(text, proposals, fingerprint, resolved)
    if not sent and not await slack.post(text):
        _stats["slack_fail"] += 1


async def handle_alert(a: dict) -> None:
    _stats["alerts"] += 1
    metrics = await prom.snapshot(prom.queries_for_alert(a.get("labels", {})))
    ai = None
    fp = a.get("fingerprint", "")
    cooldown = get_settings().ai_cooldown_min * 60
    if a.get("status") == "firing" and time.time() - _last_ai.get(fp, 0) > cooldown:
        _last_ai[fp] = time.time()
        _stats["ai_calls"] += 1
        ai = await llm.analyze(alert_text(a), metrics)
        if ai is None:
            _stats["ai_fail"] += 1
    text = render(a, metrics, ai)
    proposals = actions.propose(a.get("labels", {}), ai) if a.get("status") == "firing" else []
    await send(text, proposals, fp, resolved=a.get("status") == "resolved")


async def daily_report_loop() -> None:
    hour = get_settings().daily_report_hour_kst
    if hour < 0:
        return
    while True:
        now = datetime.now(KST)
        nxt = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        await asyncio.sleep((nxt - now).total_seconds())
        metrics = await prom.snapshot(
            {
                "어제 많이 쓰인 API TOP5": (
                    "topk(5, sum by (handler) (increase(http_requests_total[1d])))"
                ),
                "어제 5xx 수": 'sum(increase(http_requests_total{status=~"5.."}[1d])) or vector(0)',
            }
        )
        fake = {
            "status": "firing",
            "labels": {"alertname": "DailyReport", "severity": "info"},
            "annotations": {"summary": f"{now:%m-%d} 운영 리포트"},
        }
        ai = await llm.analyze("하루 운영 리포트를 써 줘. cause 에 하루 요약을 쓴다.", metrics)
        await send(render(fake, metrics, ai), [])


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    task = asyncio.create_task(daily_report_loop())
    await slack_ui.start()
    yield
    task.cancel()
    await slack_ui.stop()


app = FastAPI(title="겜누리 ai-monitor", lifespan=lifespan)


@app.post("/alerts")
async def alerts(req: Request) -> dict:
    try:
        payload = await req.json()
    except ValueError as e:  # 빈 본문 · 깨진 JSON → 400 (500 이 아니라)
        raise HTTPException(status_code=400, detail="Alertmanager webhook JSON 이 아님") from e
    for a in payload.get("alerts", []):
        asyncio.create_task(handle_alert(a))  # Alertmanager 에는 바로 200 (재전송 폭주 방지)
    return {"received": len(payload.get("alerts", []))}


@app.get("/health")
async def health() -> dict:
    s = get_settings()
    return {
        "status": "ok",
        "ai": bool(s.gemini_api_key and s.ai_model),
        "slack": bool(s.slack_webhook_url),
        "slack_interactive": slack_ui.enabled(),
        "action_mode": s.action_mode,
    }


@app.get("/metrics", response_class=PlainTextResponse)
async def metrics() -> str:
    stats = {**_stats, **actions.stats}
    return "".join(f"ai_monitor_{k}_total {v}\n" for k, v in stats.items())
