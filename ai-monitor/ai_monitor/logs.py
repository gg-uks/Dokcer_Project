"""② 로그 기반 원인 분석 — 문제 서비스의 최근 '오류 줄'만 뽑아 가린 뒤 AI 에 함께 보낸다.

  - 최근 AI_LOG_WINDOW_MIN 분 · 오류로 보이는 줄만 · 최대 AI_LOG_LINES 줄 · 같은 줄은 ×N 으로 합침
  - 이메일 · IP · 토큰 · 비밀번호 · URL 쿼리 · 긴 숫자(카드 · 전화)는 [가림]으로 바꾼다
  - 사용자 데이터(리뷰 원문 등)가 섞이지 않도록 줄 길이를 자르고, 오류 줄 외에는 보내지 않는다
LOKI_URL 이 있으면 Loki 에서 읽는다 (Alloy 가 모은 로그 · swarm 의 어느 노드든 · 이미 가림 처리됨).
없으면 Docker 소켓으로 읽는다 (compose: 같은 프로젝트 컨테이너, swarm: manager 노드에서만).
"""

import asyncio
import re
import time
from collections import Counter

import httpx

from ai_monitor import actions
from ai_monitor.config import get_settings

ERROR_RE = re.compile(
    r"(error|exception|traceback|critical|fatal|panic|refused|timed? ?out|unavailable|denied|"
    r"\b5\d\d\b|killed|oom)",
    re.IGNORECASE,
)
MASKS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"xox[abprs]-[\w-]+|xapp-[\w-]+"), "[가림:slack]"),
    (re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+"), "[가림:jwt]"),
    (
        re.compile(r"(?i)(bearer|token|api[_-]?key|secret|password|passwd|pwd)([\"'=: ]+)\S+"),
        r"\1\2[가림]",
    ),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[가림:email]"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[가림:ip]"),
    (re.compile(r"(https?://[^\s?]+)\?\S+"), r"\1?[가림]"),
    (re.compile(r"\b[A-Za-z0-9_\-]{32,}\b"), "[가림:key]"),
    (re.compile(r"\b\d{9,}\b"), "[가림:num]"),
]


def mask(line: str) -> str:
    for pattern, repl in MASKS:
        line = pattern.sub(repl, line)
    return line


def pick_errors(text: str, limit: int) -> list[str]:
    """오류 줄만, 가리고, 같은 줄은 합쳐서 최근 것부터 limit 줄."""
    lines = [mask(ln.strip())[:300] for ln in text.splitlines() if ERROR_RE.search(ln)]
    # 시각 · 요청 ID 처럼 매번 바뀌는 앞부분 때문에 같은 오류가 다르게 보이지 않게 숫자를 묶는다
    counts = Counter(re.sub(r"\d+", "#", ln) for ln in lines)
    seen: set[str] = set()
    out: list[str] = []
    for ln in reversed(lines):
        key = re.sub(r"\d+", "#", ln)
        if key in seen:
            continue
        seen.add(key)
        out.append(f"{ln}  (×{counts[key]})" if counts[key] > 1 else ln)
        if len(out) >= limit:
            break
    return list(reversed(out))


def _read(svc: str, since: int) -> str:
    s = get_settings()
    client = actions._docker()
    if s.action_mode == "swarm":
        raw = client.services.get(f"{s.action_stack}_{svc}").logs(
            stdout=True, stderr=True, since=since, tail=3000
        )
        return b"".join(raw).decode("utf-8", "replace")
    labels = [f"com.docker.compose.project={s.action_compose_project}"]
    labels.append(f"com.docker.compose.service={svc}")
    parts = []
    for c in client.containers.list(all=True, filters={"label": labels}):
        parts.append(c.logs(since=since, tail=3000).decode("utf-8", "replace"))
    return "\n".join(parts)


async def _read_loki(svc: str, since: int) -> str:
    """Loki 에서 그 서비스의 최근 로그 (오류 후보만 서버에서 거른다)."""
    s = get_settings()
    words = "error|exception|traceback|critical|fatal|panic|refused|timeout"
    query = f'{{service="{svc}"}} |~ "(?i)({words})"'
    async with httpx.AsyncClient() as client:
        r = await client.get(
            f"{s.loki_url}/loki/api/v1/query_range",
            params={
                "query": query,
                "start": f"{since}000000000",
                "limit": 1000,
                "direction": "forward",
            },
            timeout=15,
        )
        r.raise_for_status()
    lines = [v[1] for stream in r.json()["data"]["result"] for v in stream["values"]]
    return "\n".join(lines)


async def collect(services: list[str]) -> str:
    """서비스 최대 2개의 오류 로그 요약. 조치 모드가 off 거나 실패하면 빈 문자열."""
    s = get_settings()
    if not s.ai_logs or (s.action_mode == "off" and not s.loki_url):
        return ""
    since = int(time.time()) - s.ai_log_window_min * 60
    out: list[str] = []
    for svc in list(dict.fromkeys(services))[:2]:
        if svc not in actions.services():  # 허용 목록 밖(DB 등)은 읽지 않는다
            continue
        try:
            if s.loki_url:
                text = await _read_loki(svc, since)
            else:
                text = await asyncio.to_thread(_read, svc, since)
        except Exception as e:  # noqa: BLE001
            out.append(f"## {svc}: 로그를 읽지 못함 ({type(e).__name__})")
            continue
        errors = pick_errors(text, s.ai_log_lines)
        body = "\n".join(errors) if errors else "(최근 오류 줄 없음)"
        out.append(f"## {svc} (최근 {s.ai_log_window_min}분)\n{body}")
    return "\n\n".join(out)


def suspects(labels: dict[str, str], proposals: list[actions.Proposal]) -> list[str]:
    """로그를 볼 서비스: 경보 라벨이 가리키는 것 → 추천 조치 대상 순."""
    out = []
    for key in ("container_label_com_docker_swarm_service_name", "service", "name"):
        if labels.get(key):
            out.append(actions.normalize(labels[key]))
    out += [p.target for p in proposals if p.action in ("restart", "scale_up")]
    return out
