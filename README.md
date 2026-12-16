# 겜누리 Docker 프로젝트 — Swarm 컨테이너화 · 백엔드 MSA · 사내 관리 · AI 모니터링

게임 가격 비교 서비스 **겜누리**(원래는 VM 17대 · systemd로 운영)를 **Docker Swarm** 으로 옮긴 프로젝트입니다.
서비스 자체 설명은 [`README.game-nuri.md`](README.game-nuri.md) 에 있고, 이 문서는 **컨테이너화에서 바꾼 것**만 다룹니다.

| 항목 | 내용 |
|---|---|
| 오케스트레이션 | Docker Swarm · 매니저 3 · 워커 2 (물리 PC 2대) |
| 스택 | 서비스 45개 · overlay 네트워크 5개 · secret 26개 · config 7개 (`deploy/docker-stack.yml`) |
| 백엔드 | 모놀리스 FastAPI → **도메인별 마이크로서비스 5개** + nginx API 게이트웨이 |
| 사내 관리 | Gitea(형상 관리) · Gitea Actions(CI/CD) · Harbor(이미지 저장소 · Trivy 취약점 검사) |
| 모니터링 | Prometheus · Alertmanager · Grafana · **AI 모니터(ai-monitor)**: 경보를 Gemini로 해석해 Slack 전송 |
| 검증 | 단일 노드 Swarm(VM)에 전체 스택 배포 · 자동 점검 `smoke-test.sh` |


> **신규 네트워크/DevSecOps 운영 후보:** [Compose·Swarm 배포 분리](deploy/targets/README.md) · [IPAM/포트/보안 명세](docs/container-network-security.md). 기존 아래 배포 절차는 기존 토폴로지 기준이며, 신규 후보는 VM 검증 후 전환한다.

---

## 1. 전체 구성

두 가지로 띄운다 — **Swarm**(VM 9대) 과 **Single**(node0 한 대, Compose). 같은 이미지 · 같은 스택 파일(`deploy/targets/render.py` 가 둘로 렌더)이고,
node0 와 app1 이 같은 IP 라 **동시에 켜지 않는다.** 배치 기준은 `render.py` 의 `PIN` (자세히: [`deploy/README.md`](deploy/README.md) 2~5장).

```
                              사용자
                                │   입구 주소 · HTTPS(HAProxy): deploy/targets/README.md
 ┌──────────────── PC-A ───────────────────────────────┐  ┌──────────────── PC-B ───────────────────────────────────┐
 │ mgr3  .243  MANAGER (drain)                         │  │ mgr1  .241  MANAGER         · 수집·백업 일정 cron          │
 │ app2  .245  frontend · *-svc · connect (무상태)       │  │ mgr2  .242  MANAGER (drain)                              │
 │             수집 job · kafka5(투표)                   │  │ app1  .244  frontend · *-svc · connect (무상태)            │
 │ data3 .248  mariadb-re · mongo-se2 · kafka3          │  │             수집 job · kafka4(투표)                        │
 │             refiner · backup                        │  │ data1 .246  mariadb-pr · mongodb-pr · valkey · kafka1     │
 │ mon1  .249  prometheus · grafana · loki · kibana ·   │  │ data2 .247  elasticsearch · monstache · mongo-se1 · kafka2 │
 │             alertmanager · ai-monitor · portainer   │  │                                                          │
 │ devops .240 (swarm 밖) Gitea · Harbor · CI runner    │  │ node0 .244  Single — 전부 한 대 (app1 과 같은 IP, 둘 중 하나만) │
 └─────────────────────────────────────────────────────┘  └──────────────────────────────────────────────────────────┘
```

**배치 원칙** (자세히: [`deploy/README.md`](deploy/README.md) 3장)
- 매니저 3대 = 1대 장애까지 견딤. 매니저는 일을 시키지 않는다(mgr2·3 drain, mgr1 은 감지용 프록시만) — DB 부하가 Raft 하트비트를 늦추지 않게.
- **과반은 PC-B** (매니저 2:1 · Kafka 투표자 3:2 · MongoDB 2:1). PC-B 가 꺼지면 원본 DB(data1)가 없어 어차피 멈추므로, PC-A 가 꺼졌을 때 살아남는 쪽을 택함.
- 무상태는 app1 · app2 에 퍼지고(`role=app`), 상태(DB · Kafka · ES · 모니터링 · 정제기)는 노드에 고정.

## 2. 백엔드 MSA (도메인별 서비스 5개)

한 코드베이스 · 한 이미지(`gamenuri/backend`)를 서비스마다 `SERVICE_DOMAINS` 값만 달리해서 띄웁니다 (`backend/app/main.py` 의 `ROUTERS_BY_DOMAIN`). 값이 없으면 예전처럼 모놀리스로 동작합니다.

| 서비스 | 맡는 API | 네트워크 |
|---|---|---|
| `user-svc` | `/api/auth/*` · `/api/me*` — 로그인 · 찜 · 목표가 알림 · 추천 | back · db · mon |
| `game-svc` | `/api/games` · 상세 · 장르/태그 · 동접 · 사양 판정(AI) · `/api/health` | back · db · mon |
| `price-svc` | `/api/games/{id}/(prices·history·lowest·timing·prediction)` · `/api/games/deals` · `/api/exchange-rates` | back · db · mon |
| `review-svc` | `/api/games/{id}/reviews(/summary)` | back · db · mon |
| `event-svc` | `/api/events`(→Kafka) · `/api/search/*` · `/api/stats/*` | back · db · **kafka** · mon |

- **API 게이트웨이**: frontend nginx 의 `map $uri $api_svc` 가 경로로 서비스를 고릅니다 (`deploy/config/nginx/default.conf`). 응답 헤더 `X-Api-Service` 로 확인할 수 있습니다.
- **일치 보장**: `backend/tests/test_service_domains.py` 가 ① 모든 API 가 정확히 한 도메인에 속하는지 ② nginx 규칙이 그 도메인으로 보내는지 검사합니다.
- **장애 격리**: `price-svc` 를 죽여도 목록 · 상세 · 로그인은 계속되고, Swarm 이 수 초 안에 다시 띄웁니다.
- **모니터링**: Prometheus `job="backend"` 에 `service` 라벨 → 서비스별 다운 · 5xx · p95 경보.

## 3. 네트워크 (overlay 5개 · 대역 `10.20.0.0/16`)

| 네트워크 | 대역 | 옵션 | 누가 붙나 |
|---|---|---|---|
| `front-net` | 10.20.10.0/24 | | ingress(HAProxy 가 들어오는 :80) ↔ frontend |
| `back-net` | 10.20.20.0/24 | **암호화** | frontend ↔ `*-svc` (쿠키 · JWT 가 지나감) |
| `kafka-net` | 10.20.30.0/24 | | Kafka · Connect · refiner · collector · `event-svc` |
| `db-net` | 10.20.40.0/24 | **암호화 · internal** | MariaDB · MongoDB · Valkey · ES ↔ 사용하는 서비스 |
| `mon-net` | 10.20.50.0/24 | | Prometheus · exporter · cAdvisor · ai-monitor |

VM 망(10.0.1/24 · 10.0.2/24)과 겹치지 않게 `--default-addr-pool 10.20.0.0/16`, VXLAN 오버헤드를 고려해 MTU 1450(암호화망 1400). 포트 매트릭스 · 방화벽은 [`deploy/network/README.md`](deploy/network/README.md).

## 4. 사내 관리 · CI/CD

```
개발자 push → Gitea ─(Actions)→ 테스트(ruff·pytest) → 이미지 빌드 → Trivy 검사 → Harbor push (태그 `sha-<7자>`). 배포(`deploy.sh`)는 지금 사람이 한다 — CI 배포 단계는 수동 배포 검증 뒤 켠다
```
- `devops/docker-compose.yml`: Gitea + PostgreSQL + act_runner
- `devops/harbor/`: Harbor 설정 · 프로젝트/robot 계정 스크립트 (Docker Hub · gcr 프록시 캐시 포함)
- `.gitea/workflows/ci.yml`: 검사 · 빌드 · Trivy · Harbor push. 서버 배포는 릴리스 태그 → `release.yml` (실패한 서비스는 `failure_action: rollback`)

## 5. AI 모니터링

```
Prometheus 경보 → Alertmanager → ai-monitor /alerts → Prometheus 에서 관련 지표 조회 → Gemini 가 원인·조치 요약 → Slack
```
- 같은 경보는 쿨다운으로 묶고, 매일 상태 리포트를 보냄. Slack 이 없으면 로그로 출력.
- 코드: [`ai-monitor/`](ai-monitor/) · 경보 규칙: `deploy/config/prometheus/rules/`

## 6. 실행 방법

### 6-1. 처음 받은 사람용 — VM 한 대에 전체 띄우기 (따라 하기)

운영과 같은 스택 · 이미지 · 초기화 스크립트를 **단일 노드 Swarm** 에 올립니다. 아래 순서 그대로 하면 됩니다.

#### ① 준비물
| 항목 | 값 |
|---|---|
| OS | Ubuntu 22.04 이상 VM (VirtualBox 등). Windows 는 WSL2 Ubuntu 도 가능 |
| 메모리 | **10GB 이상** (8GB 면 `LITE=1`) · 디스크 여유 30GB · vCPU 4 권장 |
| 네트워크 | 인터넷 (이미지 · 패키지 받기) + 내 PC 에서 VM 으로 접속되는 IP (예: Host-only `192.168.56.x`) |
| 시간 | 처음 10~20분 (이미지 빌드), 이후 2~3분 |

#### ② Docker 설치 (VM 에서 한 번만)
```bash
sudo apt-get update && sudo apt-get install -y git curl unzip openssl python3
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER && newgrp docker          # sudo 없이 docker 쓰기
echo 'vm.max_map_count=262144' | sudo tee /etc/sysctl.d/99-elasticsearch.conf && sudo sysctl --system   # Elasticsearch 필수
docker version && free -h                                 # 확인
```

#### ③ 코드 받기
```bash
git clone https://git.gamenuri.internal:3000/gamenuri/docker-project.git   # 내부 CA 신뢰 등록 먼저
cd docker-project
```

#### ④ API 키 준비 (선택 — 없어도 스택은 다 뜸)
레포에는 키가 없습니다. 각자 발급해서 템플릿에 채웁니다. 비워 둔 키는 그 기능만 꺼집니다.
```bash
cp deploy/local/keys.env.example deploy/local/keys.env    # keys.env 는 .gitignore 대상 → 커밋 안 됨
nano deploy/local/keys.env                                # 값 채우기 (따옴표 없이 KEY=값)
```
| 키 | 쓰는 곳 | 발급처 |
|---|---|---|
| `ITAD_KEY` | PC 스토어 가격 수집 | isthereanydeal.com → Apps |
| `TWITCH_CLIENT_ID` · `TWITCH_CLIENT_SECRET` | 게임 정보 (IGDB) | dev.twitch.tv → Console → Applications |
| `STEAM_KEY` | 동접 · 리뷰 | steamcommunity.com/dev/apikey |
| `GEMINI_API_KEY` · `AI_MODEL` | AI 리뷰 요약 · 사양 판정 · AI 모니터 | aistudio.google.com → API key |
| `GOOGLE_CLIENT_SECRET` (선택) | 구글 로그인 (HTTPS 도메인에서만 동작) | Google Cloud Console → OAuth 클라이언트 |
| `SMTP_PASSWORD` (선택) | 목표가 알림 메일 | Gmail → 2단계 인증 → 앱 비밀번호 |

키는 **Docker secret** 으로만 들어가 컨테이너 안 `/run/secrets/` 로 전달됩니다 (레포 · 이미지 · 로그에 남지 않음).

#### ⑤ 실행
```bash
# 키를 채웠다면 — 배포 + 키 등록 + 게임 30개 바로 수집까지 한 번에
./deploy/local/use-keys.sh deploy/local/keys.env

# 키 없이 띄워만 보려면
./deploy/local/local-up.sh            # 메모리 8GB 면: LITE=1 ./deploy/local/local-up.sh
```
스크립트가 하는 일: 단일 노드 swarm 생성 → 이미지 8개 빌드 → secret 생성(DB 비밀번호는 무작위, `deploy/.secrets/` 에 저장) → 스택 배포 → DB 기동 대기 → 초기화(`post-deploy.sh`: Mongo 복제 셋 · DB 계정/테이블 · ES 인덱스 · Kafka 토픽 · 커넥터) → 자동 점검.
마지막 줄이 `결과: PASS n · FAIL 0` 이면 성공입니다.

#### ⑥ 접속 (내 PC 브라우저)
| 화면 | 주소 | 로그인 |
|---|---|---|
| 서비스 | `http://<VM IP>/` | — |
| Grafana (모니터링) | `http://<VM IP>:3000` | `admin` / `cat deploy/.secrets/grafana_admin_password` |
| Kibana (클릭 기록) | `http://<VM IP>:5601` | `elastic` / `cat deploy/.secrets/es_elastic_password` |

VM IP 는 `ip -4 addr` 로 확인합니다. 화면이 예전 그대로면 **Ctrl+F5**.

#### ⑦ 잘 돌고 있는지 보기
```bash
docker stack services gamenuri                                        # 전체 상태 (REPLICAS 가 1/1)
./deploy/local/smoke-test.sh 2>&1 | grep -E "FAIL|결과"               # 자동 점검 다시
curl -sI http://localhost/api/games/1/prices | grep -i x-api-service  # → price-svc (MSA 라우팅)
docker service logs -f --since 5m gamenuri_game-svc                   # 서비스 로그
./deploy/local/collect-now.sh                                         # 수집 지금 한 번 더 (키 필요)
```
Grafana → Explore → Prometheus 에서 `up{job="backend"}` (서비스 5개 생존), `sum by (service) (rate(http_requests_total{job="backend"}[1m]))` (서비스별 요청 수).

#### ⑧ 끄기 · 다시 켜기
```bash
./deploy/local/local-down.sh            # 스택만 내림 (DB 데이터 · 이미지 · secret 유지)
./deploy/local/local-up.sh              # 다시 올림 (키는 이전 값 유지)
docker swarm leave --force && docker volume prune -af   # 완전 초기화 (데이터까지 삭제)
```

#### ⑨ 자주 겪는 문제
| 증상 | 조치 |
|---|---|
| `elasticsearch` 재시작 반복 · `max virtual memory areas` | ②의 `vm.max_map_count` 설정 후 `docker service update --force gamenuri_elasticsearch` |
| 서비스가 `0/1` · `insufficient resources` / OOM | VM 메모리 늘리기, 또는 `LITE=1` |
| `network ... not found` 로 배포 실패 | 방금 내린 네트워크가 지워지는 중 → 30초 뒤 `./deploy/local/local-up.sh` 다시 |
| 목록은 나오는데 새 데이터가 안 보임 | 읽기는 Replica 에서 함 → `docker exec $(docker ps -qf name=gamenuri_mariadb-re) mariadb -uroot -p"$(cat deploy/.secrets/mariadb_root_password)" -e 'SHOW REPLICA STATUS\G' \| grep Running` 이 Yes/Yes 인지 |
| 수집기 FAIL (`collector-*` 0/1) | 키가 비었거나 틀림 → `docker service logs gamenuri_collector-igdb` |
| 로그인이 바로 풀림 | http://IP 에서는 구글 로그인이 안 됨 (HTTPS 도메인 필요). 나머지 기능은 정상 |

더 자세한 내용: [`deploy/local/README.md`](deploy/local/README.md)

### 6-2. 운영 (PC 2대 · Swarm VM 9대 또는 Single node0)
[`docs/workbook/김준영/WORKBOOK-vm-구축.md`](docs/workbook/김준영/WORKBOOK-vm-구축.md) (VM · swarm 구성) → [`deploy/README.md`](deploy/README.md) 6장 (`setup-swarm.sh` → `deploy.sh` → `post-deploy.sh`). Single 은 [`deploy/targets/README.md`](deploy/targets/README.md) Compose 장.

## 7. 디렉터리

| 경로 | 내용 |
|---|---|
| `deploy/docker-stack.yml` | 운영 스택 (서비스 · 네트워크 · secret · config · 배치 규칙) |
| `deploy/docker/` | Dockerfile (python 서비스 공용 · frontend · kafka-connect · ES+nori · ops-tools) · 엔트리포인트 스크립트 |
| `deploy/config/` | nginx(API 게이트웨이) · Prometheus · 경보 규칙 · Alertmanager · Grafana · Monstache |
| `deploy/network/` | 호스트 · 게이트웨이 방화벽 · 노드 준비 · swarm 부트스트랩 · HAProxy |
| `deploy/local/` | 한 대용 스택 생성(`make-local.py`) · 올리기/내리기 · 자동 점검 · 수집 즉시 실행 |
| `devops/` | Gitea · act_runner · Harbor |
| `.gitea/workflows/` | CI/CD 파이프라인 |
| `ai-monitor/` | AI 모니터 (FastAPI · Gemini · Slack) |
| `backend/app/main.py` | 도메인별 라우터 선택 (`SERVICE_DOMAINS`) |
| 그 외 | 원래 겜누리 코드 (`collector/` · `pipeline/` · `backend/` · `frontend/` · `infra/` · `docs/`) |

## 8. 원래 코드에서 바꾼 것

| 파일 | 바꾼 내용 |
|---|---|
| `backend/app/main.py` | `create_app(domains)` · `ROUTERS_BY_DOMAIN` — 도메인별로 라우터만 골라 붙임 (기본은 전부) |
| `backend/app/core/config.py` | `SERVICE_DOMAINS`, `COOKIE_SECURE` 설정 추가 |
| `backend/app/services/auth.py` | 로그인 쿠키 `Secure` 를 설정값으로 (http 로 테스트하는 로컬만 false) |
| `backend/tests/test_service_domains.py` | 도메인 분리 · nginx 라우팅 일치 테스트 (신규) |
| `frontend/src/api/client.js` | `crypto.randomUUID` 가 없는 http 접속에서도 동작하도록 대체 구현 (상세 화면 멈춤 수정) |
| `pyproject.toml` | ai-monitor 테스트 경로 추가 |

## 9. 검증 결과 (단일 노드 Swarm VM)

- 스택 45개 서비스 배포, 자동 점검 **PASS 57 / FAIL 2** → 두 건 원인 수정(ES 수집 파이프라인 이름 · 점검 방법)
- 데이터 흐름 확인: 수집기 → Kafka → refiner → Connect → MariaDB(Primary → Replica 복제) → API → 화면
- 백엔드 테스트 500개 · ruff 통과, nginx 설정 문법(`nginx -t`) · 경로 라우팅, Prometheus 설정/규칙(`promtool`) 검사 통과

---
원본 프로젝트: 겜누리 (더존 Python Pilot Project 2팀) — [`README.game-nuri.md`](README.game-nuri.md)
