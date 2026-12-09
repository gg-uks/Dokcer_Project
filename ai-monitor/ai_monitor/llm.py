"""Gemini 호출. 응답은 JSON 으로만 받고, 실패하면 None (부르는 쪽이 AI 없이 보낸다)."""

import asyncio
import json

import httpx

from ai_monitor import actions
from ai_monitor.config import get_settings

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

PROMPT = """너는 겜누리(게임 가격 비교 서비스)의 운영 도우미다.
[실행 환경] {environment}
[서비스 이름] {services}

규칙:
- 아래 경보와 지표만 보고 판단한다. 근거가 없으면 원인에 "확인 필요"라고 쓴다.
- checks 에는 위 [실행 환경]의 명령 형식과 [서비스 이름]에 있는 이름만 쓴다.
  목록에 없는 이름을 만들지 않는다.
- 확실한 확인 방법·조치가 없으면 checks · actions 를 빈 배열로 둔다 ("확인 필요"를 넣지 않는다).
- "값 없음"은 그 지표를 내는 구성요소가 없거나 해당 사건이 0건이라는 뜻이다. 장애로 단정하지 않는다.
- 지표의 '규칙 판단' · 리소스(CPU·메모리·디스크·네트워크) · 요청 경로 · 데이터 경로 상태를 근거로
  어느 자원 또는 어느 구간이 문제인지 cause 에 분명히 쓴다 (예: "data2 메모리 93% — elasticsearch").
  "측정 안 함"은 판단 근거로 쓰지 않는다.
반드시 다음 JSON 하나만 출력한다:
{{"severity_ko": "심각|주의|정보", "cause": "가장 가능성 높은 원인 한두 문장",
  "impact": "사용자·데이터에 미치는 영향 한 문장",
  "checks": ["먼저 확인할 명령 또는 화면 (최대 3개)"],
  "actions": ["조치 (최대 3개)"],
  "remediations": [{{"action": "아래 [실행 가능한 조치] 이름", "target": "대상"}}]}}

[실행 가능한 조치] (사람이 Slack 에서 체크하고 실행한다.
꼭 필요할 때만 최대 2개, 목록 밖은 쓰지 않는다. 없으면 빈 배열)
{catalog}

[경보]
{alert}

[지표 스냅샷]
{metrics}
"""


_usage = {"day": "", "count": 0}  # 하루 AI 호출 수 (KST 날짜 기준, AI_DAILY_LIMIT)


def _within_limit() -> bool:
    from datetime import datetime, timedelta, timezone

    today = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")
    if _usage["day"] != today:
        _usage.update(day=today, count=0)
    if _usage["count"] >= get_settings().ai_daily_limit:
        print(f"[llm] 하루 상한 {get_settings().ai_daily_limit}회 도달 → AI 없이 보냄")
        return False
    _usage["count"] += 1
    return True


async def ask(prompt: str, required: str) -> dict | None:
    """Gemini 에 JSON 으로 묻는다. required 키가 없거나 실패하면 None (부르는 쪽이 AI 없이 처리)."""
    s = get_settings()
    if not (s.gemini_api_key and s.ai_model) or not _within_limit():
        return None
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }
    try:
        async with httpx.AsyncClient() as client:
            # 503(모델 과부하) · 429(한도)는 잠깐 뒤 풀리는 경우가 많아 2번까지 다시 시도
            for wait in (2, 5, 0):
                r = await client.post(
                    API.format(model=s.ai_model),
                    params={"key": s.gemini_api_key},
                    json=body,
                    timeout=40,
                )
                if r.status_code not in (429, 503) or not wait:
                    break
                print(f"[llm] {r.status_code} → {wait}초 뒤 다시 시도")
                await asyncio.sleep(wait)
            r.raise_for_status()
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        data = json.loads(text)
        if isinstance(data, dict) and required in data:
            return data
        print(f"[llm] 응답 형식이 다름: {text[:200]}")
        return None
    except httpx.HTTPStatusError as e:  # 429(한도) · 400(모델 이름) 등 — 키 값은 찍지 않는다
        print(f"[llm] 호출 실패 {e.response.status_code}: {e.response.text[:200]}")
        return None
    except Exception as e:  # noqa: BLE001 — AI 실패는 경보 전달을 막지 않는다
        print(f"[llm] 호출 실패 {type(e).__name__}: {str(e)[:200]}")
        return None


def header() -> str:
    """모든 프롬프트 앞에 붙는 공통 설명 (환경 · 서비스 이름)."""
    s = get_settings()
    return (
        "너는 겜누리(게임 가격 비교 서비스)의 운영 도우미다. 한국어로 답한다.\n"
        f"[실행 환경] {s.ai_environment}\n[서비스 이름] {s.ai_services}\n"
        "주어진 자료만 근거로 판단하고, 모르면 추측하지 말고 '확인 필요'라고 쓴다.\n"
    )


async def analyze(alert_text: str, metrics: dict[str, str], logs: str = "") -> dict | None:
    s = get_settings()
    prompt = PROMPT.format(
        environment=s.ai_environment,
        services=s.ai_services,
        catalog=actions.catalog_text(),
        alert=alert_text,
        metrics="\n".join(f"- {k}: {v}" for k, v in metrics.items()),
    )
    if logs:
        prompt += (
            "\n[문제 서비스의 최근 오류 로그 (민감정보는 가림)]\n"
            "지표로 알 수 없는 원인이 로그에 보이면 cause 에 반영한다.\n" + logs[:6000]
        )
    return await ask(prompt, "cause")
