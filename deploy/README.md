# deploy — 겜누리 Docker Swarm 배포

VM 17대 + systemd 구성을 **Swarm VM 9대(매니저 3 · 워커 6) + devops 1대**, 또는 **Single(node0, Compose) 1대**로 옮긴다 (둘은 동시에 켜지 않는다).
> 노드 배치의 기준은 `targets/render.py` 의 `PIN` · `NODES` 다 (TARGET_V2, 12/11 구성). 배치를 바꾸면 이 문서 2~5장과 루트 `README.md` 1장을 같이 고친다.

 코드는 그대로다 — 서비스 이름을 `docs/network.md` 호스트 이름(`mariadb-pr`, `mongodb-pr`, `kafka1`, `elk` …)과 같게 해서 `.env` 값·`pipeline/connect/*.json` 을 고치지 않아도 동작한다.

| 폴더 / 파일 | 내용 |
|---|---|
| `network/` | 네트워크 설계 · 게이트웨이 · 노드 표준화 · swarm 구성 → **`network/README.md`** |
| `docker-stack.yml` | 스택 정의 (서비스 41개 · overlay 5개 · secret 29개) |
| `docker/` | 우리 이미지 Dockerfile 과 진입 스크립트 |
| `config/` | nginx · Prometheus(+경보 규칙) · Alertmanager · Grafana(대시보드 7개) · Loki(+로그 경보) · Alloy · Monstache — dev 와 같은 파일 |
| `setup-swarm.sh` → `deploy.sh` → `post-deploy.sh` | 처음 1번 → 매 배포 → 처음 배포 후 1번 |
| `local/` | **내 PC 에서 전체를 띄우고 자동 점검** → `local/README.md` |
| `../devops/` | 사내 관리: Gitea · Harbor · CI runner (swarm 밖) |
| `../ai-monitor/` | AI 모니터링 서비스 |
| `../.gitea/workflows/ci.yml` · `release.yml` | CI (검사 → 빌드 → Trivy → Harbor) · 릴리스 태그 → 자동 배포 · ZAP |

## 1. 무엇이 어디로 옮겨 가나

| 기존 (VM · systemd) | Swarm |
|---|---|
| frontend1·2 (nginx) | `frontend` ×2 — 짝 고정(FE1→BE1) 대신 **API 게이트웨이**: URL 경로로 도메인 서비스를 골라 VIP 로 분산 |
| backend1·2 (`backend.service`, 모놀리스) | 도메인 서비스 5개 `user-svc` · `game-svc` · `price-svc` · `review-svc` · `event-svc` 각 ×2 (9장) |
| `backend-alerts.timer` (backend1만) | `backend-alerts` — 매시 50분, 항상 1개라 중복 메일 없음 |
| `collector@*.timer` 8개 · flock | `collector-*` 8개 — 같은 시각. 일정은 `targets/swarm.generated.cron` 을 mgr1 crontab 에 설치, `run-job.sh` 의 flock 으로 겹침 방지 |
| `refiner.service` (kafka1~3) | `refiner` ×1 · data3 고정 (상태 볼륨 `refiner-state` 가 노드에 묶임 · backup 과 같은 노드) |
| `kafka-connect.service` + 플러그인 수동 복사 | `kafka-connect` 이미지에 플러그인 5종을 넣어 빌드 · 등록은 `connect-apply` |
| kafka1~3 + backup·monitoring 투표자 | `kafka1`~`3` 브로커 + `kafka4`·`kafka5` 투표자 (투표자 5대 그대로) |
| mariadb-pr·re | `mariadb-pr` · `mariadb-re` (공식 이미지 복제 설정) |
| mongodb-pr · mongo-se1·2 | 같은 이름 3개 (rs0 · keyFile) |
| elk (ES·Kibana·Monstache) · es-users-sync | `elasticsearch`(별칭 `elk`, nori 포함) · `kibana` · `monstache` · `es-users-sync` |
| valkey | `valkey` |
| monitoring (Prometheus·Grafana) · exporter 들 | `prometheus`(별칭 `monitoring`) · `grafana` · `alertmanager` · `ai-monitor` · exporter · `cadvisor`(global) |
| 로그 · 관리 화면 | `loki`(mon1) · `alloy`(global, 노드마다 로그 수집) · `portainer`(mon1, :9443) · `portainer-agent`(global) |
| `connect-status-exporter.sh` (textfile) | `connect-exporter` (같은 지표 이름 → `kafka.rules.yml` 그대로) |
| backup VM cron `backup.sh` | `backup` — 03:00 (KST), data3 로컬 `/srv/gamenuri/backup` → 호스트 rsync 로 backup VM. 정제기 상태 · `SNAPSHOT_AT` 포함 |
| – | **`ai-monitor`** (경보 + 지표 → Gemini 해석 → Slack) |
| proxy · monitoring (게이트웨이 겸 서비스) | gw1 · gw2 (게이트웨이 전용) |

## 2. 노드와 역할

PC 2대(PC-A · PC-B, 각 i7-10700F · 32GB). VM 주소 · 크기는 `docs/workbook/김준영/WORKBOOK-vm-구축.md`.

| PC | 노드 | IP | 역할 | 주로 도는 것 |
|---|---|---|---|---|
| B | **mgr1** | .241 | **MANAGER** (active) | socket-proxy · 에이전트만 · 수집 · 백업 일정 cron (`swarm.generated.cron`, 한 대만) |
| B | **mgr2** | .242 | **MANAGER** (drain) | 일 안 함 |
| A | **mgr3** | .243 | **MANAGER** (drain) | 일 안 함 |
| B | app1 | .244 | worker · `role=app` `zone=b` | 무상태 (frontend · `*-svc` · kafka-connect) · 수집 job · kafka4(투표) |
| A | app2 | .245 | worker · `role=app` `zone=a` | 무상태 · 수집 job · kafka5(투표) |
| B | data1 | .246 | worker | mariadb-pr · mongodb-pr · valkey · kafka1 (쓰기 원본) |
| B | data2 | .247 | worker | elasticsearch · monstache · es-users-sync · mongo-se1 · kafka2 · exporter |
| A | data3 | .248 | worker | mariadb-re · mongo-se2 · kafka3 · **refiner** · **backup** |
| A | mon1 | .249 | worker | prometheus · grafana · alertmanager · loki · kibana · ai-monitor · portainer · pushgateway |
| A | devops | .240 | swarm 밖 | Gitea · Harbor · CI runner |
| B | node0 | .244 | Single (Compose) | 전부 한 대 (52개 서비스). **app1 과 IP 가 같아 Swarm 과 동시에 못 켠다** |

모든 worker 에 `alloy` · `portainer-agent` · `cadvisor` 가 1개씩 돈다 (매니저는 alloy · portainer-agent 만).

## 3. 배치 원칙 (효율 · 장애 관점)

**① 매니저는 3대, 일을 시키지 않는다 (mgr2 · mgr3 는 drain, mgr1 은 `socket-proxy` 때문에 active — 에이전트 말고는 오지 않는다).** Raft 는 과반이 살아야 움직인다. 3대 = 1대 장애까지 견딤. 매니저 VM 을 작게(1.5GB) 두고 서비스는 worker 에만 올려, DB 부하가 Raft 하트비트를 늦추는 일을 막는다.

**② 과반은 쓰기 원본 DB 가 있는 PC-B 에 둔다.** 물리 PC 가 2대라 한쪽이 과반을 갖는다. PC-B 가 꺼지면 원본 DB(data1)가 없어 서비스는 어차피 멈추므로, PC-A 가 꺼졌을 때 살아남는 쪽을 택한다.
같은 원칙을 모든 투표에 맞췄다 (PC-B : PC-A):

| 투표 | PC-B | PC-A | PC-A 가 꺼지면 |
|---|---|---|---|
| Swarm 매니저 | mgr1 · mgr2 | mgr3 | 2/3 → 유지 |
| Kafka 투표자 | kafka1 · kafka2 · kafka4 | kafka3 · kafka5 | 3/5 → 유지 |
| MongoDB rs0 | mongodb-pr · mongo-se1 | mongo-se2 | 2/3 → Primary 유지 |

**③ 무상태는 고정하지 않고, 상태는 고정한다.**
- 무상태(frontend · `*-svc` · kafka-connect · 수집 job): `role=app` 노드(app1 · app2)에 퍼진다. 한쪽이 죽으면 남은 쪽으로 옮겨 간다.
- 상태(DB · Kafka · ES · Prometheus · **정제기**): local 볼륨이 노드를 따라가지 않으므로 `node.hostname` 으로 **노드 고정** (`render.py` `PIN`). 이중화는 복제(Replica · rs0 · 브로커 복제 3)가 맡는다.
- 정제기는 코드상 무상태처럼 보이지만 상태 파일(지난 가격 · 게임 ID 대응표)이 있어 **1개 · data3 고정**이다. 매일 백업이 같은 노드에서 이 볼륨을 함께 뜬다 (`docs/decisions.md` 12-14 · 12-15).
- data 노드 · mon1 에는 무상태가 올라가지 않는다.

## 4. 장애 시나리오

| 장애 | 결과 | 자동 처리 |
|---|---|---|
| app1 또는 app2 1대 | 서비스 계속 | 무상태 task 가 남은 app 노드로 이동 · Kafka 투표 4/5 |
| 매니저 1대 | 서비스 계속 | 매니저 2/3 유지. mgr1 이면 수집 · 백업 일정이 멈춘다 → mgr2 로 손으로 옮긴다 (아래 "mgr1 장애 시 일정 옮기기") |
| data2 1대 | 서비스 계속, 검색은 DB 모드로 자동 대체 | Kafka 브로커 2/3 · Mongo 2/3 |
| data3 1대 | 서비스 계속 · **정제 멈춤**(가격 갱신 지연, Kafka 에 쌓였다가 돌아오면 처리) · 백업 멈춤 | Kafka 브로커 2/3 · Mongo 2/3 · 읽기는 Primary 로 |
| mon1 1대 | 서비스 계속 · 모니터링 · 경보 멈춤 | – |
| data1 1대 | **쓰기 중단** (MariaDB Primary) · Mongo 는 se1 이 Primary 로 승격 | MariaDB 승격은 수동 (`docs/runbooks/`) |
| PC-A 전체 | 서비스 계속 (app1 · data1 · data2) · 정제 · 백업 · 모니터링 멈춤 | 매니저 2/3 · Kafka 투표 3/5 · Mongo 2/3 |
| PC-B 전체 | 서비스 중단 (DB 원본 · 매니저 과반) | 2개 PC 구성의 한계 — 백업(`infra/backup/README.md`)으로 복구 |

### mgr1 장애 시 일정 옮기기 (수동)

자동 전환은 두지 않는다 (`docs/decisions.md` 12-17). `swarm-cronjob` 은 docker.sock 을 컨테이너에 주지 않으려고 배포에서 빼고(`targets/render.py`),
mgr2 · mgr3 는 drain 이라 되살려도 옮겨 가지 못한다. 멈춘 것은 `JobMissed`(매시간 작업은 약 2시간) · `BackupStale`(26시간) 경보로 알게 된다.

**미리 (mgr1 이 살아 있을 때, 일정이 바뀌면 다시)** — mgr2 에 실행 스크립트와 일정 파일을 둔다. **crontab 에는 넣지 않는다.**
```bash
# mgr1 에서
sudo crontab -l > /tmp/gamenuri-swarm.cron
scp /tmp/gamenuri-swarm.cron /opt/game-nuri/repo/deploy/targets/run-job.sh mgr2:/tmp/
# mgr2 에서
sudo install -D -m 755 /tmp/run-job.sh /opt/game-nuri/repo/deploy/targets/run-job.sh
sudo install -m 600 /tmp/gamenuri-swarm.cron /root/gamenuri-swarm.cron
timedatectl show -p Timezone --value        # Asia/Seoul 이어야 시각이 같다
```

**mgr1 이 죽었을 때 (mgr2 에서)**
1. `docker node ls` — mgr1 이 정말 `Down` 인지 본다. 네트워크만 잠깐 끊긴 것이면 옮기지 않는다 (mgr1 의 cron 이 계속 돌 수 있다).
2. `docker service ls | grep -e collector -e backup -e alerts` — `0/1` · `1/1` 로 남은 작업이 있으면 `docker service scale --detach=true gamenuri_<작업>=0`.
   작업 중에 mgr1 이 죽으면 1 로 남고, `run-job.sh` 는 0 이 아니면 **아무 말 없이 건너뛴다**.
3. `sudo crontab /root/gamenuri-swarm.cron` (root crontab 을 통째로 바꾼다 — 먼저 `sudo crontab -l` 이 비었는지 확인)

**되돌리기** — **mgr1 을 켜기 전에** mgr2 에서 `sudo crontab -r`. mgr1 은 켜지면 바로 자기 crontab 을 돌린다. 켠 뒤 2번을 한 번 더 확인한다.

## 5. 사이징 — 메모리 한계 합 vs VM 메모리

`limits.memory` 합 (렌더 결과 · global 에이전트 포함 · app1/app2 는 무상태를 반씩). 한계는 "최대 이만큼" 이라 실제 사용은 훨씬 적다 (12/15 node0 실측: kafka3 523MiB · mariadb-re 322MiB · mongo-se2 658MiB · refiner 30MiB).

| VM | VM 메모리 | 한계 합 | 비고 |
|---|---|---|---|
| mgr1~3 | 1.5GB | 에이전트만 (mgr1 은 socket-proxy 도) | mgr1 active · mgr2~3 drain |
| app1 · app2 | 4.5GB | 약 4.1GB | 무상태 6.4GB 를 두 대가 나눔 — 한 대가 죽으면 남은 대에 몰린다 (실사용 기준으로 확인 필요) |
| data1 | 4.0GB | 4.4GB | ⚠ VM 보다 크다 — 실사용 확인 대상 |
| data2 | 7.8GB | 6.1GB | ES 힙이 대부분 |
| data3 | 3.9GB | 4.3GB | ⚠ VM 보다 크다 — 정제기 256M 포함. 실사용 합 약 1.5GB |
| mon1 | 2.9GB | 3.3GB | ⚠ VM 보다 크다 |
| devops | 8GB | – | Harbor + Gitea + 빌드 (swarm 밖) |

> ⚠ 줄은 "모든 컨테이너가 동시에 한계까지 쓰면 모자란다" 는 뜻이다. 부하 시험(`docs/load-test-plan.md`) 에서 실사용을 재고 한계나 VM 메모리를 조정한다.

## 6. 처음 배포

Single(node0) 은 `targets/README.md` Compose 장과 `docs/workbook/한예찬/WORKBOOK-node0-배포.md`. Swarm 은 아래.

```bash
# 0) VM · swarm · devops 준비                  → docs/workbook/김준영/WORKBOOK-vm-구축.md, ../devops/README.md
# 1) ES · Kibana 이미지 (버전이 바뀔 때만)
docker build -f deploy/docker/elasticsearch.Dockerfile -t harbor.gamenuri.internal:8443/gamenuri/elasticsearch:8.19.26-wolfi .
docker push harbor.gamenuri.internal:8443/gamenuri/elasticsearch:8.19.26-wolfi
docker build -f deploy/docker/kibana.Dockerfile -t harbor.gamenuri.internal:8443/gamenuri/kibana:8.19.26-wolfi.1 .
docker push harbor.gamenuri.internal:8443/gamenuri/kibana:8.19.26-wolfi.1
# 2) 나머지 이미지는 CI 가 만든다 (main 에 merge → .gitea/workflows/ci.yml, 태그 sha-<7자>)
# 3) 매니저 mgr1 에서
cd /opt/game-nuri/repo/deploy
TARGET_V2=1 ./setup-swarm.sh          # mgr2·3 drain · app 라벨 · secret · .env
TARGET_V2=1 ./deploy.sh <태그>        # 스택 배포 (sha-<7자> 또는 1.0.0. 이미지별 태그는 아래)
TARGET_V2=1 ./post-deploy.sh          # rs0 · DB 계정 · ES 계정/인덱스 · 토픽 · 커넥터
# 4) 일정: 초기화 · 데이터 복원이 끝난 뒤에만 targets/swarm.generated.cron 을 mgr1 crontab 에 (시간대 Asia/Seoul)
```

> `sha-<7자>` 는 그 머지로 **바뀐 이미지에만** 생긴다 (12/15~). 한 `sha-` 로 9개를 다 띄우려면 그 커밋에 9개가 모두 있어야 하니, 평소에는 `1.0.0` 같은 릴리스 번호(이미지별 `<IMG>_TAG`)로 배포한다.

- **처음 배포 · 설정 변경은 사람이 한다** (위 명령). 이미지 버전만 바꾸는 배포는 릴리스 태그를 push 하면 CI 가 자동으로 한다 — `release.yml` 의 `deploy` job → 서버의 `gamenuri-auto-deploy` (`docs/runbooks/auto-deploy.md`). main 머지(`sha-`)는 배포하지 않는다.
- **이미지별 태그**: 인자 태그가 기본값이고, 이미지마다 `<이미지>_TAG` 로 따로 줄 수 있다. 변수는 `BACKEND_TAG` · `COLLECTOR_TAG` · `REFINER_TAG` · `AI_MONITOR_TAG` · `FRONTEND_TAG` · `KAFKA_CONNECT_TAG` · `OPS_TOOLS_TAG` · `CADVISOR_TAG` · `MONSTACHE_TAG`.
  ```bash
  TARGET_V2=1 ./deploy.sh 1.0.0                      # 9개 모두 1.0.0
  BACKEND_TAG=1.0.1 TARGET_V2=1 ./deploy.sh 1.0.0    # backend 만 1.0.1
  BACKEND_TAG=1.0.0 TARGET_V2=1 ./deploy.sh 1.0.0    # backend 만 되돌리기
  ```
  우선순위는 명령줄 → `.env` 의 `<이미지>_TAG` → 인자 태그. `deploy.sh` 가 시작할 때 이미지마다 쓸 태그를 출력한다. 버전 번호 붙이는 법: `docs/runbooks/release-tags.md`
  (`docker stack` 은 `${A:-${B}}` 같은 중첩 기본값을 못 읽어서 `deploy.sh` 가 변수를 채운다. 그래서 Swarm 은 반드시 `deploy.sh` 로 배포한다)
- 수집 일정(4번)은 **켜져 있는 환경 한 곳**에 설치한다 (12/16 결정). 환경을 바꿀 때는 옛 환경 백업 → 새 환경 `restore.sh --live` → 새 환경 수집 일정 순서로 옮긴다 (`infra/backup/README.md` 8.9).

## 7. 운영 명령

```bash
docker stack services gamenuri                     # 전체 상태 (REPLICAS 가 n/n 인지)
docker service ps gamenuri_price-svc --no-trunc    # 실패 이유 (서비스 이름은 *-svc 5개)
docker service logs -f --since 10m gamenuri_price-svc
docker service rollback gamenuri_price-svc         # 직전 버전으로 (그 도메인만)
curl -sI http://<app1 또는 app2>:8080/api/games/1/prices | grep -i x-api-service   # 이 URL 을 어느 서비스가 받았는지
./targets/run-job.sh swarm collector-danawa       # 수집기를 지금 한 번 실행 (cron 과 같은 방식)
./targets/run-job.sh swarm connect-apply          # 커넥터 설정 다시 적용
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

> 이 장은 12/09 옛 구성(노드 5대 · swarm-cronjob) 기준 기록이다. 지금 구성은 2~6장.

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
