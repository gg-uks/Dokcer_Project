"""ai-monitor 설정. shared Settings 를 상속한다 (gemini_api_key · ai_model 은 shared 에 있다)."""

from functools import lru_cache

from gamenuri_common.config import Settings


class MonitorSettings(Settings):
    prometheus_url: str = "http://prometheus:9090"
    slack_webhook_url: str = ""
    # 같은 경보(fingerprint)는 이 시간 안에 AI 를 다시 부르지 않는다
    # (CLAUDE.md AI 원칙: 요청마다 부르지 않기)
    ai_cooldown_min: int = 30
    # 하루 1번 운영 리포트 (KST 시각, -1 이면 끔)
    daily_report_hour_kst: int = 9


@lru_cache
def get_settings() -> MonitorSettings:
    return MonitorSettings()
