"""ai-monitor — Alertmanager 경보를 받아 지표를 붙이고 AI 해석을 더해 Slack 으로 보낸다.

  POST /alerts   Alertmanager webhook (deploy/config/alertmanager/alertmanager.yml)
  GET  /status   종합 점검 (4대 리소스 · 요청 경로 · 데이터 경로 · 판단 · 추천 조치) JSON
  POST /status/report  종합 점검을 Slack 으로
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
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse

from ai_monitor import actions, diagnose, llm, prom, report, slack, slack_ui, watch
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
    text: str,
    proposals: list[actions.Proposal],
    fingerprint: str = "",
    resolved: bool = False,
    blocks: list[dict] | None = None,
    thread_ts: str | None = None,
) -> None:
    """대화형(블록 · 체크박스 · 버튼)이 켜져 있으면 봇으로, 아니거나 실패하면 웹훅으로.
    같은 경보의 해결(resolved) 알림은 처음 경보 메시지의 스레드에 단다."""
    sent = slack_ui.enabled() and await slack_ui.post_alert(
        text, proposals, fingerprint, resolved, blocks, thread_ts
    )
    if not sent and not await slack.post(text):
        _stats["slack_fail"] += 1


def _kst(iso: str) -> str:
    try:
        t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return t.astimezone(KST).strftime("%m-%d %H:%M KST")
    except ValueError:
        return iso


def alert_section(a: dict) -> str:
    """경보 자체 설명 (무엇이 · 어디서 · 언제)."""
    lb, an = a.get("labels", {}), a.get("annotations", {})
    target = ", ".join(
        f"{k}={v}" for k, v in lb.items() if k not in ("alertname", "severity", "job")
    )
    lines = [f"*경보* `{lb.get('alertname')}` — {an.get('summary', '')}"]
    if an.get("description"):
        lines.append(f"*설명* {an['description']}")
    if target:
        lines.append(f"*대상* {target}")
    if a.get("startsAt"):
        lines.append(f"*시작* {_kst(a['startsAt'])}")
    return "\n".join(lines)


def _merge(*groups: list[actions.Proposal]) -> list[actions.Proposal]:
    out: list[actions.Proposal] = []
    for p in (p for g in groups for p in g):
        if p not in out:
            out.append(p)
    return out[:5]


async def _ai_once(key: str, prompt: str, metrics: dict[str, str]) -> dict | None:
    """같은 key 는 쿨다운 안에 AI 를 다시 부르지 않는다 (CLAUDE.md AI 원칙)."""
    if time.time() - _last_ai.get(key, 0) <= get_settings().ai_cooldown_min * 60:
        return None
    _last_ai[key] = time.time()
    _stats["ai_calls"] += 1
    ai = await llm.analyze(prompt, metrics)
    if ai is None:
        _stats["ai_fail"] += 1
    return ai


async def handle_alert(a: dict) -> None:
    _stats["alerts"] += 1
    lb, an = a.get("labels", {}), a.get("annotations", {})
    fp = a.get("fingerprint", "")
    if a.get("status") == "resolved":
        text = f"✅ *[해결됨] {lb.get('alertname')}* — {an.get('summary', '')}"
        await send(text, [], fp, resolved=True)
        return
    # 경보가 오면 전체를 한 번 점검해서 '어디가 문제인지'를 같이 보여 준다
    d = await diagnose.run()
    extra = await prom.snapshot(prom.queries_for_alert(lb), base=False)
    ai = await _ai_once(fp or lb.get("alertname", ""), alert_text(a), d.as_metrics() | extra)
    proposals = _merge(actions.propose(lb, ai), d.proposals)
    icon = "🚨" if lb.get("severity") == "critical" else "⚠️"
    title = f"{icon} 경보 {lb.get('alertname')} · {d.headline}"
    section = alert_section(a)
    await send(
        report.text(d, title, section, ai),
        proposals,
        fp,
        blocks=report.blocks(d, title, section, ai),
    )


async def post_status(thread_ts: str | None = None, prefix: str = "겜누리") -> diagnose.Diagnosis:
    """종합 점검 → Slack. 이상이 있을 때만 AI 를 부른다 (정상이면 숫자만)."""
    d = await diagnose.run()
    ai = None
    if d.status in (diagnose.WARN, diagnose.CRIT):
        ai = await _ai_once(
            "status", "정기 점검에서 이상이 보인다. 원인을 판단해 줘.", d.as_metrics()
        )
    title = report.title_for(d, prefix)
    await send(
        report.text(d, title, "", ai),
        d.proposals,
        blocks=report.blocks(d, title, "", ai),
        thread_ts=thread_ts,
    )
    return d


async def status_loop() -> None:
    """STATUS_REPORT_MIN 마다 '정상 작동 중' 또는 '주의 필요' 상태 보고."""
    minutes = get_settings().status_report_min
    if minutes <= 0:
        return
    while True:
        await asyncio.sleep(minutes * 60)
        try:
            await post_status()
        except Exception as e:  # noqa: BLE001 — 보고 실패가 ai-monitor 를 멈추지 않게
            print(f"[status] 점검 실패 {type(e).__name__}: {e}")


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
        d = await diagnose.run()
        day = await prom.snapshot(
            {
                "어제 많이 쓰인 API TOP5": (
                    f"topk(5, sum by (handler) (increase({prom.REQ}[1d])))"
                ),
                "어제 5xx 수": f"sum(increase({prom.REQ_5XX}[1d])) or vector(0)",
            },
            base=False,
        )
        ai = await llm.analyze(
            "하루 운영 리포트를 써 줘. cause 에 하루 요약을 쓴다.", d.as_metrics() | day
        )
        title = f"📋 {nxt:%m-%d} 운영 리포트 · {d.headline}"
        section = "\n".join(f"*{k}* {v}" for k, v in day.items())
        await send(
            report.text(d, title, section, ai),
            d.proposals,
            blocks=report.blocks(d, title, section, ai),
        )


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    tasks = [
        asyncio.create_task(daily_report_loop()),
        asyncio.create_task(status_loop()),
        asyncio.create_task(watch.loop()),  # 자동 감시: 이상 → 바로 알림, 복구 → ✅
    ]
    await slack_ui.start()
    yield
    for t in tasks:
        t.cancel()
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


@app.get("/status")
async def status() -> dict:
    """지금 종합 점검 결과 (JSON). Slack 으로 보내지 않는다."""
    d = await diagnose.run()
    return {"status": d.status, "headline": d.headline, **asdict(d)}


@app.post("/status/report")
async def status_report() -> dict:
    """종합 점검을 Slack 으로 보낸다 (dev/scripts/status.sh)."""
    d = await post_status()
    return {"status": d.status, "headline": d.headline}


@app.get("/health")
async def health() -> dict:
    s = get_settings()
    return {
        "status": "ok",
        "ai": bool(s.gemini_api_key and s.ai_model),
        "slack": bool(s.slack_webhook_url),
        "slack_interactive": slack_ui.enabled(),
        "action_mode": s.action_mode,
        "watch_interval_sec": s.watch_interval_sec,
    }


@app.get("/metrics", response_class=PlainTextResponse)
async def metrics() -> str:
    stats = {**_stats, **actions.stats, **watch.stats}
    return "".join(f"ai_monitor_{k}_total {v}\n" for k, v in stats.items())
