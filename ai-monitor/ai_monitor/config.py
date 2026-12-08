"""ai-monitor 설정. shared Settings 를 상속한다 (gemini_api_key · ai_model 은 shared 에 있다)."""

from functools import lru_cache

from gamenuri_common.config import Settings


class MonitorSettings(Settings):
    prometheus_url: str = "http://prometheus:9090"
    slack_webhook_url: str = ""
    # AI 가 '확인할 명령'을 지어내지 않도록 실제 실행 환경과 서비스 이름을 알려 준다
    ai_environment: str = (
        "운영 Docker Swarm 스택 gamenuri (서비스 이름 = gamenuri_<서비스>, "
        "확인 명령 예: docker service ps gamenuri_price-svc, "
        "docker service logs gamenuri_price-svc)"
    )
    ai_services: str = (
        "frontend,user-svc,game-svc,price-svc,review-svc,event-svc,"
        "kafka1,kafka2,kafka3,kafka4,kafka5,refiner,kafka-connect,connect-apply,"
        "collector-itad-price,collector-itad-history,collector-igdb,collector-steam-details,"
        "collector-steam-players,collector-steam-review-summary,collector-steam-reviews,"
        "collector-danawa,mariadb-pr,mariadb-re,mongodb-pr,mongo-se1,mongo-se2,valkey,"
        "elasticsearch,kibana,monstache,es-users-sync,backup,prometheus,alertmanager,"
        "ai-monitor,grafana,kafka-exporter,connect-exporter,mysqld-exporter-pr,"
        "mysqld-exporter-re,mongodb-exporter,cadvisor"
    )
    # 같은 경보(fingerprint)는 이 시간 안에 AI 를 다시 부르지 않는다
    # (CLAUDE.md AI 원칙: 요청마다 부르지 않기)
    ai_cooldown_min: int = 30
    # 하루 1번 운영 리포트 (KST 시각, -1 이면 끔)
    daily_report_hour_kst: int = 9


@lru_cache
def get_settings() -> MonitorSettings:
    return MonitorSettings()
