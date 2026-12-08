"""Prometheus 조회. 경보 하나에 대해 '지금 상황'을 숫자 몇 개로 요약한다.

원본 로그·개인정보는 AI 에 보내지 않는다.
"""

import httpx

from ai_monitor.config import get_settings

# Prometheus 수집(/metrics) · 상태 확인(/health) 요청은 사용자 요청이 아니므로 뺀다
USER_REQ = 'handler!~"/metrics|/health.*"'
REQ = f"http_requests_total{{{USER_REQ}}}"
REQ_5XX = f'http_requests_total{{{USER_REQ},status=~"5.."}}'
EMPTY = "값 없음"
FAILED = "조회 실패"

# 경보와 상관없이 늘 함께 보는 클러스터 상태
BASE_QUERIES: dict[str, str] = {
    "수집 대상 중 내려간 것": "count(up == 0) or vector(0)",
    "Kafka 살아 있는 브로커": "kafka_brokers",
    "Connect 실패 작업 수": "sum(kafka_connect_task_failed) or vector(0)",
    "Consumer 밀린 메시지(최대)": "max(kafka_consumergroup_lag_sum) or vector(0)",
    "Backend 5분 사용자 요청 수": f"sum(increase({REQ}[5m])) or vector(0)",
    # 5xx 가 0건이어도 0 이 나오도록 분자에 or vector(0)
    "Backend 5분 5xx 비율": (f"(sum(rate({REQ_5XX}[5m])) or vector(0)) / sum(rate({REQ}[5m]))"),
    "Backend p95 지연(초)": (
        "histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket[5m])))"
    ),
}


async def instant(client: httpx.AsyncClient, query: str) -> list[dict]:
    r = await client.get(
        f"{get_settings().prometheus_url}/api/v1/query", params={"query": query}, timeout=10
    )
    r.raise_for_status()
    return r.json()["data"]["result"]


def _fmt(result: list[dict]) -> str:
    if not result:
        return EMPTY
    parts = []
    for s in result[:8]:
        label = ",".join(f"{k}={v}" for k, v in s["metric"].items() if k != "__name__")
        val = float(s["value"][1])
        parts.append(f"{label or '전체'}: {val:.4g}")
    return "; ".join(parts)


async def snapshot(extra: dict[str, str] | None = None, base: bool = True) -> dict[str, str]:
    """{설명: 값} — 실패한 질의는 '조회 실패'로 남긴다. base=False 면 extra 만."""
    queries = {**(BASE_QUERIES if base else {}), **(extra or {})}
    out: dict[str, str] = {}
    async with httpx.AsyncClient() as client:
        for name, q in queries.items():
            try:
                out[name] = _fmt(await instant(client, q))
            except Exception:  # noqa: BLE001
                out[name] = FAILED
    return out


def queries_for_alert(labels: dict[str, str]) -> dict[str, str]:
    """경보 종류에 맞춰 더 볼 지표."""
    name = labels.get("alertname", "")
    extra: dict[str, str] = {}
    if name.startswith("Kafka"):
        extra["파티션별 ISR 최소"] = "min(kafka_topic_partition_in_sync_replica)"
        extra["그룹별 lag"] = "sum by (consumergroup) (kafka_consumergroup_lag_sum)"
    if "Connect" in name and labels.get("connector"):
        c = labels["connector"]
        extra["해당 커넥터 작업"] = f'kafka_connect_tasks{{connector="{c}"}}'
    if labels.get("instance"):
        i = labels["instance"].split(":")[0]
        extra["해당 노드 CPU 사용률"] = (
            f'1 - avg(rate(node_cpu_seconds_total{{mode="idle",instance=~"{i}.*"}}[5m]))'
        )
        extra["해당 노드 메모리 여유율"] = (
            f'node_memory_MemAvailable_bytes{{instance=~"{i}.*"}}'
            f' / node_memory_MemTotal_bytes{{instance=~"{i}.*"}}'
        )
    svc = labels.get("container_label_com_docker_swarm_service_name") or labels.get("service")
    if svc:
        extra["해당 서비스 컨테이너 수"] = (
            f'count(container_last_seen{{container_label_com_docker_swarm_service_name="{svc}"}})'
        )
    return extra
