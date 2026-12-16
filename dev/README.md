# 로컬 개발 환경 (dev/)

각자 PC 에서 **덤프 데이터가 들어간 겜누리를 바로 띄우고**, 코드를 고치면 **바로 반영**되는 개발용 구성.
운영과 같은 이름(`mariadb-pr` · `kafka1` · `elk` · `*-svc`)을 써서 앱 코드 · 커넥터 설정을 고치지 않는다.

| 방법 | 언제 | 파일 |
|---|---|---|
| **Compose** (기본) | 매일 개발 | `dev/docker-compose.yml` |
| **Stack** (단일 노드 Swarm) | 운영 방식(service · overlay · 자동 재시작) 연습 | `dev/docker-stack.yml` |
| 운영과 똑같이 45개 | 배포 전 최종 점검 | `deploy/local/` (기존) |

## 준비
- Docker Desktop (Windows 는 **WSL2 Ubuntu 터미널**에서 실행 · 레포도 WSL 안에 clone) · 메모리 4GB(기본) ~ 8GB(전부)
- 처음 1번:
```bash
git clone https://git.gamenuri.internal:3000/gamenuri/docker-project.git && cd docker-project   # 내부 CA 신뢰 등록 먼저
cp dev/.env.example dev/.env          # 키는 비워 둬도 뜬다
# 덤프 압축을 dev/dump/ 에 풀기 (예: unzip ~/gamenuri-migration.zip -d dev/dump/)
```

## 1. Compose 로 실행
```bash
docker compose -f dev/docker-compose.yml --env-file dev/.env up -d --build      # 기본 5개
docker compose -f dev/docker-compose.yml --env-file dev/.env logs -f mariadb    # 처음엔 덤프 넣는 로그 확인
```
| 주소 | 내용 |
|---|---|
| http://localhost:8080 | 화면 + `/api` (nginx 게이트웨이 · 운영과 같은 도메인 라우팅) |
| http://localhost:8000/docs | 백엔드 API 문서 (Swagger) |
| http://localhost:5173 | Vite 개발 서버 직접 |
| localhost:3306 | MariaDB (`gamenuri_app` / `gamenuri_dev`, root / `root_dev`) — DBeaver 등 |

필요할 때만 더 켠다 (`--profile` 을 붙여 up):

| profile | 켜지는 것 | 메모 |
|---|---|---|
| `search` | Elasticsearch(nori) · Kibana(:5601) · 인덱스 초기화 | `.env` 에서 `SEARCH_BACKEND=es` 로 바꾸면 검색이 ES 로 |
| `pipeline` | MongoDB(rs0) · Kafka(1대) · refiner · Kafka Connect · 커넥터 등록 | 수집 → 정제 → DB 흐름 개발 |
| `msa` | 백엔드 도메인 서비스 5개를 따로 (`--scale api=0` 과 같이) | 운영과 같은 MSA 확인 |
| `monitoring` | Prometheus(:9090) · Alertmanager(:9093) · **ai-monitor**(:8001) · Grafana(:3001) | 아래 "AI 모니터링 개발" |
| `tools` | collector (1회 실행용) | 아래 "수집" |

```bash
docker compose -f dev/docker-compose.yml --env-file dev/.env --profile search --profile pipeline up -d --build
docker compose -f dev/docker-compose.yml --env-file dev/.env --profile msa up -d --scale api=0
```

## 2. Stack 으로 실행 (단일 노드 Swarm)
```bash
./dev/scripts/stack-up.sh            # 이미지 빌드 → swarm init(없으면) → stack deploy gamenuri-dev-stack
LITE=1 ./dev/scripts/stack-up.sh     # 검색 · 파이프라인 빼고
docker stack services gamenuri-dev-stack
./dev/scripts/stack-down.sh          # 내리기 (PURGE=1 이면 DB 볼륨까지 삭제)
```
stack 도 소스를 bind mount 하므로 코드 수정이 바로 반영된다.
**compose 와 stack 을 동시에 띄워도 된다** — 주소가 하나도 겹치지 않는다:

| | Compose (Single) | Stack (Swarm) |
|---|---|---|
| 화면 + /api | http://localhost:8080 | http://localhost:8090 |
| API 문서 | :8000/docs | :8010/docs |
| Vite | :5173 | :5174 |
| MariaDB | :3306 | :3307 |
| ES · Kibana · Mongo | :9200 · :5601 · :27017 | :9201 · :5602 · :27018 |
| 컨테이너 망 | bridge `gamenuri-dev` 172.30.10.0/24 | overlay `gamenuri-dev-stack_dev` 10.21.10.0/24 |
| 이름 / 볼륨 | project `gamenuri-dev` | stack `gamenuri-dev-stack` (볼륨 `gamenuri-dev-stack_*`) |

포트는 `dev/.env` 의 `WEB_PORT` … (compose) · `STACK_WEB_PORT` … (stack) 로 바꾼다.
같은 소스를 둘이 같이 쓰므로, 저장하면 양쪽 모두 다시 읽는다.

## 덤프
- 처음 뜰 때 `dev/dump/` 의 덤프가 자동으로 들어간다 → 형식은 `dev/dump/README.md`
- 다시 넣기 (기존 데이터 지움): `./dev/scripts/restore-dump.sh` · stack 이면 `MODE=stack ./dev/scripts/restore-dump.sh`
- 처음부터 깨끗이: `docker compose -f dev/docker-compose.yml down -v` 후 다시 up (덤프부터 다시)

## 개발하면서
| 바꾼 것 | 반영 |
|---|---|
| `backend/` · `shared/` 파이썬 | 저장하면 uvicorn 이 자동 재시작 (`docker compose ... logs -f api`) |
| `frontend/src` | 저장하면 화면 자동 갱신 (Vite HMR) |
| `pipeline/refiner` | `docker compose ... restart refiner` |
| `requirements.txt` · Dockerfile | `docker compose ... up -d --build` |
| `frontend/package.json` | `docker compose ... restart frontend` (npm ci 다시) |
| API 경로 추가 | `backend/app/main.py ROUTERS_BY_DOMAIN` + `deploy/config/nginx/default.conf` **와 `dev/nginx.conf`** 같이 수정 |

테스트 · 린트 (컨테이너 밖, 레포 루트):
```bash
python -m venv .venv && . .venv/bin/activate
pip install -e shared -r backend/requirements.txt pytest ruff
ruff check . && ruff format --check . && pytest -q
```

수집 (키 필요 · `--profile pipeline` 이 떠 있어야 Kafka 로 들어감):
```bash
docker compose -f dev/docker-compose.yml --env-file dev/.env --profile tools run --rm collector \
  python -m collector.main --source igdb --limit 30
```

## AI 모니터링 개발 (`ai-monitor/`)
```bash
# dev/.env 에 GEMINI_API_KEY · AI_MODEL (없으면 AI 없이 지표만) · SLACK_WEBHOOK_URL (없으면 로그로만)
docker compose -f dev/docker-compose.yml --env-file dev/.env --profile monitoring up -d --build
./dev/scripts/fire-alert.sh                 # 가짜 경보 → Alertmanager → ai-monitor (운영과 같은 길)
DIRECT=1 ./dev/scripts/fire-alert.sh        # ai-monitor /alerts 에 바로 (tests/sample-alert.json)
# 관제상황판: http://<VM>:8001/noc  (아키텍처: /noc#arch, 평면도: /noc#arch-flat, 인프라: /noc#infra, 컨테이너: /noc#containers, 로그: /noc#logs, 번갈아 보기: /noc?rotate)
./dev/scripts/demo.sh api-down            # 장애 시연 (api-down · errors · crash · cpu · status · stop) — 실제 장애처럼 감지 → 조치 → 복구
docker compose -f dev/docker-compose.yml --env-file dev/.env --profile monitoring logs -f ai-monitor
```
| 확인 | 주소 |
|---|---|
| 경보 규칙 · 상태 | http://localhost:9090/alerts (규칙 = `deploy/config/prometheus/rules/` 운영 그대로) |
| 받은 경보 | http://localhost:9093 |
| ai-monitor 상태 · 문서 | http://localhost:8001/health · /docs |
| 대시보드 | http://localhost:3001 (admin / `admin_dev`) |

- `ai-monitor/ai_monitor/*.py` 를 저장하면 자동 재시작 → `fire-alert.sh` 로 바로 확인
- 진짜 경보 만들기: `docker compose ... stop api` → 1분 뒤 `BackendServiceDown` → AI 해석 → 다시 `start api` 하면 resolved
- 개발에서는 백엔드가 1개라 `BackendDegraded`(2개 미만)가 늘 울린다 (정상 · 시험용으로 써도 됨)
- 같은 경보는 30분(`AI_COOLDOWN_MIN`) 안에 AI 를 다시 부르지 않는다 → 반복 시험은 `NAME=다른이름` 으로

## 운영과 다른 점 (개발 편의)
| 항목 | 운영 | 개발 |
|---|---|---|
| 망 | 6개 (front · back · kafka · db · mon · egress) | 1개 (`gamenuri-dev`) |
| DB | Primary + Replica · Mongo 3대 | 1대씩 (`mariadb-re` 는 같은 DB 의 별칭) |
| Kafka | 브로커 3 + 투표자 5 · 복제 3 | 1대 · 복제 1 |
| ES | 로그인 · TLS | 로그인 없음 |
| 백엔드 | 도메인 서비스 5개 × 2 | 1개가 5개 이름을 다 받음 (`msa` profile 로 운영처럼) |
| 비밀번호 | Docker secret | `dev/.env` (개발 전용 값) |
| 모니터링 · AI 모니터 | node-exporter · cAdvisor · exporter 포함 | `--profile monitoring` (백엔드 · ai-monitor 만 수집) |
| 백업 | 매일 03:00 | 없음 (덤프 복원만) |

## 문제 해결
| 증상 | 조치 |
|---|---|
| `elasticsearch` 재시작 반복 (`max virtual memory areas`) | `wsl -d docker-desktop sysctl -w vm.max_map_count=262144` |
| 포트 사용 중 | `dev/.env` 의 `WEB_PORT` · `DB_PORT` 등 변경 |
| 덤프가 안 들어감 | DB 볼륨이 이미 있으면 초기화가 안 돈다 → `restore-dump.sh` 또는 `down -v` |
| 화면이 안 바뀜 (Windows) | 레포를 WSL 안(`~/…`)에 두기 · Ctrl+F5 |
| `api` 가 DB 접속 실패 | `logs mariadb` 로 덤프 넣는 중인지 확인 (끝나면 자동 연결) |

## 모니터링 화면 (`--profile monitoring`)

| 화면 | 주소 | 로그인 | 용도 |
|---|---|---|---|
| **Grafana** | http://<VM>:3001 | `admin` / `admin_dev` | 대시보드 7개 (아래) · Explore 에서 로그 검색 |
| **Portainer** | https://<VM>:9444 (운영 stack 은 9443) | 처음 접속 때 관리자 만들기 (**5분 안에**) | 컨테이너 상태 · 로그 · 재시작 · 콘솔 · 이미지/볼륨 |
| **cAdvisor** | http://<VM>:8085 | 없음 | 컨테이너별 실시간 CPU · 메모리 · 네트워크 그래프 |
| Prometheus | http://<VM>:9090 | 없음 | Status → Targets (수집 대상 UP?) · Alerts (경보 규칙) |
| Alertmanager | http://<VM>:9093 | 없음 | 지금 울리는 경보 · 무음 처리 |
| Alloy | http://<VM>:12345 | 없음 | 로그 수집 파이프라인 상태 (어떤 컨테이너를 읽는지) |

Portainer 는 5분 안에 관리자를 안 만들면 잠긴다 → `docker compose … restart portainer` 후 다시.
Portainer 는 Docker 를 직접 조작할 수 있으니 VM 내부망(192.168.56.x)에서만 쓴다.

### 로그 흐름 (Loki + Alloy)

```
모든 컨테이너 stdout/stderr ─▶ Alloy (Docker 소켓) ─▶ 다듬기 ─▶ Loki (7일 보관) ─▶ Grafana 05 · 06 · Explore
                                                      │                └▶ 로그 경보 ─▶ Alertmanager ─▶ ai-monitor ─▶ Slack
                         ① 상태 확인 · 수집 요청 줄 버림
                         ② nginx 접속 로그(JSON) 파싱 → 상태 코드 · 경로 · 응답 시간
                         ③ 레벨 분류 (error · warn · info)
                         ④ 비밀번호 · 토큰 · JWT · Slack 토큰 [가림]
```
- 라벨: `service`(compose/swarm 서비스 이름) · `level` · `log_type="access"` · `status_class` · `method` · `project` · `stack` · `container`
- 로그 경보 (`deploy/config/loki/logs.rules.yml` — 운영과 같은 파일): **ErrorLogSpike**(5분 에러 20줄↑) · **WebHigh5xx**(5분 5xx 10건↑) · **ContainerCrashLog**(Traceback · panic · OOM)
- ai-monitor 는 `LOKI_URL` 이 있으면 장애 분석용 오류 로그를 Loki 에서 읽는다 (이미 가림 처리된 로그)
- Grafana **Explore** → 데이터 출처 Loki → `{service="api", level="error"}` 처럼 검색

### Grafana 대시보드 (폴더: 겜누리)

| 대시보드 | 보는 것 |
|---|---|
| **00 관제 현황판** (첫 화면) | 정상/장애 안내 띠 · 그룹별 컨테이너 · 전일 대비 리소스 · 대상 상태 · 10일 장애 추이 · 그룹 현황 · 시계 · 장애 현황(처리 중/완료) |
| 01 전체 현황 | 살아 있는 백엔드 · 초당 요청 · p95 · 5xx · 울리는 경보 · 4대 리소스 · API 순위 · 수집 대상 상태 |
| 02 데이터 파이프라인 | 수집(raw.*) → 정제(refined.*) → 저장(Connect · DB) 흐름 · 어제 대비 · 밀린 메시지 |
| 03 노드 · 컨테이너 | 노드별 CPU/메모리/디스크/네트워크 · 디스크 가득 찰 날 · 컨테이너 메모리/CPU 순위 · 한도 대비 · OOM |
| 04 AI 모니터링 | 받은 경보 · 자동 감시 알림/복구 · AI 호출/실패 · Slack 조치 실행/실패/거부 |
| **05 로그 · 에러** | 서비스별 에러 추이 · 에러 많은 서비스 · 비정상 종료 로그 · 최근 에러 로그 · 전체 로그 검색 (서비스 · 레벨 · 검색어) |
| **06 웹 접속 로그** | 분당 요청 · 4xx/5xx 비율 · p50/p95/p99 응답 시간 · 많이/느리게/오류 난 경로 · 백엔드별 · 접속 로그 |

그룹(00): 웹(frontend · gateway) · API(*-svc · api) · 데이터(mariadb · mongo · valkey · ES …) · 파이프라인(kafka · refiner · collector) · 모니터링(prometheus · grafana · loki …)

대시보드는 **코드로 관리**한다 (`deploy/config/grafana/build_dashboards.py` → `deploy/config/grafana/dashboards/*.json`, 운영과 같은 파일).
화면에서 고친 건 Grafana 재시작 때 되돌아가니, 파이썬 파일을 고치고 `python deploy/config/grafana/build_dashboards.py` 로
JSON 을 다시 만든 뒤 커밋한다 (30초 안에 Grafana 가 다시 읽음).
개발 환경에 없는 exporter(kafka · connect · mysqld · mongodb) 패널은 '측정 안 함'으로 보인다.
Grafana 플러그인(시계 · Infinity)은 처음 시작할 때 인터넷에서 받는다.
