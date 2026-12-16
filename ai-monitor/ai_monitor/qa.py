"""④ Slack 질문 응답 — "@Gamenuri Alert 어제 밤에 왜 느렸어?"

  1) AI 가 질문을 보고 아래 [질의 목록]에서 필요한 것 · 기간 · 몇 시간 전인지 고른다 (JSON)
  2) ai-monitor 가 그 PromQL 만 실행한다 (AI 가 만든 PromQL 은 실행하지 않는다)
  3) AI 가 조회 결과만 근거로 답한다 (JSON) → 질문 스레드에 답글
사람이 물을 때만 부르고, 하루 QA_DAILY_LIMIT 번까지. AI 가 없으면 지금 상태 요약으로 답한다.
"""

import re
import time
from datetime import datetime, timedelta, timezone

import httpx

from ai_monitor import diagnose, incidents, llm, prom, store
from ai_monitor.config import get_settings

KST = timezone(timedelta(hours=9))
NODE = 'job="node"'
REQ = prom.REQ
SVC = "container_label_com_docker_swarm_service_name,container_label_com_docker_compose_service"

# 이름 → (설명, PromQL). 기간이 있으면 max_over_time 으로 감싼다
QUERIES: dict[str, tuple[str, str]] = {
    "cpu": ("노드별 CPU 사용률", diagnose.CPU_Q),
    "memory": ("노드별 메모리 사용률", diagnose.MEM_Q),
    "disk": ("노드별 디스크 사용률", diagnose.DISK_Q),
    "network_errors": ("노드별 네트워크 오류·드롭(초당)", diagnose.NET_ERR_Q),
    "requests": ("서비스별 사용자 요청 수(초당)", f"sum by (service) (rate({REQ}[5m]))"),
    "latency_p95": (
        "서비스별 p95 응답 시간(초)",
        "histogram_quantile(0.95, sum by (service, le) "
        "(rate(http_request_duration_seconds_bucket[5m])))",
    ),
    "errors_5xx": (
        "서비스별 5xx 비율",
        f"sum by (service) (rate({prom.REQ_5XX}[5m])) / sum by (service) (rate({REQ}[5m]))",
    ),
    "container_memory": (
        "컨테이너별 메모리(바이트) 상위",
        f"topk(5, sum by ({SVC}) (container_memory_working_set_bytes{{{diagnose.CT}}}))",
    ),
    "container_cpu": (
        "컨테이너별 CPU(코어) 상위",
        f"topk(5, sum by ({SVC}) (rate(container_cpu_usage_seconds_total{{{diagnose.CT}}}[5m])))",
    ),
    "oom": (
        "컨테이너 OOM 횟수(1시간)",
        f"sum by ({SVC}) (increase(container_oom_events_total[1h])) > 0",
    ),
    "kafka_lag": (
        "consumer 그룹별 밀린 메시지",
        "max by (consumergroup) (kafka_consumergroup_lag_sum)",
    ),
    "connect_failed": ("커넥터별 실패 작업 수", "sum by (connector) (kafka_connect_task_failed)"),
    "collected": (
        "raw 토픽별 1시간 수집 건수",
        'sum by (topic) (increase(kafka_topic_partition_current_offset{topic=~"raw\\\\..+"}[1h]))',
    ),
    "targets_down": ("내려간 수집 대상", "up == 0"),
    "alerts": ("지금 울리는 경보", 'ALERTS{alertstate="firing"}'),
}
INTERNAL = {
    "status": "지금 종합 점검 결과 (4대 리소스 · 경로)",
    "incidents": "최근 장애 기록",
    "deploys": "최근 배포 기록",
    "error_logs": "서비스별 에러 로그 수와 최근 에러 줄 (최근 1시간, Loki)",
}
WINDOWS = {"now", "1h", "6h", "24h", "7d"}

PLAN = """{header}
운영자가 Slack 에서 물었다. 답하는 데 필요한 자료를 아래 목록에서 최대 4개 고른다.
window: now(지금 값) | 1h | 6h | 24h | 7d (그 기간의 최댓값).
ago_hours: 몇 시간 전 기준인지 (지금이면 0).
예) "어제 밤 11시쯤" → 지금 시각 기준으로 계산한 ago_hours, window "1h".
지금 시각: {now} KST
반드시 다음 JSON 하나만 출력한다:
{{"queries": [{{"name": "목록의 이름", "window": "now", "ago_hours": 0}}]}}

[자료 목록]
{catalog}

{question}"""

ANSWER = """{header}
운영자의 질문에 아래 조회 결과만 근거로 답한다. 숫자는 결과에 있는 것만 쓴다.
결과로 알 수 없으면 무엇을 더 보면 되는지 말한다. 짧고 분명하게, 사람이 읽기 쉽게.
반드시 다음 JSON 하나만 출력한다:
{{"answer": "답 (3~6문장, 핵심 숫자 포함)", "evidence": ["근거가 된 값 (최대 4개)"],
  "next": "더 확인할 것 (없으면 빈 문자열)"}}

{question}
{results}"""


def _catalog() -> str:
    rows = [f"- {k}: {v[0]}" for k, v in QUERIES.items()]
    rows += [f"- {k}: {v}" for k, v in INTERNAL.items()]
    return "\n".join(rows)


def _within_limit(user: str = "") -> str:
    """한도 안이면 "" , 넘었으면 사람에게 보여 줄 이유. 전체 한도 + 사람별 한도 (보안 A-03)."""
    s = get_settings()
    today = datetime.now(KST).strftime("%Y-%m-%d")
    usage = store.load("qa_usage", {"day": today, "count": 0})
    if usage.get("day") != today:
        usage = {"day": today, "count": 0}
    users: dict[str, int] = usage.setdefault("users", {})
    if usage["count"] >= s.qa_daily_limit:
        return f"오늘 질문 한도({s.qa_daily_limit}회)를 다 썼습니다. 내일 다시 물어 주세요."
    if user and users.get(user, 0) >= s.qa_user_daily_limit:
        n = s.qa_user_daily_limit
        return f"오늘 한 사람당 질문 한도({n}회)를 다 썼습니다. 내일 다시 물어 주세요."
    usage["count"] += 1
    if user:
        users[user] = users.get(user, 0) + 1
    store.save("qa_usage", usage)
    return ""


def build_query(name: str, window: str, ago: int) -> str | None:
    if name not in QUERIES:
        return None
    expr = QUERIES[name][1]
    off = f" offset {ago}h" if 0 < ago <= 24 * 7 else ""
    if window in WINDOWS and window != "now":
        return f"max_over_time(({expr})[{window}:5m]{off})"
    return f"({expr}){off}" if off else expr


def _label(metric: dict[str, str]) -> str:
    """사람이 읽는 이름: 컨테이너 라벨은 서비스 이름만, 나머지는 k=v."""
    for key in (
        "container_label_com_docker_swarm_service_name",
        "container_label_com_docker_compose_service",
    ):
        if metric.get(key):
            return metric[key]
    return ",".join(f"{k}={v}" for k, v in metric.items() if k not in ("__name__", "job"))


def _num(name: str, v: float) -> str:
    """바이트는 GB/MB, 비율은 %, 나머지는 유효숫자 3자리."""
    if "바이트" in name:
        return f"{v / 1e9:.2f}GB" if v >= 1e9 else f"{v / 1e6:.0f}MB"
    if "사용률" in name or "비율" in name:
        return f"{v:.1%}"
    return f"{v:.3g}"


def _fmt(result: list[dict], name: str = "") -> str:
    lines = [
        f"  {_label(r['metric']) or '전체'}: {_num(name, float(r['value'][1]))}"
        for r in result[:10]
    ]
    return "\n".join(lines) or "  (값 없음)"


async def _internal(name: str) -> str:
    if name == "status":
        d = await diagnose.run()
        return "\n".join(f"  {k}: {v}" for k, v in d.as_metrics().items())
    if name == "incidents":
        rows = incidents.recent(5)
        return (
            "\n".join(
                f"  {i['id']} {i['title']} ({'진행 중' if not i['ended_at'] else '복구됨'})"
                for i in rows
            )
            or "  (기록 없음)"
        )
    if name == "error_logs":
        return await _error_logs()
    if name == "deploys":
        rows = store.load("deploys", [])[-5:]
        return "\n".join(
            f"  {d['at_kst']} {d['service']} {d.get('version', '')}" for d in rows
        ) or ("  (기록 없음)")
    return "  (알 수 없음)"


async def _error_logs() -> str:
    url = get_settings().loki_url
    if not url:
        return "  (Loki 없음 — LOKI_URL 미설정)"
    try:
        async with httpx.AsyncClient() as client:
            r = await client.get(
                f"{url}/loki/api/v1/query",
                params={"query": 'sum by (service) (count_over_time({level="error"}[1h]))'},
                timeout=15,
            )
            r.raise_for_status()
            counts = sorted(
                (
                    (x["metric"].get("service", "?"), float(x["value"][1]))
                    for x in r.json()["data"]["result"]
                ),
                key=lambda kv: -kv[1],
            )[:5]
            lines = [f"  {svc}: {v:.0f}줄" for svc, v in counts] or [
                "  (최근 1시간 에러 로그 없음)"
            ]
            if counts:
                r2 = await client.get(
                    f"{url}/loki/api/v1/query_range",
                    params={
                        "query": f'{{level="error", service="{counts[0][0]}"}}',
                        "limit": 5,
                        "start": f"{int(time.time()) - 3600}000000000",
                    },
                    timeout=15,
                )
                r2.raise_for_status()
                recent = [v[1][:200] for st in r2.json()["data"]["result"] for v in st["values"]][
                    :5
                ]
                lines += [f"  최근 줄({counts[0][0]}): {ln}" for ln in recent]
        return "\n".join(lines)
    except Exception as e:  # noqa: BLE001
        return f"  (Loki 조회 실패 {type(e).__name__})"


async def gather(plan: list[dict]) -> str:
    out = []
    async with httpx.AsyncClient() as client:
        for q in plan[:4]:
            name = str(q.get("name", ""))
            if name in INTERNAL:
                out.append(f"[{name}] {INTERNAL[name]}\n{await _internal(name)}")
                continue
            window = str(q.get("window", "now"))
            try:
                ago = int(q.get("ago_hours") or 0)
            except (TypeError, ValueError):
                ago = 0
            query = build_query(name, window, ago)
            if not query:
                continue
            try:
                result = await prom.instant(client, query)
            except Exception as e:  # noqa: BLE001
                out.append(f"[{name}] 조회 실패 {type(e).__name__}")
                continue
            when = f"{ago}시간 전 기준 " if ago else ""
            span = "지금" if window == "now" else f"{window} 최댓값"
            desc = QUERIES[name][0]
            out.append(f"[{name}] {desc} ({when}{span})\n{_fmt(result, desc)}")
    return "\n\n".join(out)


def clean(text: str) -> str:
    return re.sub(r"<@[A-Z0-9]+>", "", text).strip()


async def answer(question: str, user: str = "") -> str:
    """Slack 에 보낼 답 (mrkdwn)."""
    question = clean(question)[:500]
    if not question:
        return (
            "무엇이 궁금한지 같이 적어 주세요. "
            "예) `@Gamenuri Alert 지금 메모리 제일 많이 쓰는 게 뭐야?`"
        )
    over = _within_limit(user)
    if over:
        return over
    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    asked = llm.data_block("질문", question, 500)
    plan = await llm.ask(
        PLAN.format(header=llm.header(), now=now, catalog=_catalog(), question=asked), "queries"
    )
    if not plan:  # AI 없음 → 지금 상태로 대신 답
        d = await diagnose.run()
        return f"(AI 없이 답합니다) 지금 상태: *{d.headline}*\n" + " / ".join(
            f"{i.name} {diagnose.ICON[i.status]} {i.summary}" for i in d.resources
        )
    started = time.time()
    results = await gather([q for q in plan.get("queries", []) if isinstance(q, dict)])
    ans = await llm.ask(
        ANSWER.format(
            header=llm.header(),
            question=asked,
            results=llm.data_block("조회 결과", results or "(없음)"),
        ),
        "answer",
    )
    if not ans:
        shown = llm.scrub(results)[:2500]
        return f"AI 답변을 만들지 못했습니다. 조회한 값은 이렇습니다.\n```{shown}```"
    lines = [ans["answer"]]
    if ans.get("evidence"):
        lines.append("*근거* " + " · ".join(str(e) for e in ans["evidence"][:4]))
    if ans.get("next"):
        lines.append(f"*더 볼 것* {ans['next']}")
    used = ", ".join(str(q.get("name")) for q in plan.get("queries", []) if isinstance(q, dict))
    lines.append(f"_조회: {used} · {time.time() - started:.1f}초_")
    return "\n".join(lines)
