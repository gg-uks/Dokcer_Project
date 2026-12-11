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
import ipaddress
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse

from ai_monitor import (
    actions,
    diagnose,
    incidents,
    llm,
    logs,
    noc,
    noc_more,
    ops,
    ops_guard,
    pipeline,
    prom,
    qa,
    report,
    slack,
    slack_ui,
    watch,
)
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
    mute: dict | None = None,
) -> None:
    """대화형(블록 · 체크박스 · 버튼)이 켜져 있으면 봇으로, 아니거나 실패하면 웹훅으로.
    같은 경보의 해결(resolved) 알림은 처음 경보 메시지의 스레드에 단다.
    mute: [🔕 조용히] 버튼의 대상 (ops_guard.mute_target · {"kind": "watch"})."""
    sent = slack_ui.enabled() and await slack_ui.post_alert(
        text, proposals, fingerprint, resolved, blocks, thread_ts, mute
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
    if rb := ops_guard.runbook_line(lb.get("alertname", "")):
        lines.append(rb)
    return "\n".join(lines)


def _merge(*groups: list[actions.Proposal]) -> list[actions.Proposal]:
    out: list[actions.Proposal] = []
    for p in (p for g in groups for p in g):
        if p not in out:
            out.append(p)
    return out[:5]


async def _ai_once(
    key: str, prompt: str, metrics: dict[str, str], log_text: str = ""
) -> dict | None:
    """같은 key 는 쿨다운 안에 AI 를 다시 부르지 않는다 (CLAUDE.md AI 원칙)."""
    if time.time() - _last_ai.get(key, 0) <= get_settings().ai_cooldown_min * 60:
        return None
    _last_ai[key] = time.time()
    _stats["ai_calls"] += 1
    ai = await llm.analyze(prompt, metrics, log_text)
    if ai is None:
        _stats["ai_fail"] += 1
    return ai


def group_alerts(alerts: list[dict]) -> list[list[dict]]:
    """한 번에 온 경보를 (경보 이름, 상태)별로 묶는다.

    예: BackendServiceDown 이 서비스 5개에서 동시에 오면 메시지 5개가 아니라 1개.
    """
    groups: dict[tuple[str, str], list[dict]] = {}
    for a in alerts:
        key = (a.get("labels", {}).get("alertname", ""), a.get("status", ""))
        groups.setdefault(key, []).append(a)
    return list(groups.values())


def _targets(group: list[dict]) -> str:
    keys = ("service", "name", "connector", "consumergroup", "instance")
    found = [a.get("labels", {}).get(k) for a in group for k in keys if a.get("labels", {}).get(k)]
    return ", ".join(dict.fromkeys(found))


async def handle_resolved(group: list[dict]) -> None:
    """해결 알림: 처음 경보 스레드마다 한 번, 스레드를 모르는 것들은 한 줄로 모아서."""
    name = group[0].get("labels", {}).get("alertname")
    by_thread: dict[str | None, list[dict]] = {}
    for a in group:
        by_thread.setdefault(slack_ui.thread_of(a.get("fingerprint", "")), []).append(a)
    for _, alerts in by_thread.items():
        who = _targets(alerts)
        text = f"✅ *[해결됨] {name}*" + (f" — {who}" if who else "")
        if len(alerts) == 1:
            text += f" · {alerts[0].get('annotations', {}).get('summary', '')}"
        await send(text, [], alerts[0].get("fingerprint", ""), resolved=True)
        for a in alerts[1:]:  # 같은 스레드를 쓰던 나머지 기록도 지운다
            slack_ui.forget(a.get("fingerprint", ""))
        for a in alerts:  # ① 장애 기록을 닫고 보고서
            if inc := incidents.close(f"alert:{a.get('fingerprint', '')}", text):
                asyncio.create_task(post_incident_report(inc))


async def post_incident_report(inc: dict) -> None:
    """복구된 장애의 보고서를 처음 경보 스레드에 단다 (INCIDENT_REPORT=false 면 기록만)."""
    if not get_settings().incident_report:
        return
    try:
        md, path = await incidents.report(inc)
        note = f"\n_저장: {path} · GET /incidents/{inc['id']}_" if path else ""
        await send(incidents.slack_text(md)[:3800] + note, [], thread_ts=inc.get("thread_ts"))
    except Exception as e:  # noqa: BLE001
        print(f"[incident] 보고서 실패 {type(e).__name__}: {e}")


async def handle_alert(a: dict) -> None:
    await handle_group([a])


async def handle_group(group: list[dict]) -> None:
    _stats["alerts"] += len(group)
    if group[0].get("status") == "resolved":
        await handle_resolved(group)
        return
    a = group[0]
    lb = a.get("labels", {})
    fps = [g.get("fingerprint", "") for g in group]
    # 경보가 오면 전체를 한 번 점검해서 '어디가 문제인지'를 같이 보여 준다
    d = await diagnose.run()
    extra = await prom.snapshot(prom.queries_for_alert(lb), base=False)
    text_in = "\n\n".join(alert_text(g) for g in group[:5])
    # ② 경보 라벨 · 점검이 가리키는 서비스의 최근 오류 로그 (가려서)
    log_text = await logs.collect(logs.suspects(lb, d.proposals))
    ai = await _ai_once(
        fps[0] or lb.get("alertname", ""), text_in, d.as_metrics() | extra, log_text
    )
    proposals = _merge(*(actions.propose(g.get("labels", {}), ai) for g in group), d.proposals)
    icon = "🚨" if any(g.get("labels", {}).get("severity") == "critical" for g in group) else "⚠️"
    many = f" ×{len(group)}" if len(group) > 1 else ""
    # 점검이 정상이면 제목 끝에 '정상 작동 중' 대신 경보 설명 (경보인데 정상이라 보이면 헷갈림)
    summary = a.get("annotations", {}).get("summary", "")
    tail = d.headline if d.status not in (diagnose.OK, diagnose.NA) else summary or "점검 이상 없음"
    title = f"{icon} 경보 {lb.get('alertname')}{many} · {tail}"
    section = alert_section(a)
    if len(group) > 1:
        section += f"\n*대상 {len(group)}개* {_targets(group)}"
    await send(
        report.text(d, title, section, ai),
        proposals,
        fps[0],
        blocks=report.blocks(d, title, section, ai),
        mute=ops_guard.mute_target(lb),
    )
    slack_ui.link_threads(fps[0], fps[1:])
    key = f"alert:{fps[0]}"
    # 장애 기록의 첫 줄 = 경보 설명 (점검이 정상이어도 무슨 경보인지 남게)
    incidents.open_incident(key, title, ([summary] if summary else []) + d.findings, ai)
    incidents.link_thread(key, slack_ui.thread_of(fps[0]))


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
        asyncio.create_task(watch.probe_loop()),  # 1초 빠른 확인 → 이상이면 점검을 바로 깨움
        asyncio.create_task(pipeline.loop()),  # ③ 데이터 파이프라인 이상 탐지
        asyncio.create_task(ops.capacity_loop()),  # ⑥ 주간 용량 보고
        asyncio.create_task(ops_guard.watchdog_loop()),  # Prometheus · Alertmanager 감시
        asyncio.create_task(noc.refresh_loop()),  # 관제상황판을 보는 동안 1초마다 미리 만듦
    ]
    await slack_ui.start()
    yield
    for t in tasks:
        t.cancel()
    await slack_ui.stop()


app = FastAPI(title="겜누리 ai-monitor", lifespan=lifespan)


@app.middleware("http")
async def internal_only_writes(request: Request, call_next):  # noqa: ANN001, ANN201
    """보기(GET · HEAD)는 누구나, 쓰기(POST 등)는 내부망(Alertmanager · 스크립트)에서만.

    운영에서 관제 화면(/noc)을 관리자 대역에 열어도 가짜 경보 · 감시 신호 · AI 호출은 못 하게.
    """
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        host = request.client.host if request.client else ""
        if not _internal(host):
            return JSONResponse({"detail": "내부망에서만 쓸 수 있습니다"}, status_code=403)
    return await call_next(request)


def _internal(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host in ("testclient", "localhost")
    nets = [n.strip() for n in get_settings().internal_cidrs.split(",") if n.strip()]
    return any(ip in ipaddress.ip_network(n, strict=False) for n in nets)


@app.post("/alerts")
async def alerts(req: Request) -> dict:
    try:
        payload = await req.json()
    except ValueError as e:  # 빈 본문 · 깨진 JSON → 400 (500 이 아니라)
        raise HTTPException(status_code=400, detail="Alertmanager webhook JSON 이 아님") from e
    alerts_in = payload.get("alerts", [])
    if any(a.get("labels", {}).get("alertname") == "Watchdog" for a in alerts_in):
        ops_guard.heartbeat()  # 경로를 잘못 타고 와도 경보로 다루지 않는다
        payload["alerts"] = [
            a for a in alerts_in if a.get("labels", {}).get("alertname") != "Watchdog"
        ]
    for group in group_alerts(payload.get("alerts", [])):
        asyncio.create_task(handle_group(group))  # Alertmanager 에는 바로 200 (재전송 폭주 방지)
    return {"received": len(payload.get("alerts", []))}


@app.get("/noc", response_class=HTMLResponse, include_in_schema=False)
async def noc_page() -> HTMLResponse:
    """직접 만든 관제 화면 (겜누리 디자인). 데이터는 /noc/data 를 2초마다 읽는다.

    브라우저가 예전 화면을 들고 있지 않게 캐시하지 않는다.
    새 배포는 /noc/data 의 page 값이 바뀌면 열린 화면이 알아서 새로고침한다.
    """
    return HTMLResponse(noc.PAGE.read_text(encoding="utf-8"), headers={"Cache-Control": "no-store"})


@app.get("/noc/data")
async def noc_data() -> dict:
    return {**await noc.data(), "page": noc.page_version()}


@app.get("/noc/logs")
async def noc_logs(kind: str = "bad", service: str = "", node: str = "", limit: int = 60) -> dict:
    """관제상황판 로그: kind = bad(오류 · 경고) · ok(정상) · access(접속 기록).

    service(정규식) · node 를 주면 그 구성요소 · 노드의 로그만 (상세 창).
    """
    return await noc_more.logs(kind, service, node, limit)


@app.post("/heartbeat")
async def heartbeat() -> dict:
    """Alertmanager 가 Watchdog(늘 울리는 경보)을 1분마다 보낸다. 끊기면 Slack 직접 알림."""
    ops_guard.heartbeat()
    return {"ok": True}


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


# ── AI 추가 기능 (①~⑥) ──────────────────────────────────────────────


@app.get("/incidents")
async def incident_list() -> list[dict]:
    """① 최근 장애 기록 (요약)."""
    return [
        {k: i[k] for k in ("id", "title", "started_at", "ended_at", "thread_ts")}
        for i in incidents.recent()
    ]


@app.get("/incidents/board")
async def incident_board() -> list[dict]:
    """관제 현황판(Grafana '00 관제 현황판')의 장애 현황 표 — 사람이 읽는 값으로."""
    return incidents.board()


@app.get("/incidents/{iid}", response_class=PlainTextResponse)
async def incident_markdown(iid: str) -> str:
    """① 장애 보고서 마크다운 (AI 없이 타임라인으로)."""
    if not (inc := incidents.get(iid)):
        raise HTTPException(status_code=404, detail="그런 장애 기록이 없음")
    return incidents.to_markdown(inc, None)


@app.post("/deploys")
async def deploy(req: Request) -> dict:
    """⑤ 배포 알림. CI 가 배포 직후 {"service": "price-svc", "version": "abc123"} 을 보낸다."""
    try:
        body = await req.json()
    except ValueError as e:
        raise HTTPException(status_code=400, detail="JSON 이 아님") from e
    service, version = str(body.get("service", "")), str(body.get("version", ""))[:40]
    if service not in actions.services():
        raise HTTPException(status_code=400, detail="ACTION_SERVICES 에 없는 서비스")
    item = ops.record_deploy(service, version)
    asyncio.create_task(ops.deploy_later(service, version))
    return {"recorded": item, "compare_after_min": get_settings().deploy_compare_min}


@app.get("/pipeline")
async def pipeline_status() -> dict:
    """③ 지금 파이프라인 점검 결과 (Slack 안 보냄 · 중복 거르기 없음)."""
    return {
        "anomalies": [
            a.__dict__ | {"proposals": [p.value for p in a.proposals]}
            for a in await pipeline.check()
        ]
    }


@app.post("/pipeline/report")
async def pipeline_report() -> dict:
    """③ 파이프라인 점검 → Slack (이상이 없으면 🟢 한 줄)."""
    found = await pipeline.check()
    if not found:
        await send("🟢 *데이터 파이프라인 정상* — 수집 · 정제 · 저장 이상 없음", [])
        return {"anomalies": 0}
    ai = await pipeline.interpret(found)
    text, blocks = pipeline.render(found, ai)
    proposals = list(dict.fromkeys(p for a in found for p in a.proposals))[:5]
    await send(text, proposals, blocks=blocks)
    return {"anomalies": len(found)}


@app.post("/capacity/report")
async def capacity_report() -> dict:
    """⑥ 주간 용량 보고를 지금 보낸다."""
    text, blocks = await ops.capacity_report()
    await send(text, [], blocks=blocks)
    return {"sent": True}


@app.post("/ask")
async def ask(req: Request) -> dict:
    """④ 질문 응답 시험용 (Slack 멘션과 같은 처리, 결과를 JSON 으로)."""
    try:
        body = await req.json()
    except ValueError as e:
        raise HTTPException(status_code=400, detail="JSON 이 아님") from e
    return {"answer": await qa.answer(str(body.get("question", "")))}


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
    out = "".join(f"ai_monitor_{k}_total {v}\n" for k, v in stats.items())
    # 상태 게이지 — 관제 현황판 배너가 경보 규칙(for:)을 기다리지 않고 바로 바뀐다
    out += f"ai_monitor_watch_level {watch.level['value']}\n"
    out += f"ai_monitor_watch_check_seconds {watch.level['tick_sec']}\n"
    out += f"ai_monitor_incidents_open {incidents.open_count()}\n"
    out += f"ai_monitor_heartbeat_age_seconds {ops_guard.heartbeat_age():.0f}\n"
    # 배포 기록 (POST /deploys) → Grafana 에 세로선 (값 = 배포 시각)
    for row in ops.recent_deploys(20):
        out += (
            f'ai_monitor_deploy_timestamp_seconds{{service="{row["service"]}",'
            f'version="{row["version"]}"}} {row["ts"]:.0f}\n'
        )
    return out
