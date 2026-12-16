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
        "ai-monitor,kafka-exporter,connect-exporter,mysqld-exporter-pr,"
        "mysqld-exporter-re,mongodb-exporter,cadvisor"
    )
    # ── Slack 대화형 경보 (Socket Mode · 셋 다 있어야 켜짐, 없으면 웹훅만) ──
    slack_bot_token: str = ""  # xoxb-  (권한: chat:write)
    slack_app_token: str = ""  # xapp-  (권한: connections:write)
    slack_channel: str = ""  # 경보를 올릴 채널 ID (C0…)
    # [실행] 을 누를 수 있는 Slack 멤버 ID (U0…, 쉼표). 비면 아무도 못 누름
    slack_action_users: str = ""
    # [다시 점검] · /gamenuri-status · 질문(@멘션)을 쓸 수 있는 멤버 (쉼표).
    # 비면 SLACK_ACTION_USERS 만.
    # "*" 면 경보 채널의 누구나 (읽기 전용 기능이라도 AI 호출 · 조회 부하가 생겨 기본은 막음)
    slack_view_users: str = ""
    slack_view_cooldown_sec: int = 30  # 같은 사람이 [다시 점검] · 상태를 다시 부를 간격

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
    # 같은 컨테이너가 여러 서비스를 맡을 때 (dev: api 하나가 user-svc ~ event-svc)
    action_aliases: str = ""  # 예: "user-svc=api,game-svc=api"

    # ── Docker 이벤트로 컨테이너 멈춤 바로 감지 (ai_monitor/docker_events.py) ──
    # Single: DOCKER_HOST=tcp://socket-proxy:2375 (render.py). ACTION_MODE=compose 일 때만 켜진다
    docker_host: str = ""
    docker_events: bool = True
    # Swarm: manager 의 task 상태를 1초마다 물어 컨테이너 멈춤을 바로 안다 (swarm_events.py).
    # 읽기 전용 프록시(manager) DOCKER_HOST=tcp://socket-proxy:2375 + SWARM_EVENTS=true (render.py)
    swarm_events: bool = False
    # warning 경보는 이 시간(분) 넘게 계속될 때만 Slack 으로 (critical 은 바로, 0 이면 바로).
    # 관제 화면 · 장애 기록은 기다리지 않고 바로 반영한다
    slack_hold_warning_min: int = 10

    # ── 종합 점검 (ai_monitor/diagnose.py) ──
    path_front_url: str = ""  # 프론트 nginx 확인 주소 (예: http://gateway/nginx-health). 비면 생략
    # 각 백엔드의 /api/health 를 불러 DB · Valkey · ES 연결까지 본다
    path_backends: str = "user-svc,game-svc,price-svc,review-svc,event-svc"
    path_backend_port: int = 8000
    # 이 환경에 일부러 없는 의존 서비스 (db_read · valkey · es 중, 쉼표). 점검에서 '제외'로 표시
    path_skip: str = ""
    path_kafka_brokers: int = 3  # 정상 브로커 수
    # ── 자동 감시 (ai_monitor/watch.py): 이상이 생기면 바로, 복구되면 스레드에 ✅ ──
    # 경로 점검(헬스 체크) 한 번의 제한 시간 — 죽은 서비스에 오래 기다리면 감지가 그만큼 늦다
    check_timeout_sec: float = 2.0
    # 빠른 확인: 이 간격(초)마다 프론트 · 백엔드 응답만 본다. 바뀌면 점검을 바로 깨움 (0 끔)
    fast_probe_sec: float = 1.0
    # 관제상황판 '전체 컨테이너' 에 넣을 cAdvisor 라벨 조건 (dev: 같은 VM 의 시험 스택 빼기)
    noc_container_filter: str = ""
    # POST(/alerts · /ask · /deploys …)는 이 대역에서만 → 관제 화면을 열어도 바깥은 보기만
    internal_cidrs: str = "10.0.0.0/8,172.16.0.0/12,127.0.0.0/8,::1/128"
    noc_log_filter: str = (
        ""  # 관제 로그 탭: Loki 라벨 조건 (dev: project="gamenuri-dev" → 시험 스택 로그 제외)
    )
    watch_interval_sec: int = 15  # 점검 간격 (0 이면 끔). 🔴 는 바로, 🟡 는 2번 연속(30초)이면 알림
    watch_confirm: int = 2  # 같은 🟡 이상이 이 횟수 연속이어야 알림 (순간 튐 무시)
    watch_crit_immediate: bool = True  # 🔴 는 첫 감지에 바로 알림
    watch_remind_min: int = 30  # 이상이 계속되면 이 간격으로 다시 알림 (0 이면 안 함)
    # 이 간격(분)마다 '정상 작동 중' 상태 보고 (0 이면 끔)
    # 이상이 있으면 간격과 상관없이 Prometheus 경보로 온다
    status_report_min: int = 0

    # ── AI 추가 기능 공통 ──
    ai_daily_limit: int = 200  # 하루 AI 호출 상한 (넘으면 AI 없이 보냄)
    # 장애 보고서 · 배포 기록 저장 폴더 (이미지가 app 소유로 만들어 둔 /state)
    ai_monitor_data_dir: str = "/state"

    # ① 장애 보고서: 복구되면 AI 가 타임라인 · 원인 · 재발 방지책을 쓴다
    incident_report: bool = True

    # ② 로그 원인 분석: 문제 서비스의 최근 오류 로그를 가려서 AI 에 함께 보낸다
    ai_logs: bool = True
    ai_log_lines: int = 30  # 오류 줄 최대 개수
    ai_log_window_min: int = 15  # 이 시간 안의 로그만
    loki_url: str = ""  # 있으면 로그를 Loki 에서 읽는다 (예: http://loki:3100), 없으면 Docker 소켓
    # 현업 운영 장치 (ops_guard.py)
    runbook_base_url: str = ""  # 런북 문서 주소 (Gitea 의 docs/runbooks/alerts.md). 비면 링크 없음
    alertmanager_url: str = "http://alertmanager:9093"  # Slack [1시간 조용히] → silence 생성
    mute_minutes: int = 60
    # Watchdog 심장 박동(Alertmanager 가 1~2분마다)이 이만큼 없으면 Slack 직접 알림 (0 끔)
    watchdog_timeout_sec: int = 300

    # ③ 데이터 파이프라인 이상 탐지
    pipeline_check_min: int = 30  # 점검 간격 (0 이면 끔)
    pipeline_drop_ratio: float = 0.2  # 어제 같은 시간 대비 이 비율 아래면 '급감'
    pipeline_price_check: bool = True  # MariaDB 읽기 전용으로 가격 이상값 확인

    # ④ Slack 질문 응답 (@Gamenuri Alert 질문)
    qa_daily_limit: int = 50  # 하루 질문 수 상한 (전체)
    qa_user_daily_limit: int = 10  # 한 사람 하루 질문 수 (한 명이 전체 한도를 다 쓰지 않게)

    # ⑤ 배포 전후 비교: POST /deploys 후 이 시간 뒤 비교
    deploy_compare_min: int = 10

    # ⑥ 주간 용량 보고: 이 요일(0=월) · 시각(KST)에 보냄. 요일 -1 이면 끔
    capacity_report_weekday: int = 0
    capacity_report_hour_kst: int = 9

    # 같은 경보(fingerprint)는 이 시간 안에 AI 를 다시 부르지 않는다
    # (CLAUDE.md AI 원칙: 요청마다 부르지 않기)
    ai_cooldown_min: int = 30
    # 하루 1번 운영 리포트 (KST 시각, -1 이면 끔)
    daily_report_hour_kst: int = 9


@lru_cache
def get_settings() -> MonitorSettings:
    return MonitorSettings()
