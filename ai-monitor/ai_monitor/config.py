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
    # ── Slack 대화형 경보 (Socket Mode · 셋 다 있어야 켜짐, 없으면 웹훅만) ──
    slack_bot_token: str = ""  # xoxb-  (권한: chat:write)
    slack_app_token: str = ""  # xapp-  (권한: connections:write)
    slack_channel: str = ""  # 경보를 올릴 채널 ID (C0…)
    # [실행] 을 누를 수 있는 Slack 멤버 ID (U0…, 쉼표). 비면 아무도 못 누름
    slack_action_users: str = ""

    # ── Slack 버튼으로 실행할 조치 (ai_monitor/actions.py) ──
    action_mode: str = "off"  # off | compose | swarm
    action_stack: str = "gamenuri"  # swarm: 서비스 이름 = <stack>_<서비스>
    action_compose_project: str = "gamenuri-dev"  # compose: 이 프로젝트 컨테이너만
    action_scale_max: int = 4  # scale_up 상한
    # ai-monitor 가 도는 노드 이름 (node_exporter instance 라벨). 디스크 정리는 이 노드만 가능
    action_local_node: str = "ops"

    # 재시작 · 개수 조절을 허용할 서비스 (DB · Kafka 브로커는 넣지 않는다)
    action_services: str = (
        "frontend,user-svc,game-svc,price-svc,review-svc,event-svc,refiner,kafka-connect,"
        "monstache,es-users-sync,collector-itad-price,collector-itad-history,collector-igdb,"
        "collector-steam-details,collector-steam-players,collector-steam-review-summary,"
        "collector-steam-reviews,collector-danawa"
    )

    # ── 종합 점검 (ai_monitor/diagnose.py) ──
    path_front_url: str = ""  # 프론트 nginx 확인 주소 (예: http://gateway/nginx-health). 비면 생략
    # 각 백엔드의 /api/health 를 불러 DB · Valkey · ES 연결까지 본다
    path_backends: str = "user-svc,game-svc,price-svc,review-svc,event-svc"
    path_backend_port: int = 8000
    # 이 환경에 일부러 없는 의존 서비스 (db_read · valkey · es 중, 쉼표). 점검에서 '제외'로 표시
    path_skip: str = ""
    path_kafka_brokers: int = 3  # 정상 브로커 수
    # ── 자동 감시 (ai_monitor/watch.py): 이상이 생기면 바로, 복구되면 스레드에 ✅ ──
    watch_interval_sec: int = 60  # 점검 간격 (0 이면 끔)
    watch_confirm: int = 2  # 같은 이상이 이 횟수 연속이어야 알림 (순간 튐 무시)
    watch_remind_min: int = 30  # 이상이 계속되면 이 간격으로 다시 알림 (0 이면 안 함)
    # 이 간격(분)마다 '정상 작동 중' 상태 보고 (0 이면 끔)
    # 이상이 있으면 간격과 상관없이 Prometheus 경보로 온다
    status_report_min: int = 0

    # 같은 경보(fingerprint)는 이 시간 안에 AI 를 다시 부르지 않는다
    # (CLAUDE.md AI 원칙: 요청마다 부르지 않기)
    ai_cooldown_min: int = 30
    # 하루 1번 운영 리포트 (KST 시각, -1 이면 끔)
    daily_report_hour_kst: int = 9


@lru_cache
def get_settings() -> MonitorSettings:
    return MonitorSettings()
