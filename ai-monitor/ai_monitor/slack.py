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
        return r.is_success
    except httpx.HTTPError:  # Slack 장애가 ai-monitor 를 멈추지 않게
        print(text)
        return False
