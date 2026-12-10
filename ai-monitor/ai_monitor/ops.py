"""⑤ 배포 전후 비교 · ⑥ 주간 용량 보고.

⑤ CI(또는 사람)가 배포 직후 POST /deploys {"service": "price-svc", "version": "abc123"} 를 보내면
   DEPLOY_COMPARE_MIN(10)분 뒤 '배포 전 10분'과 '배포 후 10분'의 응답 시간 · 5xx · 메모리 · 재시작을
   비교하고, AI 가 "괜찮음 / 지켜보기 / 롤백 검토"를 판단해 Slack 으로 보낸다.
⑥ 매주 CAPACITY_REPORT_WEEKDAY · HOUR 에 지난 7일 추세로 디스크 · 메모리가 언제 가득 찰지 계산하고,
   AI 가 증설 · 정리 계획을 제안한다.
"""

import asyncio
import time
from datetime import datetime, timedelta, timezone

import httpx

from ai_monitor import actions, diagnose, llm, prom, store
from ai_monitor.config import get_settings

KST = timezone(timedelta(hours=9))
SVC_SWARM = "container_label_com_docker_swarm_service_name"
SVC_COMPOSE = "container_label_com_docker_compose_service"


# ── ⑤ 배포 전후 비교 ────────────────────────────────────────────────


def _svc_filter(service: str) -> tuple[str, str]:
    """(backend 지표 라벨 조건, cadvisor 라벨 조건)"""
    s = get_settings()
    short = service.removesuffix("-svc")
    backend = f'service=~"{short}|{service}"'
    if s.action_mode == "swarm":
        container = f'{SVC_SWARM}="{s.action_stack}_{service}"'
    else:
        container = f'{SVC_COMPOSE}="{service}"'
    return backend, container


def compare_queries(service: str, minutes: int) -> dict[str, str]:
    b, c = _svc_filter(service)
    w = f"{minutes}m"
    req = f"http_requests_total{{{prom.USER_REQ},{b}}}"
    err = f'http_requests_total{{{prom.USER_REQ},{b},status=~"5.."}}'
    return {
        "p95 응답 시간(초)": (
            "histogram_quantile(0.95, sum by (le) "
            f"(rate(http_request_duration_seconds_bucket{{{b}}}[{w}])))"
        ),
        "5xx 비율": f"(sum(rate({err}[{w}])) or vector(0)) / sum(rate({req}[{w}]))",
        "초당 요청": f"sum(rate({req}[{w}]))",
        "메모리(MB)": f"sum(avg_over_time(container_memory_working_set_bytes{{{c}}}[{w}])) / 1e6",
        "CPU(코어)": f"sum(rate(container_cpu_usage_seconds_total{{{c}}}[{w}]))",
        "재시작·OOM": f"sum(increase(container_oom_events_total{{{c}}}[{w}])) or vector(0)",
    }


async def _value(client: httpx.AsyncClient, query: str) -> float | None:
    try:
        r = await prom.instant(client, query)
        return float(r[0]["value"][1]) if r else None
    except Exception:  # noqa: BLE001
        return None


async def compare(service: str, minutes: int) -> list[tuple[str, float | None, float | None]]:
    """[(지표, 배포 전, 배포 후)] — 지금 기준 '최근 minutes' = 후, 'minutes 만큼 더 전' = 전."""
    out = []
    async with httpx.AsyncClient() as client:
        for name, q in compare_queries(service, minutes).items():
            after = await _value(client, q)
            before = await _value(client, f"({q}) offset {minutes}m")
            out.append((name, before, after))
    return out


def _fmt(v: float | None) -> str:
    return "–" if v is None else f"{v:.3g}"


def _change(before: float | None, after: float | None) -> str:
    if before is None or after is None:
        return ""
    if before == 0:
        return "" if after == 0 else " (새로 생김)"
    pct = (after - before) / before
    arrow = "▲" if pct > 0 else "▼"
    return f" ({arrow}{abs(pct):.0%})" if abs(pct) >= 0.05 else " (변화 없음)"


DEPLOY_PROMPT = """{header}
{service} 를 배포했다 (버전 {version}). 배포 전 {m}분과 배포 후 {m}분의 지표를 비교했다.
응답 시간 · 5xx 가 크게 나빠졌거나 재시작/OOM 이 생겼으면 '롤백 검토', 조금 나빠졌으면 '지켜보기',
비슷하거나 좋아졌으면 '괜찮음'. 요청이 거의 없으면 비교가 어렵다고 말한다.
반드시 다음 JSON 하나만 출력한다:
{{"verdict": "괜찮음|지켜보기|롤백 검토", "reason": "근거 두 문장", "next": "다음에 할 일 한 문장"}}

[비교 (전 → 후)]
{rows}
"""


async def deploy_report(service: str, version: str) -> tuple[str, list[dict], list]:
    m = get_settings().deploy_compare_min
    rows = await compare(service, m)
    table = "\n".join(f"{n}: {_fmt(b)} → {_fmt(a)}{_change(b, a)}" for n, b, a in rows)
    ai = await llm.ask(
        DEPLOY_PROMPT.format(
            header=llm.header(), service=service, version=version, m=m, rows=table
        ),
        "verdict",
    )
    verdict = (ai or {}).get("verdict", "AI 판단 없음")
    icon = {"괜찮음": "🟢", "지켜보기": "🟡", "롤백 검토": "🔴"}.get(verdict, "⚪")
    title = f"{icon} 배포 확인 {service} {version} — {verdict}"
    fields = [
        {"type": "mrkdwn", "text": f"*{n}*\n{_fmt(b)} → {_fmt(a)}{_change(b, a)}"}
        for n, b, a in rows
    ]
    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": title[:150]}},
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*배포 전 {m}분 → 배포 후 {m}분*"},
            "fields": fields[:10],
        },
    ]
    if ai:
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*AI 판단* {ai.get('reason', '')}\n*다음* {ai.get('next', '')}"[:2900],
                },
            }
        )
    proposals = []
    if verdict == "롤백 검토":  # 롤백 버튼 대신 재시작만 (롤백은 CI 로 이전 버전을 다시 배포)
        proposals = [p for p in [actions.Proposal("restart", service)] if actions.validate(p)]
        blocks.append(
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": "롤백은 CI 에서 이전 이미지 태그로 다시 "
                        "배포하세요 (ai-monitor 는 이미지를 바꾸지 않습니다).",
                    }
                ],
            }
        )
    return f"*{title}*\n{table}\n{(ai or {}).get('reason', '')}", blocks, proposals


def record_deploy(service: str, version: str) -> dict:
    now = time.time()
    item = {
        "service": service,
        "version": version,
        "at": now,
        "at_kst": datetime.fromtimestamp(now, KST).strftime("%m-%d %H:%M"),
    }
    rows = store.load("deploys", [])
    rows.append(item)
    store.save("deploys", rows[-100:])
    return item


def recent_deploys(n: int = 20) -> list[dict]:
    """최근 배포 n개 (지표용: 라벨 값의 따옴표 · 줄바꿈은 뺀다)."""
    clean = lambda v: "".join(c for c in str(v) if c not in '"\\\n')[:40]  # noqa: E731
    return [
        {"service": clean(r["service"]), "version": clean(r["version"]), "ts": r["at"]}
        for r in store.load("deploys", [])[-n:]
    ]


async def deploy_later(service: str, version: str) -> None:
    from ai_monitor.main import send  # 순환 import 방지

    await asyncio.sleep(get_settings().deploy_compare_min * 60)
    try:
        text, blocks, proposals = await deploy_report(service, version)
        await send(text, proposals, blocks=blocks)
    except Exception as e:  # noqa: BLE001
        print(f"[deploy] 비교 실패 {type(e).__name__}: {e}")


# ── ⑥ 주간 용량 보고 ────────────────────────────────────────────────

NODE = 'job="node"'
CAPACITY_QUERIES = {
    # 남은 공간이 0 이 되기까지 일 수 (지난 7일 추세). 음수 · 없음 = 줄지 않음
    "디스크 가득까지(일)": (
        f"min by (instance) ((node_filesystem_avail_bytes{{{NODE},{diagnose.FS}}}) / "
        f"clamp_min(-deriv(node_filesystem_avail_bytes{{{NODE},{diagnose.FS}}}[7d]), 1e-9) / 86400)"
    ),
    "디스크 사용률(지금)": diagnose.DISK_Q,
    "메모리 사용률 7일 최대": f"max_over_time(({diagnose.MEM_Q})[7d:30m])",
    "CPU 사용률 7일 최대": f"max_over_time(({diagnose.CPU_Q})[7d:30m])",
    "CPU 사용률 7일 평균": f"avg_over_time(({diagnose.CPU_Q})[7d:30m])",
    "컨테이너 메모리 7일 증가 상위(MB)": (
        "topk(3, (sum by (container_label_com_docker_swarm_service_name, "
        "container_label_com_docker_compose_service) (container_memory_working_set_bytes) - "
        "sum by (container_label_com_docker_swarm_service_name, "
        "container_label_com_docker_compose_service) "
        "(container_memory_working_set_bytes offset 7d)) / 1e6)"
    ),
}

CAPACITY_PROMPT = """{header}
지난 7일 지표로 주간 용량 보고를 쓴다.
디스크가 30일 안에 가득 차거나 메모리 최대가 85%를 넘는 노드는
구체적인 조치(정리 대상 · 증설 크기 · 서비스 옮기기)를 제안한다.
여유가 있으면 '여유 있음'이라고 쓴다.
반드시 다음 JSON 하나만 출력한다:
{{"summary": "한두 문장", "risks": ["위험 (노드 · 자원 · 언제)"],
  "plan": ["이번 주 할 일 (최대 3개)"]}}

[지표]
{rows}
"""


async def capacity_rows() -> dict[str, str]:
    out = {}
    async with httpx.AsyncClient() as client:
        for name, q in CAPACITY_QUERIES.items():
            try:
                r = await prom.instant(client, q)
            except Exception:  # noqa: BLE001
                out[name] = "조회 실패"
                continue
            vals = []
            for x in r[:6]:
                m = x["metric"]
                who = m.get("instance") or m.get(SVC_SWARM) or m.get(SVC_COMPOSE) or "전체"
                v = float(x["value"][1])
                if "일)" in name:
                    vals.append(f"{who} {'줄지 않음' if v <= 0 or v > 3650 else f'{v:.0f}일'}")
                elif "MB" in name:
                    vals.append(f"{actions.normalize(who)} {v:+.0f}MB")
                else:
                    vals.append(f"{who} {v:.0%}")
            out[name] = ", ".join(vals) or "측정 안 함"
    return out


async def capacity_report() -> tuple[str, list[dict]]:
    rows = await capacity_rows()
    table = "\n".join(f"- {k}: {v}" for k, v in rows.items())
    ai = await llm.ask(CAPACITY_PROMPT.format(header=llm.header(), rows=table), "summary")
    title = f"📈 주간 용량 보고 · {datetime.now(KST):%m-%d}"
    text = f"*판단* {(ai or {}).get('summary', 'AI 판단 없음')}"
    if ai and ai.get("risks"):
        text += "\n*위험*\n" + "\n".join(f"• {r}" for r in ai["risks"])
    if ai and ai.get("plan"):
        text += "\n*이번 주 할 일*\n" + "\n".join(f"☐ {p}" for p in ai["plan"])
    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": title}},
        {"type": "section", "text": {"type": "mrkdwn", "text": text[:2900]}},
        {"type": "section", "text": {"type": "mrkdwn", "text": ("*지난 7일*\n" + table)[:2900]}},
    ]
    return f"*{title}*\n{text}\n{table}", blocks


async def capacity_loop() -> None:
    s = get_settings()
    if s.capacity_report_weekday < 0:
        return
    from ai_monitor.main import send

    while True:
        now = datetime.now(KST)
        days = (s.capacity_report_weekday - now.weekday()) % 7
        nxt = (now + timedelta(days=days)).replace(
            hour=s.capacity_report_hour_kst, minute=5, second=0, microsecond=0
        )
        if nxt <= now:
            nxt += timedelta(days=7)
        await asyncio.sleep((nxt - now).total_seconds())
        try:
            text, blocks = await capacity_report()
            await send(text, [], blocks=blocks)
        except Exception as e:  # noqa: BLE001
            print(f"[capacity] 보고 실패 {type(e).__name__}: {e}")
