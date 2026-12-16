"""Slack 웹훅 전송."""

import httpx

from ai_monitor.config import get_settings


async def post(text: str) -> bool:
    url = get_settings().slack_webhook_url
    if not url:
        print(text)  # 웹훅이 없으면 로그로만 (개발용)
        return False
    try:
        async with httpx.AsyncClient() as client:
            r = await client.post(url, json={"text": text}, timeout=10)
        if not r.is_success:  # 주소 오류(404 no_service 등)를 조용히 넘기지 않는다
            print(f"[slack] 전송 실패 {r.status_code} {r.text[:100]}\n{text}")
        return r.is_success
    except httpx.HTTPError as e:  # Slack 장애가 ai-monitor 를 멈추지 않게
        print(f"[slack] 연결 실패 {type(e).__name__}\n{text}")
        return False
