# deploy — 겜누리 Docker Swarm 배포

VM 17대 + systemd 구성을 **Swarm 노드 5대 + 운영 VM 4대**로 옮긴다. 코드는 그대로다 — 서비스 이름을 `docs/network.md` 호스트 이름(`mariadb-pr`, `mongodb-pr`, `kafka1`, `elk` …)과 같게 해서 `.env` 값·`pipeline/connect/*.json` 을 고치지 않아도 동작한다.

| 폴더 / 파일 | 내용 |
|---|---|
| `network/` | 네트워크 설계 · 게이트웨이 · 노드 표준화 · swarm 구성 → **`network/README.md`** |
| `docker-stack.yml` | 스택 정의 (서비스 41개 · overlay 5개 · secret 26개) |
| `docker/` | 우리 이미지 Dockerfile 과 진입 스크립트 |
| `config/` | nginx · Prometheus(+경보 규칙) · Alertmanager · Grafana(대시보드 7개) · Loki(+로그 경보) · Alloy · Monstache — dev 와 같은 파일 |
| `setup-swarm.sh` → `deploy.sh` → `post-deploy.sh` | 처음 1번 → 매 배포 → 처음 배포 후 1번 |
| `local/` | **내 PC 에서 전체를 띄우고 자동 점검** → `local/README.md` |
| `../devops/` | 사내 관리: Gitea · Harbor · CI runner (swarm 밖) |
| `../ai-monitor/` | AI 모니터링 서비스 |
| `../.gitea/workflows/deploy.yml` | CI/CD (검사 → 빌드 → Trivy → Harbor → 배포) |

## 1. 무엇이 어디로 옮겨 가나

| 기존 (VM · systemd) | Swarm |
|---|---|
| frontend1·2 (nginx) | `frontend` ×2 — 짝 고정(FE1→BE1) 대신 **API 게이트웨이**: URL 경로로 도메인 서비스를 골라 VIP 로 분산 |
| backend1·2 (`backend.service`, 모놀리스) | 도메인 서비스 5개 `user-svc` · `game-svc` · `price-svc` · `review-svc` · `event-svc` 각 ×2 (9장) |
| `backend-alerts.timer` (backend1만) | `backend-alerts` — swarm-cronjob 매시 50분, 항상 1개라 중복 메일 없음 |
| `collector@*.timer` 8개 · flock | `collector-*` 8개 — swarm-cronjob 같은 시각, `skip-running` 이 flock 대신 |
| `refiner.service` (kafka1~3) | `refiner` ×2 (같은 consumer group) |
| `kafka-connect.service` + 플러그인 수동 복사 | `kafka-connect` 이미지에 플러그인 5종을 넣어 빌드 · 등록은 `connect-apply` |
| kafka1~3 + backup·monitoring 투표자 | `kafka1`~`3` 브로커 + `kafka4`·`kafka5` 투표자 (투표자 5대 그대로) |
| mariadb-pr·re | `mariadb-pr` · `mariadb-re` (공식 이미지 복제 설정) |
| mongodb-pr · mongo-se1·2 | 같은 이름 3개 (rs0 · keyFile) |
| elk (ES·Kibana·Monstache) · es-users-sync | `elasticsearch`(별칭 `elk`, nori 포함) · `kibana` · `monstache` · `es-users-sync` |
| valkey | `valkey` |
| monitoring (Prometheus·Grafana) · exporter 들 | `prometheus`(별칭 `monitoring`) · `grafana` · `alertmanager` · `ai-monitor` · exporter · `cadvisor`(global) |
| 로그 · 관리 화면 | `loki`(ops) · `alloy`(global, 노드마다 로그 수집) · `portainer`(ops, :9443) · `portainer-agent`(global) |
| `connect-status-exporter.sh` (textfile) | `connect-exporter` (같은 지표 이름 → `kafka.rules.yml` 그대로) |
| backup VM cron `backup.sh` | `backup` — swarm-cronjob 03:00, 저장은 backup VM NFS |
| – | **`ai-monitor`** (경보 + 지표 → Gemini 해석 → Slack) |
| proxy · monitoring (게이트웨이 겸 서비스) | gw1 · gw2 (게이트웨이 전용) |

## 2. 노드와 역할

| PC | 노드 | 역할 | 주로 도는 것 |
|---|---|---|---|
| PC1 | **app1** | **MANAGER** | frontend · backend · refiner · kafka-connect (무상태) · kafka4(투표) · swarm-cronjob |
| PC1 | app2 | worker | kafka3 · mongo-se2 · collector 8개 · 무상태 |
| PC2 | data1 | worker | mariadb-pr · mongodb-pr · valkey · kafka1 (쓰기 원본) |
| PC2 | **data2** | **MANAGER** | mariadb-re · mongo-se1 · kafka2 · monstache · backup · 무상태(PC2 몫) |
| PC2 | **ops** | **MANAGER** | elasticsearch · kibana · prometheus · grafana · alertmanager · ai-monitor · kafka5(투표) |

## 3. 매니저 · 워커 배치 원칙 (효율 · 장애 관점)

**① 매니저는 3대.** Raft 는 과반이 살아야 움직인다. 1대는 장애에 못 버티고, 5대는 노드 5대가 전부 매니저가 되어 Raft 통신만 늘어난다. 3대 = 1대 장애까지 견딤.

**② 과반(매니저 2대)은 PC2 에 둔다.** 물리 PC 가 2대라 어떻게 나눠도 한쪽 PC 가 과반을 갖는다. 그렇다면 **어차피 꺼지면 서비스가 멈추는 PC**(쓰기 원본 DB 가 있는 PC2)에 과반을 두는 것이 이득이다.
- PC1 이 꺼짐 → 매니저 2대(data2 · ops) 살아 있음 → 클러스터가 무상태 서비스를 PC2 로 옮겨 **서비스 계속**
- PC2 가 꺼짐 → 과반 없음. 하지만 DB 원본이 없어 서비스는 어차피 멈춘다 → 잃는 것이 없다

같은 원칙을 모든 투표에 맞췄다: **Kafka 투표자 3:2 · MongoDB 2:1 · Kafka 브로커 2:1 (PC2:PC1)** → PC1 이 꺼져도 Kafka 쓰기(min.insync=2) · Mongo Primary 선출이 유지된다.

**③ 매니저는 쓰기 원본 DB 노드(data1)를 피한다.** DB 가 디스크·메모리를 몰아 쓰면 Raft 하트비트가 늦어져 매니저가 떨어져 나가고, 그 순간 DB 장애 + 클러스터 장애가 겹친다. data1 은 워커로 두고 DB 만 돌린다.

**④ 매니저도 일을 시킨다 (drain 하지 않음).** 노드가 5대뿐이라 매니저 3대를 비우면 워커 2대가 전부를 떠안는다. 대신 모든 서비스에 `resources.reservations` 를 줘서 스케줄러가 노드를 꽉 채우지 않게 하고, Raft 가 쓸 여유(CPU 0.5 · 메모리 1GB)를 남긴다 (5장 사이징).
> 트래픽이 커지면 이 원칙만 바꾼다: 노드를 늘리고 `docker node update --availability drain <manager>`.

**⑤ 무상태는 고정하지 않고, 상태는 고정한다.**
- 무상태(frontend · backend · refiner · kafka-connect): `stateless=true` 노드 4대 중 **PC 마다 1개씩** (`spread: node.labels.zone`, `max_replicas_per_node: 1`). 한쪽 PC 가 죽으면 남은 PC 로 옮겨 간다.
- 상태(DB · Kafka · ES · Prometheus): local 볼륨이 노드를 따라가지 않으므로 라벨로 **노드 고정**. 이중화는 복제(Replica · rs0 · 브로커 복제 3)가 맡는다.
- data1 에는 `stateless` 라벨을 주지 않는다 → 원본 DB 노드에 무상태가 끼어들지 않음.

## 4. 장애 시나리오

| 장애 | 결과 | 자동 처리 |
|---|---|---|
| app1 또는 app2 1대 | 서비스 계속 | 무상태 task 가 다른 노드로 이동 · mongo-se2 / kafka3 빠져도 과반 유지 |
| data2 1대 | 서비스 계속 (읽기는 Primary 로) | 매니저 2/3 유지 · Kafka 브로커 2/3 · Mongo 2/3 |
| ops 1대 | 서비스 계속, 검색은 DB 모드로 자동 대체 · 모니터링 멈춤 | 매니저 2/3 유지 |
| data1 1대 | **쓰기 중단** (MariaDB Primary) · Mongo 는 se1 이 Primary 로 승격 | MariaDB 승격은 수동 (Runbook) |
| PC1 전체 | 서비스 계속 (무상태가 PC2 로) · 수집기 멈춤(상태 파일이 app2) | 매니저 2/3 · Kafka 투표 3/5 · Mongo 2/3 |
| PC2 전체 | 서비스 중단 (DB 원본) | 2개 PC 구성의 한계 — 백업(PC1 backup VM)으로 복구 |

## 5. 사이징 (reservation 합계 + OS/Docker 1GB + Raft 여유)

| VM | 권장 RAM | vCPU | 근거 |
|---|---|---|---|
| app1 | 6 GB | 2 | 무상태 + Connect 1G + 투표자 |
| app2 | 6 GB | 2 | 브로커 1.6G + Mongo 1G + 수집기 |
| data1 | 6 GB | 2 | MariaDB 1G + Mongo 1G + 브로커 1.6G + Valkey |
| data2 | 8 GB | 2 | 복제본들 + 무상태(PC2 몫) + 매니저 |
| ops | 8 GB | 2~4 | ES 3G(힙 2G) + Kibana · Prometheus 각 1G + 매니저 |
| gw1 · gw2 | 1 GB | 1 | HAProxy · iptables |
| backup | 1 GB | 1 | NFS |
| devops | 4 GB | 2 | Harbor + Gitea + 이미지 빌드 |
| **합계** | PC1 ≈ 14 GB · PC2 ≈ 27 GB | | 기존 17대보다 VM 수 · 메모리 모두 줄어듦 |

## 6. 처음 배포

```bash
# 0) 네트워크 · swarm · devops 준비            → network/README.md 5장, ../devops/README.md
# 1) ES 이미지 (버전이 바뀔 때만)
docker build -f deploy/docker/elasticsearch.Dockerfile -t harbor.gamenuri.internal:8443/gamenuri/elasticsearch:8.19.26-wolfi .
docker push harbor.gamenuri.internal:8443/gamenuri/elasticsearch:8.19.26-wolfi
docker build -f deploy/docker/kibana.Dockerfile -t harbor.gamenuri.internal:8443/gamenuri/kibana:8.19.26-wolfi.1 .
docker push harbor.gamenuri.internal:8443/gamenuri/kibana:8.19.26-wolfi.1
# 2) 나머지 이미지는 CI 가 만든다 (main 에 merge → .gitea/workflows/deploy.yml)
# 3) manager app1 에서
cd /opt/game-nuri/repo/deploy
./setup-swarm.sh          # 라벨 · secret · .env
./deploy.sh <sha-7자>     # 스택 배포 (CI 의 deploy 단계와 같은 스크립트)
./post-deploy.sh          # rs0 · DB 계정 · ES 계정/인덱스 · 토픽 · 커넥터
```

이후 배포는 **main 에 merge 하면 끝**이다. CI 가 테스트 → 빌드 → 취약점 검사 → push → `deploy.sh <sha>` → 수렴 확인까지 하고, 헬스체크에 실패한 서비스는 `failure_action: rollback` 으로 직전 버전으로 돌아간다.

## 7. 운영 명령

```bash
docker stack services gamenuri                     # 전체 상태 (REPLICAS 가 n/n 인지)
docker service ps gamenuri_price-svc --no-trunc    # 실패 이유 (서비스 이름은 *-svc 5개)
docker service logs -f --since 10m gamenuri_price-svc
docker service rollback gamenuri_price-svc         # 직전 버전으로 (그 도메인만)
curl -sI http://<app1>/api/games/1/prices | grep -i x-api-service   # 이 URL 을 어느 서비스가 받았는지
docker service scale gamenuri_collector-danawa=1   # 수집기를 지금 한 번 실행
docker service scale gamenuri_connect-apply=1      # 커넥터 설정 다시 적용
docker node ls                                     # 노드 · 매니저 상태
```

## 9. 백엔드 MSA (도메인별 서비스)

한 코드베이스(`backend/`)·한 이미지(`gamenuri/backend`)를 **도메인마다 따로 배포**한다. 서비스마다 `SERVICE_DOMAINS` 로 붙일 라우터만 고른다 (`backend/app/main.py` 의 `ROUTERS_BY_DOMAIN`). 값이 없거나 `all` 이면 예전처럼 전부 붙은 모놀리스라 로컬 개발 · 테스트는 그대로다.

| 서비스 | 맡는 API | 주로 쓰는 저장소 | 네트워크 |
|---|---|---|---|
| `user-svc` | `/api/auth/*` · `/api/me*` (로그인 · 찜 · 목표가 알림 · 추천 · 사양) | MariaDB users/wishlist/alerts · Valkey 세션 | back · db · mon |
| `game-svc` | `/api/games` · `/api/games/{id}` · requirements · spec-check(AI) · genres · tags · players · `/api/health` | MariaDB games · ES | back · db · mon |
| `price-svc` | `/api/games/{id}/(prices·history·lowest·timing·prediction)` · `/api/games/deals` · `/api/exchange-rates` | MariaDB prices_* | back · db · mon |
| `review-svc` | `/api/games/{id}/reviews(/summary)` | MongoDB reviews · Gemini | back · db · mon |
| `event-svc` | `/api/events` · `/api/search/*` · `/api/stats/*` | **Kafka** clickstream · ES · Prometheus | back · db · **kafka** · mon |

- **게이트웨이** — frontend nginx 의 `map $uri $api_svc` (`config/nginx/default.conf`). 위에서부터 처음 맞는 규칙이 이긴다. 응답 헤더 `X-Api-Service` 로 어느 서비스가 받았는지 보인다.
- **일치 보장** — `backend/tests/test_service_domains.py` 가 ① 모든 API 가 정확히 한 도메인에 속하는지 ② nginx 규칙이 그 도메인으로 보내는지를 CI 에서 확인한다. 라우터를 추가하면 이 테스트가 nginx 수정을 요구한다.
- **장애 격리** — `price-svc` 가 죽어도 목록 · 상세 · 로그인은 계속된다 (`smoke-test.sh` 6번). Kafka 를 쓰는 건 `event-svc` 뿐이라 kafka-net 에도 그것만 붙는다.
- **모니터링** — Prometheus `job="backend"` 하나에 5개를 모으고 `service` 라벨을 붙인다. API 순위(⑩)는 `sum by(handler)` 라 그대로 전체 순위, 경보는 `BackendServiceDown`(한 도메인 0개) · `BackendDegraded` · 5xx · p95 를 서비스별로 낸다.
- **DB** — 지금은 *Shared Database* (같은 MariaDB · Mongo). 다음 단계로 도메인별 DB 계정 · 스키마를 나누면 완전한 Database-per-service 가 된다.
- **배포 단위** — CI 는 이미지 하나만 만들고, `docker service update --image` 로 도메인별 롤링 · 롤백이 가능하다.

## 8. 검증 상태

**확인함** (Docker Engine 29 · 단일 노드 swarm 에 실제 배포)
- 스택 41개 서비스(MSA 분리 후 45개) · secret 26개 · config 7개 · overlay 5개가 오류 없이 생성됨 (`docker stack deploy`)
- overlay 옵션 적용: 대역 10.20.10~50.0/24 · MTU 1450/1400 · back-net·db-net `encrypted` · db-net `internal`
- 배치 규칙: data1 라벨 노드에는 data1 몫(kafka1 · mariadb-pr · mongodb-pr · valkey · exporter)만 올라가고, 무상태(frontend · *-svc · refiner · Connect)는 올라가지 않음
- swarm-cronjob 라벨 · `replicas: 0` · `restart: none` 잡 구성, `SERVER_NAME={{.Node.Hostname}}` 템플릿, secret → 환경 변수 이름
- ruff (레포 전체) · ai-monitor pytest · 셸 스크립트 문법

**아직 못 함** — 이 작업 환경은 이미지 저장소 접속이 막혀 이미지를 받을 수 없었다. `deploy/local/` 로 PC 에서 처음 띄울 때 확인된다.
- 이미지 빌드 (특히 `kafka-connect` 플러그인 다운로드 주소 · `ops-tools` 의 mongodb-database-tools)
- 이미지 태그: `elasticsearch:8.19.26` · `rwynn/monstache:6.8.0`(셸 포함 여부) · `crazymax/swarm-cronjob:1.16.1` · `percona/mongodb_exporter:0.55.0`
- `mariadb:10.11` 의 `MARIADB_MASTER_HOST` 복제 자동 설정 · Rocky Linux 10 용 docker-ce 저장소

## 모니터링 · 로그 (12/09 추가 — 담당 김남국)

| 화면 | 주소 | 비고 |
|---|---|---|
| Grafana | `https://<gw>:3000` (HAProxy) | 첫 화면 **00 관제 현황판** · 대시보드 7개 (`config/grafana/dashboards`, `build_dashboards.py` 로 생성) |
| Portainer | `https://<ops>:9443` | **처음 5분 안에** 관리자 생성 (넘기면 `docker service update --force gamenuri_portainer`) |
| Loki | 내부 `loki:3100` | Grafana Explore · ai-monitor 가 읽음. 7일 보관 |
| **관제상황판** | `http://<mon1>:8001/noc` | ai-monitor 직접 만든 관제 화면 (종합 · 아키텍처 · 인프라 · 컨테이너 · 로그). mon1 호스트 포트, `host-publish-firewall.sh swarm-mon` 으로 **관리자 대역(ADMIN_CIDR)만**. 쓰기 요청(POST /alerts · /ask …)은 ai-monitor 가 내부망에서만 받는다. Single(node0)은 `127.0.0.1:8001` → SSH 터널 |

- **로그 흐름**: 노드마다 `alloy` → (비밀번호 · 토큰 가림, 레벨 분류, nginx JSON 접속 로그 파싱) → `loki` → Grafana 05 · 06
  → 로그 경보(`config/loki/logs.rules.yml`: ErrorLogSpike · WebHigh5xx · ContainerCrashLog) → Alertmanager → ai-monitor → Slack
- **설정 해시**: 대시보드 · Loki · Alloy 파일은 `CFG_MON` 하나로 묶는다 (`deploy.sh` 가 계산). 하나라도 바꾸면 전부 새 config 로 교체
- **Grafana 플러그인**(시계 · Infinity)은 처음 시작할 때 grafana.com 에서 받는다 → ops 노드가 인터넷에 나갈 수 있어야 한다 (v2: egress-net)
- **ai-monitor Slack**: 토큰 secret `slack_bot_token` · `slack_app_token` (없으면 `unset` → 웹훅만), `.env` 의 `SLACK_CHANNEL` · `SLACK_ACTION_USERS`
- **Slack 버튼으로 서비스 재시작**(`AI_ACTION_MODE=swarm`)은 ai-monitor 가 **manager 노드**에서 Docker 소켓을 써야 한다.
  기본은 `off` (v2 는 manager 가 drain 이라 불가). 알림 · AI 판단 · 장애 보고서 · 로그 분석 · 질문은 그대로 동작
- 처음 배포 전: `setup-swarm.sh` 를 다시 실행해 새 secret 2개를 만든다 (있는 건 건너뜀)

### 데이터베이스 · 입구 · 수집 · 복제 수 (12/10 추가)

**07 데이터베이스** 대시보드와 경보로 그동안 안 보이던 곳을 채웠다 (`config/prometheus/rules/platform.rules.yml` 의 `databases` · `coverage`).

| 무엇을 | 어떻게 | 경보 |
|---|---|---|
| **백업 성공 여부** | `backup` 이 끝나며 결과를 `pushgateway` 로 보낸다 (`PUSHGATEWAY_URL`) | BackupFailed · BackupStale(26시간) · BackupNeverReported |
| **Elasticsearch** | `elasticsearch-exporter` (상태 · 인덱스별 문서 · 힙 · 디스크) | ElasticsearchDown · ClusterRed · HeapHigh · DiskHigh |
| **Valkey** | `valkey-exporter` (redis_exporter) | ValkeyDown · ValkeyMemoryHigh |
| MariaDB · MongoDB | 기존 exporter + 연결 수 · Mongo 다운 | MariaDBConnectionsHigh · MongoDBDown |
| 노드 디스크 · CPU (전체) | node_exporter | NodeDiskLow(85%) · NodeDiskCritical(95%) · NodeCpuHigh |
| **Monstache 동기화** | MongoDB `gamenuri_raw.games` 수(collstats) vs ES `games` 문서 수 | MonstacheSyncGap |
| **사용자 입구 · 인증서** | `blackbox-exporter` 가 게이트웨이에 도메인 이름으로 HTTPS 접속 | EntryDown · CertExpiringSoon(14일) · CertExpiringCritical(3일) |
| **수집기 멈춤** | raw 토픽별 유입량 (kafka-exporter) | RawTopicNoData(26시간) · 가격 이력은 8일 |
| **서비스 복제 수** | `docker-stack.yml` 의 replicas vs cAdvisor 가 본 실행 중 컨테이너 | ServiceReplicasMissing |

- **복제 수 기준값**은 `python3 config/prometheus/gen_replicas.py` 가 만든 `rules/replicas.rules.yml`. **`docker-stack.yml` 의 replicas 를 바꾸면 다시 실행**한다
- 로컬(PC 1대) 스택은 복제 수 경보를 끄고(`replicas.off.yml`) 입구 확인(blackbox)을 뺀다
- 처음 배포 후: `post-deploy.sh` 를 다시 실행한다 (exporter 의 `SLAVE MONITOR` 권한)

### 관제실 화면 (12/10 추가)

ai-monitor 의 **`/noc`** 가 Grafana 와 같은 데이터를 겜누리 디자인으로 그린다: 요청 경로 · 데이터 경로를 **노선도**로,
고장 난 역은 빨갛게 깜박이고 그 역에 닿는 구간은 운행이 멈춘다(점선). 위는 상태 한 문장 · 시계, 오른쪽은 경보 · 장애 기록,
아래는 가용성 · 초당 요청 · 오류율 · p95 · 자원. 데이터는 `/noc/data` (2초 캐시).
dev: `http://<VM>:8001/noc`. 운영은 ai-monitor 포트를 열지 않았으므로 필요하면 내부망 전용으로 연다
(`/alerts` 도 같이 열리니 바깥에 공개하지 않는다).

### 운영 장치 (12/10 추가 — 현업 기준)

| 장치 | 무엇 | 어디 |
|---|---|---|
| **Watchdog** | 늘 울리는 경보가 1분마다 ai-monitor `/heartbeat` 로. 끊기면(Prometheus · Alertmanager 다운) ai-monitor 가 Slack 에 **직접** 알림 | `rules/platform.rules.yml`(meta) · `alertmanager.yml`(heartbeat 경로) · `WATCHDOG_TIMEOUT_SEC` |
| **런북** | 모든 경보의 뜻 · 확인 · 조치 · 담당. Slack 경보에 **📖 대응 절차** 링크 | `docs/runbooks/alerts.md` · `RUNBOOK_BASE_URL` |
| **SLO** | 가용성 99.5% · 1초 안 응답 95%. 경보는 **오류 예산 소진율**(14.4배 🚨 · 6배 ⚠️) | `rules/platform.rules.yml`(slo) · Grafana **08 서비스 수준** |
| **배포 표시** | 모든 그래프에 세로선: 앱 컨테이너 시작(배포 · 재시작) · `POST /deploys` 기록 | Grafana annotation |
| **잠시 끄기** | Slack **[🔕 60분 조용히]** → Alertmanager silence (자동 점검은 음소거). 끝나면 저절로 다시 울림 | `MUTE_MINUTES` · `ALERTMANAGER_URL` |


## 공식 이미지 버전 올리기 확인 기록 (2026-12-14)
- Elasticsearch · Kibana 8.19.25 → 8.19.26: ES 빌드 · push 명령과 버전 표기도 8.19.26 (Harbor 에 8.19.26 이 있어야 첫 배포가 된다)
- mongodb_exporter 0.40.0 → 0.55.0 (`--collect-all --compatible-mode` 그대로). 대시보드 · 경보 지표 확인
  - dev(Mongo 1대): mongodb_rs_members_health · mongodb_op_counters_total · mongodb_connections · mongodb_collstats_storageStats_count 나옴
  - 임시 3대 복제 세트(PRIMARY 1 · SECONDARY 2): 위 지표 + mongodb_mongod_replset_member_replication_lag 가 SECONDARY 2대 각각 나옴 (라벨 name 그대로)
  - dev 에서 replication_lag 이 없는 것은 SECONDARY 가 없어서. exporter 는 시작 직후 첫 수집이 덜 모이므로 1~2번 뒤에 확인
- prometheus v3.17.0: promtool check config SUCCESS (규칙 50개), dev Healthy
- kafka 브로커 4.4.0: dev 에서 Kafka Connect 커넥터 · 작업 54개 RUNNING
