# 겜누리 백업 전략 (계획안)

> 담당: 한예찬 (DevOps · 백업) · 작성 2026-12-14 · **상태: 계획안 — 팀 확인 후 확정하고 `docs/decisions.md` 에 한 줄 남긴다**
>
> 지금 있는 것: `backup` 서비스(매일 03:00 KST, 호스트 cron → `run-job.sh`) 가 MariaDB·MongoDB 를 **전체 덤프**하고 정제기 상태 · `SNAPSHOT_AT` · `SHA256SUMS` 와 함께 **7일** 보관 (Swarm: data3 로컬 `/srv/gamenuri/backup` → 호스트 rsync 로 backup VM)
> (`deploy/docker/backup.sh`, 이전 VM 판은 이 폴더의 `backup.sh`). 11/25~27 에 VM 환경에서 복구 시험을 했다 (MariaDB 10.5초, MongoDB 48.8초 —
> `docs/archive/workbook-vm/김준영/06-backup.md`).
>
> 이 문서는 그 위에 **① 컨테이너를 내리고 다시 띄워도 데이터가 남는 디렉터리 마운트, ② 데이터 성격별 RPO/RTO,
> ③ 전체·증분 / 온라인·오프라인 방식, ④ GFS 보관, ⑤ 외부(3-2-1) 사본, ⑥ 복구 검증, ⑦ 복구 전략(8장)**을 더하는 계획이다.

---

## 0. 지금 구성의 빈틈 (계획의 출발점)

| # | 빈틈 | 근거 | 위험 |
|---|---|---|---|
| G1 | 상태 데이터가 전부 **named volume** (`/var/lib/docker/volumes/gamenuri_*`) | `deploy/docker-stack.yml` 하단 `volumes:` 21개 | `docker stack rm` 뒤 `docker volume prune`, 또는 실수로 `docker volume rm` 한 번이면 DB 가 사라진다. 경로가 Docker 안쪽에 숨어 있어 호스트 단위 백업·디스크 분리가 어렵다 |
| G2 | 백업은 **하루 1번 전체 덤프뿐** (증분 없음) | `backup.sh` | 실수 삭제·오염 시 최대 24시간 손실 (사용자 찜·알림 포함) |
| G3 | MariaDB binlog 는 켜져 있으나 **보관 기간 설정 없음** | `mariadb-pr` command 에 `--log-bin` 만, `binlog_expire_logs_seconds` 없음 | 디스크가 계속 찬다. 반대로 증분 백업 재료가 있는데 쓰지 않고 있다 |
| G4 | Replica 에 `--log-slave-updates` 없음 | `mariadb-re` command | Replica 의 binlog 에는 복제된 변경이 안 남는다 → 증분은 **Primary 에서** 받아야 한다 |
| G5 | 백업 03:00 이 `collector-igdb`(03:00) 와 겹침 | stack cronjob 라벨 | 수집 쓰기와 덤프 읽기가 겹쳐 복제 지연·덤프 시간이 늘 수 있다 |
| G6 | **ES 백업 없음** | stack 에 snapshot 설정 없음 | `clickstream`(검색 로그) 은 Kafka(3일) → ES 로만 가므로 **ES 가 원본**이다. 잃으면 Kibana 실시간 검색어·분석 기록이 사라진다 |
| G7 | **두 PC 밖 사본 없음** | `docs/infra-status.md` 미해결 10번 | PC1·PC2 를 같이 잃으면(정전·도난·랜섬웨어) 복구 불가 |
| G8 | 운영 설정(swarm secret · Gitea · Harbor) 백업 계획 없음 | `setup-swarm.sh`, `devops/` | 값이 git 에 없으므로 서버를 잃으면 다시 만들 근거가 없다 |
| G9 | 복구 시험이 **VM 때 한 번뿐** | 06-backup.md | 컨테이너 환경에서 복구된다는 근거가 없다 |

---

## 0.5 범위 — 전부 하지 않는다, 필요한 것만

아래 2~8장은 **고를 수 있는 선택지 전체**다. 실제로 하는 것은 이 표의 **필수**뿐이고, 선택은 시간이 남거나 위험이 커질 때 한다.
기준: ① 그 일이 없으면 **실제로 데이터를 잃는 경로**가 있는가, ② 비용(작업 · 운영 부담)이 작은가.

| 구분 | 항목 | 막는 빈틈 | 왜 이 등급인가 |
|---|---|---|---|
| **필수** | 상태 서비스 **디렉터리(바인드) 마운트** `/DATA/<서비스>` (3장) — **node0 12/16 (3.6)**, Swarm 은 나중 | G1 | 명령 한 줄 실수로 DB 가 통째로 사라지는 경로를 없앰. 볼륨 정의만 바꾸면 됨 |
| **필수** | ~~MariaDB **binlog 보관 기간** 설정~~ **12/16** (3.6 · 4.3 첫 줄) | G3 | 안 하면 디스크가 언젠가 찬다. 설정 한 줄 |
| **필수** | ~~백업 시각 **03:00 → 01:30**~~ **완료 12/15** (4.6) | G5 | 라벨 한 줄 |
| **필수** | **GFS 단순형**: 일 7 + 주 4 (하드링크) (5장) | 오래된 시점 없음 | `backup.sh` 몇 줄. 7일 넘게 지나 발견한 오염도 되돌릴 수 있음 |
| **필수** | **외부 USB 주 1회** + 암호화 (6장 ③-a) | G7 | 이미 미해결 10번으로 남아 있는 숙제. 두 PC 동시 손실 대비가 이것뿐 |
| **필수** | 컨테이너 환경 **복구 시험 1회 (수동)** + RTO 실측 (7장 마지막 줄) | G9 | 복구된다는 근거가 VM 때 것뿐 |
| **필수** | **복구 전략**: 판단 흐름 · 복구 순서 · Kafka 재처리 · 확인 체크리스트 · 준비물 (8장) + Runbook | – | 사고 당일에 처음 생각하면 RTO 가 몇 배가 된다. 문서 작업이라 비용이 작다 |
| 선택 | binlog 연속 수집 → 시점 복구(PITR) (증분) | G2 | 사용자 데이터 RPO 24h → 5분. 지금 사용자 수가 적어 하루 손실도 감당 가능하면 보류. **증분 학습·시연 가치는 큼** |
| 선택 | ES 스냅샷 (`clickstream`) | G6 | 검색 로그를 잃어도 서비스는 정상. 분석 · Kibana 기록이 중요해지면 |
| 선택 | 자동 주간 복구 시험 작업, 추가 경보 | – | 수동 1회로 근거는 생김. 운영이 길어지면 |
| **필수** | **Gitea dump · Harbor DB + secretkey · 설정** 매일 (4.5장) | G8 | 이슈·PR·Actions Secrets · robot 계정은 거기에만 있다. 파일이 작아 비용이 거의 없다 |
| 선택 | Harbor 이미지(릴리스 태그) 백업, Gitea push mirror, 설정 볼륨 콜드 백업 | G8 | 이미지는 재빌드 가능, 코드는 각 PC 에 있음. 업그레이드 직전 · 릴리스 때 |
| 안 함 | 클라우드 사본, DB 물리 콜드 사본, 월(Grandfather) 세대, 차등 백업 | – | 데이터가 작고 기간이 짧아 얻는 것이 비용보다 작음 |
| 안 함 | Kafka · Prometheus · Loki · Valkey · ES 검색 인덱스 백업 | – | 복제 · 재생성 · 손실 허용 (1장) |

> 전략으로서의 결론: **온라인 · 전체 덤프(논리) 를 기본**으로 하고, 증분(binlog · ES 스냅샷) 은 필요해질 때 붙이는 **선택**으로 둔다.
> 데이터가 작아(MariaDB 11MB · 10초) 전체 백업만으로도 부담이 없고, 손실 허용(RPO 24h) 을 줄일 이유가 생길 때 증분을 켠다.
> 이 경우 2.2 의 MariaDB "실수 삭제" RPO 는 **5분 → 24시간**이 된다 (선택 항목을 켜면 5분).

---

## 1. 데이터 분류 — "무엇을, 얼마나 지켜야 하나"

데이터 흐름(`수집 → Kafka → 정제 → Kafka → Connect → 저장`) 에서 **어디가 원본이고 어디가 다시 만들 수 있는 사본인지**로 나눈다.
다시 만들 수 있으면 백업 대신 **재생성 경로**를 지킨다.

| 등급 | 데이터 | 저장 위치 | 누가 쓰나 | 다시 만들 수 있나 | 등급 이유 |
|---|---|---|---|---|---|
| **T0 사용자 원본** | `users` · 찜 · 알림 설정 · 알림 기록 등 사용자 테이블 | MariaDB `gamenuri` | Backend(사용자가 직접) | **불가** | 사용자가 만든 데이터. 잃으면 되돌릴 방법이 없다 |
| **T1 누적 이력** | `price_history`, `review_summary`(AI 결과), `game_store_ids` · 별칭 | MariaDB | Connect · AI 배치 | 부분 가능 | 과거 가격은 다시 수집 못 함(ITAD history 주 1회로 일부만), AI 요약은 비용 |
| **T1 누적 원문** | `reviews` (45만+ 건) | MongoDB `gamenuri_raw` | Connect | 어려움 | 재수집 시간·API 한도 비용이 큼 |
| **T1 행동 로그** | `clickstream` 인덱스, Kibana 저장 객체 | Elasticsearch | Backend → Kafka → ES | **불가**(Kafka 3일 지나면) | ES 가 유일한 원본 |
| **T2 재생성 가능** | `raw_*`(TTL 14일), `games`, `unmatched`, `game_aliases` | MongoDB | Connect | 가능 | Kafka `raw.*` 7일 보관 + 수집기 재실행 |
| **T2 재생성 가능** | ES `games` · `reviews` · `game_aliases` | ES | Monstache | 가능 | Monstache direct-read 로 MongoDB 에서 다시 색인 |
| **T2 버퍼** | Kafka 토픽 | kafka1~3 | 전체 | – | 복제 3, `raw.*` 7일 · `refined.*` 3일. **백업 대상이 아니라 "재처리 수단"** |
| **T3 캐시** | Valkey (세션 · 캐시 · 실시간 검색어) | Valkey | Backend | 잃어도 됨 | 세션은 재로그인, 캐시는 다시 채워짐. AOF 로 재시작 시만 보존 |
| **T3 관측** | Prometheus TSDB · Loki · alloy 위치 | ops | 모니터링 | 잃어도 됨 | 과거 지표. 대시보드·경보 규칙은 git(`deploy/config`) 에 있다 |
| **C 운영 설정** | swarm secret 값, `.env`, Gitea(저장소·이슈), Harbor DB, Grafana DB, Portainer, ai-monitor 상태, `collector-state` | 각 노드 · devops | 사람 · 서비스 | 일부 | git 에 없는 값. 잃으면 "다시 세우는 법"을 잃는다 |

---

## 2. RPO / RTO — 서비스 특성과 수집 주기에 맞춰

### 2.1 근거가 되는 주기 (stack cronjob 라벨, KST)

| 시각 | 작업 | 쓰는 곳 |
|---|---|---|
| 매시 :20 | `collector-steam-players` | Kafka → MariaDB |
| 매시 :50 | `backend-alerts` (가격 알림 메일) | MariaDB 알림 기록 |
| 00·06·12·18시 :05 / :30 | `collector-itad-price` / `collector-danawa` | 가격 → MariaDB `price_history` |
| 매일 03:00 / 04:00 / 04:30 / 05:00 | igdb / steam-details / review-summary / steam-reviews | 게임 · 리뷰 → MariaDB · MongoDB |
| 일 02:00 | `collector-itad-history` | 가격 이력 |
| 상시 | 사용자 요청 | MariaDB 사용자 테이블, clickstream |

**가장 조용한 구간 = 매일 01:00 ~ 02:00** (00시 가격 수집이 끝났고, 일요일 02:00 · 매일 03:00 수집 전).

### 2.2 목표값

RPO = 잃어도 되는 최대 시간, RTO = 복구에 걸려도 되는 최대 시간(장애 인지 → 판단 → 복구 → 확인 포함).

| 등급 / 데이터 | 장애 유형 | **RPO** | **RTO** | 어떻게 달성하나 |
|---|---|---|---|---|
| T0·T1 MariaDB | 컨테이너·노드 1대 | **0** | 5분 | 디렉터리 마운트(재시작해도 그대로) + Replica |
| T0·T1 MariaDB | 실수 삭제 · 오염(복제로 같이 퍼짐) | **5분** | **1시간** | 일일 전체 덤프 + **binlog 연속 수집(증분)** → 시점 복구(PITR) |
| MongoDB `reviews` 등 | 노드 1대 | 0 | 자동(선출 수초) | rs0 3대 |
| MongoDB `reviews` 등 | 실수 삭제 · 오염 | **24시간** | **2시간** | 일일 덤프. 리뷰는 하루 1번(05:00) 들어오므로 하루 = 수집 1회분, 그마저 Kafka `raw.steam` 7일 안이면 재적재 가능 |
| ES `clickstream` | ES 디스크 손상 · 인덱스 삭제 | **24시간** | 4시간 | ES 스냅샷(증분) 매일 |
| ES 검색 인덱스 | 〃 | 0 (원본은 Mongo) | 2시간 | 스냅샷 대신 Monstache 재색인 (시간 측정 필요) |
| Kafka | 브로커 1대 | 0 | 자동 | 복제 3 · min.insync 2 |
| Valkey | 재시작 | 1초 | 1분 | AOF(everysec) + 디렉터리 마운트. 백업 안 함 |
| C 운영 설정 | devops VM 손상 | 24시간 (코드 0) | 2시간 (Harbor) · 4시간 (전체) | Gitea dump · Harbor DB + 키 매일, secret 값은 변경 시 오프라인 사본 (4.5장) |
| **전체** | **PC2 전체 손실** | T0 5분 · 나머지 24시간 | **4시간** | backup VM(PC1) 의 덤프 + binlog 로 새 노드에 복구 |
| **전체** | **PC1·PC2 모두 손실** | **7일** | **1일** | 외부(오프라인 USB · 클라우드) 주간 사본 |

> 목표값의 근거: 사용자 데이터(T0) 는 사용자가 하루 종일 바꾸므로 "하루 손실"은 받아들일 수 없어 binlog 로 분 단위까지 줄인다.
> 가격·리뷰는 수집 주기(6시간 · 24시간)보다 촘촘히 백업해도 얻는 게 적고, Kafka 보관(7일) 이 재처리 여지를 준다.
> RTO 는 11/27 측정값(복구 작업 10초 · 49초) 에 **판단·확인 시간**을 더해 잡았다 → 컨테이너 환경에서 6장 리허설로 다시 잰다.
> **컨테이너 환경 실측 (2026-12-14 node0 Compose, `deploy/restore.sh`):** MariaDB 14초 · MongoDB 83초 (971,774건 실패 0) — 목표 RTO 안. 절차 · 기준 건수는 `docs/runbooks/backup-restore.md`.

---

## 3. 디렉터리 마운트 — 컨테이너를 지우고 다시 띄워도 남게

### 3.1 지금 vs 바꿀 것

| | named volume (지금) | **바인드(디렉터리) 마운트 (바꿀 것)** |
|---|---|---|
| 실제 위치 | `/var/lib/docker/volumes/gamenuri_mariadb-pr-data/_data` | `/DATA/mariadb-pr` (내가 정한 경로) |
| 컨테이너 삭제·재생성 (`service update --force`, 이미지 교체) | 남음 | 남음 |
| `docker stack rm` + `docker volume prune` | **사라짐** | **남음** (Docker 가 관리하지 않는 폴더) |
| 별도 디스크에 두기 | Docker 루트 전체를 옮겨야 함 | `/DATA` 만 별도 디스크(LV) 로 마운트 |
| 호스트에서 백업(오프라인 tar · LVM 스냅샷) | 경로가 숨어 있음 | 경로가 고정이라 스크립트로 다루기 쉬움 |
| 주의 | – | 폴더를 미리 만들고 **소유자(UID)** 를 맞춰야 한다. 노드 고정(placement) 필수 — 이미 되어 있음 |

### 3.2 방식 — stack 파일 수정을 최소로

서비스 쪽 `volumes: [mariadb-pr-data:/var/lib/mysql]` 는 그대로 두고, 맨 아래 볼륨 **정의만** "호스트 폴더에 묶인 볼륨"으로 바꾼다.
(`docker volume rm` 을 해도 local 드라이버의 bind 는 폴더 내용을 지우지 않는다.)

```yaml
volumes:
  mariadb-pr-data:
    driver: local
    driver_opts: { type: none, o: bind, device: /DATA/mariadb-pr }
```

### 3.3 노드별 경로와 소유자

| 노드 | 경로 | 컨테이너 경로 | 소유자(UID:GID) |
|---|---|---|---|
| data1 | `/DATA/mariadb-pr` · `/DATA/mongodb-pr` · `/DATA/valkey` · `/DATA/kafka1` | `/var/lib/mysql` · `/data/db` · `/data` · `/var/lib/kafka/data` | 999:999 · 999:999 · 999:1000 · 1000:1000 ⚠ 이미지별 확인 |
| data2 | `/DATA/mariadb-re` · `/DATA/mongo-se1` · `/DATA/kafka2` | 〃 | 〃 |
| app2 | `/DATA/kafka3` · `/DATA/mongo-se2` · `/DATA/collector-state` | 〃 · `/state` | 〃 · 서비스 실행 UID |
| app1 | `/DATA/kafka4` | `/var/lib/kafka/data` | 1000:1000 |
| ops | `/DATA/es` · `/DATA/prometheus` · `/DATA/grafana` · `/DATA/loki` · `/DATA/alertmanager` · `/DATA/ai-monitor` · `/DATA/portainer` · `/DATA/pushgateway` · `/DATA/kafka5` | 각 서비스 | 1000:0 · 65534 · 472 · 10001 · 65534 · … |
| 모든 노드 | (그대로 named volume) `alloy-data` | 로그 읽은 위치 — 잃어도 됨 | – |
| devops | `/DATA/gitea` · `/DATA/gitea-db` · `/data/harbor`(기존) | | |

> ⚠ UID 는 이미지마다 다르다. 적용 전에 `docker run --rm --entrypoint id <이미지>` 로 각각 확인해 표를 채운다.
> `/DATA` 는 루트 디스크와 다른 디스크(또는 LV) 로 두는 것을 권장 — 로그·이미지가 루트를 채워도 DB 가 멈추지 않는다.

### 3.4 옮기는 순서 (서비스별, **복제본부터** 연습)

1. `mongo-se2` → `mariadb-re` → `kafka3` 처럼 **복제가 있는 쪽 사본**부터 한 개씩: `docker service scale <svc>=0` → `rsync -aHAX /var/lib/docker/volumes/gamenuri_<vol>/_data/ /DATA/<dir>/` → 볼륨 정의 교체 후 `deploy.sh` → 복제 상태 확인.
2. 문제없으면 원본(`mariadb-pr` 등) 을 **조용한 시간(01~02시)** 에 같은 방법으로.
3. 옛 named volume 은 1주일 보관 후 삭제 (삭제는 사람이 확인하고 실행).

### 3.5 "남아 있다" 증명 시험 (발표용 시연으로도 사용)

```bash
# ① 표식 행 쓰기 → ② 컨테이너 강제 재생성 → ③ 서비스 삭제 후 재배포 → ④ 볼륨까지 지우고 재배포 → 표식이 남아 있나
docker service update --force gamenuri_mariadb-re           # ② 
docker service rm gamenuri_mariadb-re && ./deploy.sh <sha>   # ③ (시험 스택에서)
ls -l /DATA/mariadb-re                                       # 폴더·파일 시각 그대로
```

> ③④ 는 **시험 스택**(`deploy/local/`) 에서 먼저 한다. 운영에서는 ② 까지만.

### 3.6 node0(Compose) 에 적용 (12/16)

node0 은 노드가 하나라 `/DATA/<이름>` 한 곳에 둔다 (`deploy/targets/render.py` `COMPOSE_BIND`). Swarm 은 아래 3.7.

| 옮기는 볼륨 | 폴더 | 이유 |
|---|---|---|
| `mariadb-pr-data` · `mariadb-re-data` | `/DATA/mariadb-pr` · `/DATA/mariadb-re` | 사용자 · 가격 데이터 원본 |
| `mongodb-pr-data` · `mongo-se1-data` · `mongo-se2-data` | `/DATA/mongodb-pr` · `/DATA/mongo-se1` · `/DATA/mongo-se2` | 원본 JSON · 리뷰 |
| `refiner-state` · `collector-state` | `/DATA/refiner-state` · `/DATA/collector-state` | 정제기 지난 가격 · 대응표, 수집기 진행 위치 (잃으면 중복 · 누락) |
| 안 옮김 | Kafka · ES · 모니터링 · Valkey | 복제 · 재생성 · 손실 허용 (1장). ES `clickstream` 은 선택(G6) |

- 새 볼륨 이름은 `gamenuri-compose_<볼륨>-bind` — 옛 named volume 과 이름이 달라 **옛 것은 그대로 남는다**(되돌리기용). 1주일 뒤 사람이 지운다.
  - **12/16 적용** → 옛 볼륨 지우는 날 **12/23 이후**: `gamenuri-compose_{mariadb-pr-data,mariadb-re-data,mongodb-pr-data,mongo-se1-data,mongo-se2-data,refiner-state,collector-state}` (그때까지 compose 가 `left untouched` 경고를 낸다)
- 같은 날 MariaDB 에 `--binlog-expire-logs-seconds=691200`(8일, 4.3 · G3) 를 넣었다 — 어차피 재시작하므로 한 번에.

```bash
cd ~/game-nuri && git pull && . .venv/bin/activate && python deploy/targets/render.py compose
sudo bash infra/backup/node0-backup.sh                 # 바꾸기 직전 백업
sudo bash infra/backup/node0-bind-migrate.sh           # 계획만 (크기 · 폴더 · 디스크)
sudo bash infra/backup/node0-bind-migrate.sh --apply   # 멈춤 → rsync -aHAX → up -d --no-deps (그 6개 서비스만)
```
확인:
```bash
cd ~/game-nuri/deploy && C="sudo docker compose -p gamenuri-compose --env-file .env.compose -f targets/compose.generated.yml"
$C ps mariadb-pr mariadb-re mongodb-pr mongo-se1 mongo-se2 refiner          # 모두 running (healthy)
sudo docker inspect -f '{{.Name}} {{range .Mounts}}{{.Source}} {{end}}' $($C ps -q mariadb-pr mongodb-pr refiner)
sudo bash -c '. lib/stack-exec.sh; COMPOSE=1 V=.secrets-compose; mdb -e "SELECT @@binlog_expire_logs_seconds"'
curl -sk https://gamenuri.store/api/health                                     # 모두 ok
```
되돌리기: `git checkout <이전 커밋> -- deploy/targets/render.py` → render → `up -d --no-deps <6개>` (옛 볼륨으로 돌아간다. 그사이 쓴 데이터는 /DATA 에만 있다).

### 3.7 Swarm — 처음부터 바인드로 (12/16 준비, 구축 전)

Swarm 은 아직 구축 전이라 **옮길 데이터가 없다** → 첫 배포부터 `/DATA` 바인드로 시작한다 (`render.py` `SWARM_BIND`).

| 노드 | 폴더 | 서비스 |
|---|---|---|
| data1 | `/DATA/mariadb-pr` · `/DATA/mongodb-pr` | Primary 둘 |
| data2 | `/DATA/mongo-se1` | Mongo 사본 |
| data3 | `/DATA/mariadb-re` · `/DATA/mongo-se2` · `/DATA/refiner-state` | 사본 둘 · 정제기 (backup 과 같은 노드) |

- 폴더는 첫 배포 전에 manager 에서 `./deploy/targets/prepare-data-dirs.sh swarm` (노드마다 ssh + root 컨테이너로 만든다 — 노드 sudo 불필요). 노드는 `PIN` 표에서 자동으로 정해진다.
- 소유자: MariaDB · Mongo 는 이미지가 root 로 시작하며 스스로 맞춘다. refiner 는 `app` 계정으로 돌아 미리 맞춘다 (스크립트 `APP_OWNER`).
- **collector-state 는 Swarm 에서 named volume 그대로**: 수집기가 app1 · app2 중 아무 데서나 떠 상태가 노드마다 따로 생긴다 — `/DATA` 로 옮겨도 안 풀리는 별개 문제 (수집기를 한 노드에 고정하거나 상태를 DB 로 옮겨야 함).
  **12/17 확인 · 현행 유지:** app1 에는 상태 파일(게임 1,000개), app2 에는 빈 볼륨. 상태가 없는 노드에서 돌면 게임당 최신 500건을 다시 받고
  MongoDB `reviews` 가 `recommendationid` 로 중복을 거른다 (시간 · API 호출만 더 든다). 백업에는 넣지 않는다. DB 를 되돌릴 때는 8.9 를 따른다.
- Kafka · ES · 모니터링은 node0 과 같은 이유로 named volume (3.6 표).

---

## 4. 백업 방식 — 전체·증분 / 온라인·오프라인 / 논리·물리

### 4.1 한눈에

| 대상 | 방식 | 전체/증분 | 온라인/오프라인 | 주기 (KST) | 어디서 읽나 | 저장 |
|---|---|---|---|---|---|---|
| MariaDB | `mariadb-dump --single-transaction` (논리) | **전체** | **온라인** (잠금 없음) | 매일 **01:30** | `mariadb-re` (Replica) | `/BACKUP/daily/…/mariadb.sql.gz` |
| MariaDB | `mariadb-binlog --read-from-remote-server --raw --stop-never` (binlog 연속 수집) | **증분** | 온라인 · 연속 | 상시 (5분 내 반영) | `mariadb-pr` (Primary, G4 때문) | `/BACKUP/binlog/` |
| MongoDB | `mongodump --readPreference=secondary --gzip` (논리) | 전체 (`raw_*` 제외) | 온라인 | 매일 01:40 | secondary | `/BACKUP/daily/…/mongo.archive.gz` |
| MongoDB | 위와 같고 `raw_*` 포함 | 전체 | 온라인 | 주 1회 (일 01:40) | secondary | weekly |
| Elasticsearch | Snapshot API + SLM 정책 (`fs` 저장소) | **증분** (바뀐 세그먼트만 복사) | 온라인 | 매일 01:00 | ES | `/BACKUP/es-snapshots/` (NFS) |
| Gitea · Harbor | `gitea dump` · `pg_dump` · 키 tar (4.5장) | 전체 | 온라인 | 매일 01:50 · 01:55 | devops | `/BACKUP/devops/daily/…` |
| 설정 볼륨 (Grafana · Portainer · ai-monitor · collector-state) · Harbor(업그레이드 직전) | 서비스 정지 → `tar` → 재시작 | 전체 | **오프라인 (콜드)** | 월 1회 + 업그레이드 직전 | 각 노드 `/DATA/…` | `/BACKUP/cold/YYYY-MM/` |
| DB 물리 사본 (선택) | `docker service scale mariadb-re=0` → `/DATA/mariadb-re` tar → 재시작 | 전체 | 오프라인 (Replica만 정지, 서비스는 계속) | 분기 1회 · 큰 변경 직전 | `mariadb-re` | cold |
| swarm secret 값 · `.env` | 사람이 암호화 파일로 | 전체 | 오프라인 (USB 보관) | **값이 바뀔 때마다** | manager | 외부 USB 만 (NFS 에 두지 않음) |
| Kafka · Prometheus · Loki · Valkey · ES 검색 인덱스 | **백업 안 함** | – | – | – | – | 복제 · 재생성 · 손실 허용 (1장) |

### 4.2 왜 이렇게 나눴나

- **온라인(핫) 이 기본**: 서비스를 멈추지 않는다. MariaDB 는 `--single-transaction`(InnoDB 일관 스냅샷), Mongo 는 secondary, ES 는 스냅샷 API — 모두 서비스 중에 일관된 사본을 만든다. 그리고 **원본(Primary) 대신 복제본에서 읽어** 사용자 요청에 부담을 주지 않는다.
- **오프라인(콜드) 은 "파일 그대로" 가 필요한 곳만**: 앱이 파일을 열어 둔 채 복사하면 깨질 수 있는 SQLite 계열(Grafana · Portainer · ai-monitor) 은 잠깐 세우고 복사한다. Harbor 는 내리면 노드가 이미지를 못 받으므로 평소엔 온라인(`pg_dump`), 업그레이드 직전에만 콜드. DB 물리 사본은 Replica 만 세우므로 서비스는 계속된다.
- **증분은 "바뀐 것만, 자주"**: 데이터가 작아(MariaDB 11MB) 전체 덤프 자체는 10초면 끝나지만 **하루 1번**이라 RPO 가 24시간이다. binlog 를 계속 받아 두면 "마지막 전체 덤프 + 그 뒤 binlog" 로 **원하는 시각까지** 되돌릴 수 있다(PITR). ES 스냅샷은 원래 증분이라 매일 찍어도 공간이 적게 든다.
- **차등(differential) 은 쓰지 않는다**: 전체가 작아 "주간 전체 + 일일 차등" 으로 얻는 이득이 없고, binlog(증분) 이 더 촘촘하다.
- 백업 시각을 **03:00 → 01:00~01:50** 으로 옮긴다 (G5, 2.1 의 조용한 구간).

### 4.3 MariaDB 에 필요한 설정 (Primary)

| 설정 | 값 | 이유 |
|---|---|---|
| `binlog_expire_logs_seconds` | 691200 (8일) | 무한 증가 막기 (G3). 백업 서버에도 사본이 있으므로 8일이면 충분 |
| `binlog_format` | ROW (이미) | 행 단위 재생 |
| 백업 계정 권한 | `REPLICATION SLAVE`, `REPLICATION CLIENT` 추가 | binlog 원격 수집에 필요 |
| 덤프 옵션 | `--master-data=2` 대신 Replica 에서 `--dump-slave=2` | 덤프 파일에 "이 덤프가 Primary binlog 어디까지인지" 위치를 남겨 PITR 시작점으로 씀 |

---

## 4.5 사내 도구 — Gitea · Harbor (devops VM, swarm 밖)

서비스 데이터는 아니지만, **이 둘이 없으면 배포 · 롤백 · 복구를 못 한다**. Gitea 가 죽으면 CI/CD 가 멈추고, Harbor 가 죽으면 swarm 노드가 이미지를 못 받아 **장애 때 task 를 다른 노드로 옮기지도 못한다**(노드는 Docker Hub 에 직접 나가지 않음 — `devops/README.md`).
devops VM 은 swarm 밖이라 `backup` 서비스가 닿지 않는다 → **devops VM 의 cron(systemd timer)** 이 backup VM NFS(`/BACKUP/devops/`) 로 보낸다.

### 무엇이 어디에 있나 · 백업할지

| 도구 | 데이터 | 위치 (`devops/docker-compose.yml`, `harbor.yml.example`) | 다시 만들 수 있나 | 백업 |
|---|---|---|---|---|
| Gitea | git 저장소 | `gitea-data` → `/data/git/repositories` | 팀원 PC 에 clone 이 있음 (단, 모든 브랜치가 있다는 보장은 없음) | **함** |
| Gitea | **이슈 · PR · 리뷰 · 사용자 · 브랜치 보호 · Actions Secrets**(`HARBOR_PASSWORD` · `DEPLOY_SSH_KEY`) | Postgres `gitea-db` | **불가** — Gitea 에만 있음 | **함** |
| Gitea | `app.ini` 의 `SECRET_KEY` · `INTERNAL_TOKEN` | `gitea-data` → `/data/gitea/conf/app.ini` | 불가 | **함** — 없으면 DB 안의 Actions Secrets 를 복호화 못 한다 |
| Gitea | Actions 로그 · 아티팩트, runner 등록 정보 | `gitea-data`, `runner-data` | 가능 (runner 는 토큰으로 재등록) | 안 함 |
| Harbor | **DB** (프로젝트 · robot 계정 · 사용자 · 보관/불변 정책 · 프록시 엔드포인트 · 스캔 결과) | `/data/harbor/database` (Postgres `registry`) | `setup-projects.sh` 로 일부만. robot 계정은 새로 만들면 **비밀번호가 바뀌어** Gitea Secrets · 노드 로그인까지 다 고쳐야 함 | **함** |
| Harbor | `secretkey` · `harbor.yml` · 인증서 | `/data/harbor/secret`, `/opt/harbor/harbor/harbor.yml`, `/opt/harbor/cert/` | 불가 | **함** — DB 에 저장된 자격증명을 이 키로 암호화한다. **DB 만 백업하면 복구해도 못 쓴다** |
| Harbor | 이미지 `gamenuri/*` | `/data/harbor/registry` | git sha 로 CI 재빌드 가능. 단 베이스 이미지 · 패키지가 그사이 바뀌어 **똑같은 이미지는 아님**, 시간도 듦 | **릴리스 태그만**(선택 아래 참고) |
| Harbor | 프록시 캐시 `dockerhub/*` · `gcr/*` | `/data/harbor/registry` | 가능 (다시 받으면 됨) | 안 함 |
| Harbor | Trivy DB · Redis · 로그 | `/data/harbor/trivy-adapter`, `redis` | 가능 | 안 함 |

### 방법

| 대상 | 방식 | 전체/증분 | 온라인/오프라인 | 주기 (KST) | 저장 |
|---|---|---|---|---|---|
| Gitea 전체 | `docker exec -u git devops-gitea-1 gitea dump --type tar.gz` (저장소 + DB SQL + `app.ini` + 첨부를 한 파일로) | 전체 | 온라인 | 매일 01:50 | `/BACKUP/devops/daily/…/gitea-dump.tar.gz` |
| Harbor DB | `docker exec harbor-db pg_dump -U postgres registry` | 전체 | 온라인 | 매일 01:55 | `…/harbor-db.sql.gz` |
| Harbor 키 · 설정 | `tar` (`/data/harbor/secret` · `/opt/harbor/harbor/harbor.yml` · `/opt/harbor/cert`) | 전체 | 온라인 (파일이 거의 안 바뀜) | 매일 같이 (수 KB) | `…/harbor-config.tar.gz` — **비밀이 들어 있으므로 외부로는 암호화해서만** |
| Harbor 이미지 (선택) | 릴리스 태그(`<이미지>/X.Y.Z`) 와 **지금 배포 중인 sha** 만 `docker save` | 전체 | 온라인 | 릴리스할 때 · 주 1회 | `/BACKUP/devops/images/` — 강사 PC 시연 USB 묶음과 같은 파일 |
| Harbor 이미지 (대안) | `/data/harbor/registry` 를 `rsync` | **증분** (blob 은 내용 주소라 한 번 쓰면 안 바뀜 → 새 blob 만 복사) | 온라인 (GC 실행 중에는 피함) | 주 1회 | 용량이 크면 이미지 선별 대신 |

- **Gitea 코드의 추가 사본**: GitHub private 저장소로 **푸시 미러** (아래 "Gitea → GitHub 푸시 미러"). 코드 RPO ≈ 0, 3-2-1 의 "밖" 역할. 이슈 · PR 은 따라가지 않으므로 dump 를 대신하지 않는다.
- Harbor 공식 문서는 `docker compose down` 뒤 `/data/harbor` 전체를 복사하는 **콜드 백업**을 권하지만, 내려 있는 동안 노드가 이미지를 못 받는다. 그래서 평소에는 위의 온라인 방식, **Harbor 버전 업그레이드 직전에만 콜드 백업**을 한다.
- Gitea 의 named volume 도 3장처럼 `/DATA/gitea` · `/DATA/gitea-db` 로 바인드 마운트한다.

### RPO / RTO

| 대상 | RPO | RTO | 근거 |
|---|---|---|---|
| Gitea 코드 | 0 (팀원 PC · mirror) | 1시간 | 저장소는 어디서든 다시 push 가능 |
| Gitea 이슈 · PR · Secrets | 24시간 | 2시간 | 하루에 바뀌는 양이 적음 · 리뷰 기록은 발표 근거 |
| Harbor DB · 키 | 24시간 | 2시간 | robot 계정이 그대로여야 Gitea · 노드 설정을 안 고친다 |
| Harbor 이미지 | 릴리스 태그는 0 · 나머지는 재빌드 | 재빌드 시 이미지당 수 분 | 롤백 대상 이미지는 있어야 함 |

### 복구 순서 — **Harbor 먼저, Gitea 다음**

1. **Harbor**: 같은 버전 offline installer + 백업한 `harbor.yml` · 인증서 → `install.sh` → 멈춤 → `secretkey` 되돌림 → DB 복원 → (이미지 tar 가 있으면 `docker load` + push) → 시작. 노드 `docker login` 이 그대로 되는지 확인.
   - 백업이 아예 없으면: 새로 설치 → `setup-projects.sh` → robot 계정 새로 만듦 → **Gitea Secrets `HARBOR_PASSWORD` 와 노드 로그인 갱신** → CI 로 현재 sha 재빌드.
   - 급할 때 임시 우회: 노드가 Docker Hub 에서 직접 받게 `HUB=docker.io` 로 배포 (우리 이미지는 직접 빌드해 `docker load`).
2. **Gitea**: compose 로 빈 Postgres · Gitea 기동 → 멈춤 → dump 안의 SQL 로 DB 복원 · `data/` · `app.ini` 되돌림 → 시작 → `gitea doctor check` → runner 토큰으로 runner 재등록 → 저장소 하나 push 해 CI 가 도는지 확인.
3. 이유: 서비스 복구(노드가 이미지 받기)에는 Harbor 만 필요하고, Gitea 는 "다음 배포" 부터 필요하다.

### Gitea → GitHub 푸시 미러 (선택 → **설정됨 12/15**)

> 설정됨: GitHub `HahnKa/gamenuri-mirror` (Private), push 할 때 + 1시간마다, 토큰 만료 **2027-01-14**. 기록: `docs/workbook/한예찬/WORKBOOK-gitea-구축.md` 14장.


Gitea 기능(저장소 **설정 → 저장소 → 미러 설정 → 푸시 미러**). Gitea 가 `git push --mirror` 로 **모든 브랜치 · 태그**를 GitHub 에 복사한다.

**무엇이 가나**

| 항목 | 미러로 가나 | 대신 지키는 것 |
|---|---|---|
| 브랜치 · 태그 · 커밋 | 감 | – |
| 이슈 · PR · 리뷰 · 라벨 | **안 감** | `gitea dump` |
| Actions Secrets · 브랜치 보호 · 사용자 | **안 감** | `gitea dump` |
| 위키 · 릴리스 첨부 | 안 감 | `gitea dump` |

**설정 (처음 한 번, 계정 권한이 있는 사람이 웹에서)**

1. GitHub 에 **Private · 빈 저장소**를 만든다 (README · .gitignore 를 넣으면 첫 미러가 충돌).
   **Settings → Actions → General → Disable actions** — 저장소의 `.github/workflows/ci.yml` 이 미러 push 때마다 GitHub 에서 돌지 않게 한다. 우리 CI 는 Gitea(`.gitea/workflows`) 에서 돈다.
2. GitHub **fine-grained 토큰**: 이 저장소 하나만 · `Contents: Read and write` · **`Workflows: Read and write`** (없으면 `.github/workflows/` 가 든 push 를 GitHub 가 거부해 미러가 실패).
   만료는 최대 1년 — **만료일을 팀 일정에 적는다** (만료되면 미러가 조용히 실패).
3. Gitea 푸시 미러 추가: 주소 `https://github.com/<계정>/<저장소>.git`, 사용자 = GitHub 아이디, 비밀번호 = 토큰.
4. **주기**
   - **"커밋이 푸시되면 동기화" 켬** — 본체. push 즉시 복사 → 코드 RPO ≈ 0.
   - **동기화 간격 `1h0m0s`** — 안전망. push 순간 GitHub 장애로 실패하면 다음 주기에 재시도하므로, 이 값이 "push 동기화가 실패했을 때의 최대 손실" 이다. 기본값 8시간은 길다. (서버 하한은 `app.ini` `[mirror] MIN_INTERVAL`, 기본 10분)
5. **"지금 동기화"** 후 두 쪽이 같은지 확인 (해시가 같으면 정상):
   ```bash
   git ls-remote --heads --tags https://git.gamenuri.internal:3000/gamenuri/docker-project.git
   git ls-remote --heads --tags https://github.com/<계정>/<저장소>.git
   ```
   평소에는 Gitea 미러 설정 화면의 **마지막 업데이트 시각 · 오류**를 주 1회 본다.

**주의**

- **미러는 백업이 아니다.** 잘못된 것도 그대로 복사한다 — Gitea 에서 브랜치를 지우거나 강제 push 하면 GitHub 에서도 곧바로 지워진다. 실수 되돌리기는 `gitea dump` 의 일 · 주 보관본(5장) 몫이다. (`main` 은 보호 브랜치라 강제 push 는 막혀 있다.)
- `--mirror` 는 GitHub 를 Gitea 와 똑같이 맞추므로 **GitHub 에만 있는 브랜치 · 커밋은 지워진다** → GitHub 저장소에 직접 push 하지 않는다 (읽기 전용 사본으로만 쓴다).

**미러로 복구하기**

| 상황 | 절차 |
|---|---|
| **B1. Gitea 는 살아 있고 저장소만 손상 · 삭제** | `git clone --mirror https://github.com/<계정>/<저장소>.git restore.git` → Gitea 에 같은 이름 빈 저장소 생성 → `git -C restore.git push --mirror https://git.gamenuri.internal:3000/gamenuri/docker-project.git` → 브랜치 보호 · Actions Secrets(`HARBOR_USER` · `HARBOR_PASSWORD` · `DEPLOY_SSH_KEY`) · 푸시 미러를 다시 설정 (dump 에서 되살리거나 수동) |
| **B2. devops VM 통째 손실** (dump + 미러 함께) | ① 위 "복구 순서" 2번대로 `gitea dump` 복원 → ② **Gitea 를 시작하기 전에 `app.ini` `[mirror]` 에 `ENABLED = false`** → ③ B1 의 clone/push 로 GitHub 의 최신 커밋을 Gitea 에 채움 → ④ `git ls-remote` 로 두 쪽이 같은지 확인 → ⑤ `ENABLED = true` 로 되돌리고 미러 재개 (토큰 만료 시 재등록) |
| **B3. Gitea 없이 급히 배포** | manager(app1) 에서 GitHub 미러를 clone → Harbor 에 이미지가 있으면 `deploy/deploy.sh <git-sha>`, Harbor 도 없으면 `deploy/docker/*` 로 직접 빌드해 `docker load` |

> ⚠ **B2 의 ② 를 빼먹으면 안 된다.** 복원된 Gitea 는 "어제 상태" 인데 미러 설정도 같이 살아나서, 그대로 켜면 **어제 상태를 GitHub 에 `--mirror` 로 덮어써 그 뒤의 최신 커밋을 지운다.**

| 잃은 것 | 무엇으로 |
|---|---|
| 코드 (브랜치 · 태그) | GitHub 미러 — 최신까지 |
| 이슈 · PR · 리뷰 · Secrets · 보호 규칙 | `gitea dump` — 최대 24시간 전 |
| 둘 다 | dump 복원 → **미러 끄기** → GitHub 로 최신화 → 미러 켜기 |

## 4.6 node0 매일 백업 · node0 밖 사본 (devops 가 당겨 감, 12/15 · **설치됨 12/15**)

> **설치 결과 (12/15 20:00):** node0 손 실행 `node0 backup ok` (MariaDB 20MB · MongoDB 374MB = **하루 약 393MB**) → devops 손 실행 `pull ok 2026-12-15 (379M)` 22초 · 체크섬 확인. node0 root crontab 등록, devops timer 다음 실행 12/16 02:01. 옛 이름 볼륨 `gamenuri-compose_backup-store` 의 12/15 백업은 호스트 폴더로 옮기고(체크섬 OK) 볼륨은 지움.

backup VM 이 생기기 전까지 node0(Single · Compose) 백업의 "밖" 사본은 **devops VM** 에 둔다 (node0 과 다른 물리 PC).

```
01:30  node0 root crontab → infra/backup/node0-backup.sh
         └ run-job.sh compose backup → /srv/gamenuri/backup/YYYY-MM-DD (7일) → 그룹 읽기 권한만 연다
02:00  devops gamenuri-backup-pull.timer → pull-node0.sh
         └ rsync (읽기 전용 rrsync) → /srv/backup/node0/YYYY-MM-DD → SHA256SUMS 확인 → 보관 정리
```

| 정한 것 | 이유 |
|---|---|
| **01:30** | 2.1 의 가장 조용한 구간. 03:00 은 `collector-igdb` 와 겹친다 (G5) |
| **devops 가 당겨 온다 (pull)** | 키는 devops 만 갖고, node0 쪽 계정은 `rrsync -ro` 로 백업 폴더 **읽기만** 된다. node0 이 털려도 devops 사본은 못 지운다 (랜섬웨어 대비) |
| **devops 디스크 부담 최소화** | 하루 약 393MB 를 한 번 (실측 22초). `IOSchedulingClass=idle` · `Nice=19` · `--bwlimit=20m` → CI 빌드 · Harbor 와 겹치면 그쪽이 먼저. 02:00 은 push 가 없고 Harbor 정리(목 06:00 · 07:00) 와도 안 겹친다 |
| **보관: 일 10개 + 일요일 것 28일** | GFS 의 일 · 주 (5장). node0 의 7일보다 길어야 지운 폴더를 다음 날 다시 받지 않는다. 약 14개 ≈ 5.5GB (devops `/` 여유 15GB, 76% → 약 85%). 빠듯하면 `KEEP_DAILY=7` (약 4.3GB) |
| **복사본 검증** | 받은 뒤 `SHA256SUMS` 로 원본과 같은지 확인. 오늘 폴더가 없거나 체크섬이 틀리면 service 실패 (`systemctl --failed`) |
| Windows PC 사본 | 하지 않음 (PC 는 꺼질 수 있고 node0 과 같은 PC 일 수 있다). 주간 외부 사본은 6장 |

### 설치 — node0 (root, 한 번)

```bash
timedatectl | grep 'Time zone'                      # Asia/Seoul 이어야 cron 01:30 = KST
sudo install -d -m 0750 /srv/gamenuri/backup
sudo touch /srv/gamenuri/backup/.backup-store       # 표식이 없으면 backup.sh 가 실패한다
# devops 가 접속할 읽기 전용 계정
sudo groupadd --system backup-pull
sudo useradd --system -g backup-pull -d /var/lib/backup-pull -m -s /bin/sh backup-pull
sudo install -d -m 0700 -o backup-pull -g backup-pull /var/lib/backup-pull/.ssh
#   아래 devops 3번에서 나온 공개키 한 줄을 <공개키> 자리에. from= 으로 devops 에서 온 접속만 받는다
echo 'restrict,from="192.168.0.240",command="/usr/bin/rrsync -ro /srv/gamenuri/backup" <공개키>' \
  | sudo tee /var/lib/backup-pull/.ssh/authorized_keys
sudo chown backup-pull:backup-pull /var/lib/backup-pull/.ssh/authorized_keys
sudo chmod 600 /var/lib/backup-pull/.ssh/authorized_keys
# backup-store 를 호스트 폴더로 (render.py 12/15). 옛 이름 볼륨이 남아 있으면 compose 가 멈춘다
cd ~/game-nuri && git pull && . .venv/bin/activate && python deploy/targets/render.py compose
sudo docker volume ls | grep backup-store           # 있으면 안을 확인한 뒤 사람이 지운다
# 손으로 한 번 → 되면 crontab
sudo ~/game-nuri/infra/backup/node0-backup.sh
sudo crontab -e
#   30 1 * * * /bin/bash /home/kevin/game-nuri/infra/backup/node0-backup.sh >> /var/log/gamenuri-backup.log 2>&1
#   (/bin/bash 를 붙여 실행 권한에 기대지 않는다 — #144 는 권한 없이 들어가 #147 로 고쳤다)
```
- 수집기 일정(`compose.generated.cron` 의 `collector-*` 8줄)도 같은 root crontab 에 넣는다 (8.9, 12/16 부터). backup 은 이 파일의 backup 줄 대신 위 한 줄.

### 설치 — devops (root, 한 번)

```bash
# 1) 받는 계정 · 폴더
sudo useradd --system -d /var/lib/gamenuri-backup -m -s /usr/sbin/nologin gamenuri-backup
sudo install -d -m 0750 -o gamenuri-backup -g gamenuri-backup /srv/backup/node0
# 2) node0 이름이 풀리는지. devops 에는 없었다 → /etc/hosts 에 한 줄 (12/15)
#    node0 · app1 은 같은 주소라 Swarm 을 켠 날은 app1 로 가서 접속이 실패한다 (받지 않을 뿐, 잘못 받지는 않음)
getent hosts node0 || echo '192.168.0.244 node0' | sudo tee -a /etc/hosts
# 3) 키 — 공개키를 node0 authorized_keys 에
sudo install -d -m 0700 -o gamenuri-backup -g gamenuri-backup /var/lib/gamenuri-backup/.ssh
sudo -u gamenuri-backup ssh-keygen -t ed25519 -N '' -C gamenuri-backup@devops -f /var/lib/gamenuri-backup/.ssh/id_ed25519
sudo cat /var/lib/gamenuri-backup/.ssh/id_ed25519.pub
# 4) 접속 확인 (호스트 키 등록) — 날짜 폴더 목록이 나오면 된다. 쓰기 · 다른 경로는 rrsync 가 막는다
sudo -u gamenuri-backup rsync -e 'ssh -o StrictHostKeyChecking=accept-new' backup-pull@node0:/
# 5) 설치 · 켜기
sudo install -m 0755 infra/backup/devops/pull-node0.sh /usr/local/bin/gamenuri-backup-pull
sudo cp infra/backup/devops/gamenuri-backup-pull.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now gamenuri-backup-pull.timer
sudo systemctl start gamenuri-backup-pull.service && journalctl -u gamenuri-backup-pull -n 20
systemctl list-timers gamenuri-backup-pull.timer
```

### 확인 · 복구에 쓰기
- 매일: `journalctl -u gamenuri-backup-pull -n 5` 에 `pull ok <날짜>`. node0 은 `/var/log/gamenuri-backup.log`.
- devops 의 받은 폴더는 `gamenuri-backup` 전용(0750)이라 `sudo ls /srv/backup/node0` 로 본다.
- 접속 확인: `sudo -u gamenuri-backup ssh backup-pull@node0 id` 는 `rrsync error: SSH_ORIGINAL_COMMAND does not run rsync` 로 **거절돼야 정상** (읽기 전용 rsync 만 됨).
- node0 을 잃었을 때: devops `/srv/backup/node0/<날짜>/` 를 새 노드로 복사 → `deploy/restore.sh --live` (`docs/runbooks/backup-restore.md`).

## 4.7 devops 매일 백업 (Gitea · Harbor) → node0 이 당겨 감 (12/16)

> **설치됨 12/16:** devops 손 실행 `devops backup ok` 52MB 4초 (gitea-dump 47MB · gitea-db 4MB · harbor-db 2.3MB · keys 12KB) → node0 손 실행 `pull ok 2026-12-16 (52M)` 4초. 두 timer 켬 (devops 01:50 · node0 02:30). node0 · devops 의 셸 접속은 rrsync 가 거절함을 확인.
> 첫 실행에서 고친 것: ① `zcat | grep -q` 가 pipefail 로 거짓 실패 → `grep -c` ② `harbor.yml` 은 `/opt/harbor/harbor/` 에 있었다.

> **Swarm 운영 중 (12/16 밤, 설치됨):** node0 을 내려 받는 곳을 **data3** 로 옮겼다. data3 손 실행 `pull ok 2026-12-16 (52M)`.
> 설치는 아래 "설치 — node0" 을 data3 에서 그대로 한다 (유닛 · 스크립트 같음, 두 파일만 `scp`). 다른 점: devops 의 `authorized_keys` 에는
> `from="192.168.0.248"` 줄을 **덧붙인다**(`tee -a`, node0 줄은 그대로). 받는 곳 `/srv/backup/devops` (data3 `/` 49GB 여유).
> 이 묶음에는 Harbor 비밀 키가 있어 data3 의 root · docker 권한으로는 읽을 수 있다 (node0 때와 같은 조건).

4.5 의 "무엇을" 을 실제로 돌리는 절. backup VM 이 없으므로 4.6 의 **반대 방향**: devops 에서 뜨고, 다른 PC 인 node0 이 당겨 간다.

```
01:50  devops gamenuri-devops-backup.timer → devops-backup.sh
         └ gitea dump · gitea-db pg_dump · harbor-db pg_dump · 키 tar → /srv/backup/devops/YYYY-MM-DD (devops 엔 2일만)
02:30  node0 gamenuri-backup-pull-devops.timer → pull-node0.sh (4.6 과 같은 스크립트, 받는 곳만 바꿈)
         └ rsync (읽기 전용 rrsync) → node0 /srv/backup/devops/YYYY-MM-DD → SHA256SUMS 확인 → 일 7 + 일요일 것 28일
```

| 파일 | 내용 | 복구에 왜 필요한가 |
|---|---|---|
| `gitea-dump.tar.gz` | Gitea 공식 덤프: 저장소 · 첨부 · `app.ini` · DB SQL | 저장소 + `SECRET_KEY`(없으면 Actions Secrets 를 못 푼다) |
| `gitea-db.sql.gz` | `gitea-db` pg_dump | 이슈 · PR · 리뷰 · 보호 규칙 · Secrets. Postgres 로 바로 되살리기 쉬운 형식 |
| `harbor-db.sql.gz` | `harbor-db` 의 `registry` pg_dump | 프로젝트 · robot 계정 · 보관/불변 정책. robot 비밀번호가 그대로여야 Gitea Secrets · 노드 로그인을 안 고친다 |
| `keys.tar.gz` | `/data/harbor/secret` · `/opt/harbor/harbor/harbor.yml` · Harbor compose · `/opt/harbor/cert` · `/opt/gitea/certs` · Gitea compose | Harbor 는 DB 안 자격증명을 `secretkey` 로 암호화한다 → **키 없이 DB 만 있으면 못 쓴다**. 비밀이라 밖(USB)으로는 암호화해서만 |
| 안 넣음 | Harbor 이미지(`/data/harbor/registry`) · 프록시 캐시 · Trivy DB · Actions 로그 | 다시 빌드 · 다시 받기 가능. 릴리스 이미지는 4.5 "선택" |

- **실패를 알 수 있게**: 4개 파일 모두 `gzip -t`, Harbor 덤프에 `project` 테이블이 있는지, `/data/harbor/secret` 이 있는지 확인 → 아니면 service 실패.
- **devops 디스크**: 2일만 두고(4.6 의 node0 사본과 합쳐도 늘어나는 양이 작다), `IOSchedulingClass=idle` · `Nice=19`.
- **node0 쪽 보관**: devops 가 2일만 두므로 다시 받을 일이 없다 → 일 7 + 주 4 (GFS).
- 방향이 둘 다 "받는 쪽이 키를 갖고 읽기 전용으로 당긴다" — 한쪽이 털려도 다른 쪽 사본을 지우지 못한다.

### 설치 — devops (root, 한 번)

```bash
sudo du -sh /opt/gitea/data /data/harbor/database      # 하루 크기 짐작
# 1) node0 이 접속할 읽기 전용 계정 · 백업 폴더
sudo groupadd --system backup-pull
sudo useradd --system -g backup-pull -d /var/lib/backup-pull -m -s /bin/sh backup-pull
sudo install -d -m 0700 -o backup-pull -g backup-pull /var/lib/backup-pull/.ssh
sudo install -d -m 0750 -o root -g backup-pull /srv/backup/devops
# 2) 스크립트 · 유닛 (PC 에서 scp 로 /tmp 에 보낸 뒤)
sudo install -m 0755 /tmp/devops-backup.sh /usr/local/bin/gamenuri-devops-backup
sudo install -m 0644 /tmp/gamenuri-devops-backup.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start gamenuri-devops-backup.service; journalctl -u gamenuri-devops-backup -n 10 --no-pager
sudo ls -la /srv/backup/devops/*/
sudo systemctl enable --now gamenuri-devops-backup.timer
# 3) node0 에서 만든 공개키 (아래 node0 2번) 를 등록. from= 으로 node0 에서 온 접속만
echo 'restrict,from="192.168.0.244",command="/usr/bin/rrsync -ro /srv/backup/devops" <공개키>' \
  | sudo tee /var/lib/backup-pull/.ssh/authorized_keys
sudo chown backup-pull:backup-pull /var/lib/backup-pull/.ssh/authorized_keys
sudo chmod 600 /var/lib/backup-pull/.ssh/authorized_keys
```

### 설치 — node0 (root, 한 번)

```bash
df -h /srv
# 1) 받는 계정 · 폴더, devops 이름
sudo useradd --system -d /var/lib/gamenuri-backup -m -s /usr/sbin/nologin gamenuri-backup
sudo install -d -m 0750 -o gamenuri-backup -g gamenuri-backup /srv/backup/devops
getent hosts devops || echo '192.168.0.240 devops' | sudo tee -a /etc/hosts
# 2) 키 — 공개키를 위 devops 3번에
sudo install -d -m 0700 -o gamenuri-backup -g gamenuri-backup /var/lib/gamenuri-backup/.ssh
sudo -u gamenuri-backup ssh-keygen -t ed25519 -N '' -C gamenuri-backup@node0 -f /var/lib/gamenuri-backup/.ssh/id_ed25519
sudo cat /var/lib/gamenuri-backup/.ssh/id_ed25519.pub
# 3) 접속 확인 (목록이 나오면 됨) · 셸은 거절돼야 정상
sudo -u gamenuri-backup rsync -e 'ssh -o StrictHostKeyChecking=accept-new' backup-pull@devops:/
sudo -u gamenuri-backup ssh backup-pull@devops id
# 4) 설치 · 켜기 (레포가 ~/game-nuri)
cd ~/game-nuri && git pull
sudo install -m 0755 infra/backup/devops/pull-node0.sh /usr/local/bin/gamenuri-backup-pull
sudo install -m 0644 infra/backup/node0/gamenuri-backup-pull-devops.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start gamenuri-backup-pull-devops.service; journalctl -u gamenuri-backup-pull-devops -n 10 --no-pager
sudo systemctl enable --now gamenuri-backup-pull-devops.timer
```

### 확인
- devops: `journalctl -u gamenuri-devops-backup -n 3` 에 `devops backup ok <날짜>`
- node0: `journalctl -u gamenuri-backup-pull-devops -n 3` 에 `pull ok <날짜>`
- 복구는 4.5 "복구 순서" (Harbor 먼저, Gitea 다음). 키 묶음 풀기: `sudo tar -xzf keys.tar.gz -C /` (경로가 절대 경로로 들어 있다)

---

## 4.8 Swarm 백업 · data3 밖 사본 (devops 가 당겨 감, 12/16)

```
01:30  mgr1 crontab → run-job.sh swarm backup → data3 /srv/gamenuri/backup/YYYY-MM-DD (7일)
01:45  data3 gamenuri-backup-perms.timer → backup-pull 그룹에 읽기 권한만
02:10  devops gamenuri-backup-pull-swarm.timer → /srv/backup/swarm/YYYY-MM-DD → SHA256SUMS 확인 → 보관 8일 + 일요일 것 28일
```
방식은 4.6 과 같다 (devops 가 당겨 옴, data3 계정은 `rrsync -ro` 로 읽기만). 스크립트도 `pull-node0.sh` 를 그대로 쓴다.
devops 디스크는 하루 약 226MB, 11개 안팎이면 약 2.5GB.

> **설치됨 12/16:** devops 손 실행 `pull ok 2026-12-16 (227M)` · 체크섬 확인. 첫 실행의 `known_hosts … Read-only file system` 경고는
> `ProtectSystem=strict` 때문이며 복사와 무관하다.
> node0 을 끈 동안 devops 의 `gamenuri-backup-pull.timer`(node0 것)는 `.244`(app1)에 접속했다가 실패만 한다. 거슬리면 `disable --now`.

### 설치 — devops 1 (공개키 확인)
```bash
sudo cat /var/lib/gamenuri-backup/.ssh/id_ed25519.pub     # 4.6 에서 만든 키. 아래 data3 에 넣는다
```

### 설치 — data3 (root, 한 번)
레포의 `infra/backup/data3/` 두 파일을 data3 홈에 옮긴 뒤:
```bash
sudo groupadd --system backup-pull
sudo useradd --system -g backup-pull -d /var/lib/backup-pull -m -s /bin/sh backup-pull
sudo install -d -m 0700 -o backup-pull -g backup-pull /var/lib/backup-pull/.ssh
#   <공개키> 자리에 devops 1 의 한 줄. from= 으로 devops 에서 온 접속만 받는다
echo 'restrict,from="192.168.0.240",command="/usr/bin/rrsync -ro /srv/gamenuri/backup" <공개키>' \
  | sudo tee /var/lib/backup-pull/.ssh/authorized_keys
sudo chown backup-pull:backup-pull /var/lib/backup-pull/.ssh/authorized_keys
sudo chmod 600 /var/lib/backup-pull/.ssh/authorized_keys
sudo install -m 644 gamenuri-backup-perms.service gamenuri-backup-perms.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now gamenuri-backup-perms.timer
sudo systemctl start gamenuri-backup-perms.service
```

### 설치 — devops 2 (root, 한 번)
레포의 `infra/backup/devops/` 에서 `pull-node0.sh` 와 `gamenuri-backup-pull-swarm.{service,timer}` 를 devops 홈에 옮긴 뒤:
```bash
sudo install -d -m 0750 -o gamenuri-backup -g gamenuri-backup /srv/backup/swarm
getent hosts data3 || echo '192.168.0.248 data3' | sudo tee -a /etc/hosts
sudo -u gamenuri-backup rsync -e 'ssh -o StrictHostKeyChecking=accept-new' backup-pull@data3:/   # 날짜 폴더 목록이 나오면 된다
sudo install -m 0755 pull-node0.sh /usr/local/bin/gamenuri-backup-pull
sudo install -m 644 gamenuri-backup-pull-swarm.service gamenuri-backup-pull-swarm.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now gamenuri-backup-pull-swarm.timer
sudo systemctl start gamenuri-backup-pull-swarm.service; journalctl -u gamenuri-backup-pull-swarm -n 8 --no-pager
```
손 실행은 **오늘(KST) 날짜 백업이 있어야** 성공한다.

### 확인 · 복구에 쓰기
- 매일: devops 에서 `journalctl -u gamenuri-backup-pull-swarm -n 3` 에 `pull ok <날짜>`.
- data3 를 잃었을 때: devops `/srv/backup/swarm/<날짜>/` 를 mgr1 로 복사 → `deploy/restore.sh --live`.

---

## 5. GFS 보관 (Grandfather–Father–Son)

| 세대 | 만드는 때 | 보관 | 위치 |
|---|---|---|---|
| **Son (일)** | 매일 01:30 전체 | **7개** | backup VM `/BACKUP/daily/YYYY-MM-DD` |
| **Father (주)** | 일요일 Son 을 승격 | **4개** | `/BACKUP/weekly/YYYY-Www` + **외부 USB** |
| **Grandfather (월)** | 매달 첫 일요일 Father 를 승격 | **3개** (프로젝트 기간을 덮음) | `/BACKUP/monthly/YYYY-MM` + 외부 USB + 클라우드 |
| binlog (증분) | 상시 | **8일** (가장 오래된 Son 보다 1일 더) | `/BACKUP/binlog` |
| ES 스냅샷 | 매일 | 일 7 · 주 4 (SLM `retention`) | `/BACKUP/es-snapshots` |

- 승격은 **하드링크(`cp -al`)** 로 해서 같은 파일을 두 번 저장하지 않는다. 세대별로 따로 지운다(일 → 7개 넘으면 삭제 …).
- 용량 추정: 하루 약 150MB(11/27 기준 141MB, 하루 10MB 증가) → 일 7 + 주 4 + 월 3 ≈ **2.5GB 안팎**, binlog 8일 + ES 스냅샷 포함해도 10GB 미만 → backup VM `/BACKUP` 80GB 로 충분.
- 폴더 구조:

```
/BACKUP/
├── .backup-store            # NFS 가 붙었는지 표식 (기존)
├── daily/2026-12-14/        mariadb.sql.gz · mongo.archive.gz · SHA256SUMS
├── devops/daily/2026-12-14/ gitea-dump.tar.gz · harbor-db.sql.gz · harbor-config.tar.gz
├── devops/images/           릴리스 태그 이미지 tar (선택)
├── weekly/2026-W50/         (daily 의 하드링크)
├── monthly/2026-12/         (weekly 의 하드링크)
├── binlog/                  mariadb-bin.000123 …  (연속 수집)
├── es-snapshots/            (ES fs 저장소)
└── cold/2026-12/            grafana.tar.gz · portainer.tar.gz · …
```

---

## 6. 3-2-1 — 외부(오프사이트) 사본

> **사본 3개 · 매체 2종 · 1개는 밖에.**

| 사본 | 위치 | 매체 | 지키는 장애 |
|---|---|---|---|
| ① 운영 | PC2 `/DATA` (+ Replica · rs0) | VM 디스크 | 노드 1대 |
| ② 백업 서버 | **PC1** backup VM `/BACKUP` | 다른 PC의 별도 디스크 | PC2 전체, 실수 삭제 |
| ③-a 오프라인 | **외부 USB HDD** — 주 1회 연결해 Father 복사 후 **뽑아서 보관** | 이동식 | 두 PC 동시 손실, **랜섬웨어**(연결 안 된 매체는 못 건드림) |
| ③-b 클라우드 (선택) | Google Drive 등 (`rclone`) — 월 1회 Grandfather | 원격 | 강의실 자체 사고 |

- ③ 은 **반드시 암호화 후** 내보낸다 (`age` 또는 `gpg --symmetric`). 사용자 이메일 등 개인정보가 들어 있다. 키는 USB 와 **다른 곳**(팀장 + 담당자 2명) 에 보관.
- swarm secret · `.env` 원본은 ③-a(USB) 에만 둔다 — NFS · 클라우드에는 올리지 않는다.

---

## 7. 검증 — "복구해 보지 않은 백업은 백업이 아니다"

| 검증 | 주기 | 방법 | 결과 |
|---|---|---|---|
| 무결성 | 백업마다 | `SHA256SUMS` 생성 · `gzip -t` | Pushgateway 지표 |
| **자동 복구 시험** (**설치 12/16**, 아래) | 주 1회 (일 01:40) | `infra/backup/restore-test.sh`: 운영과 같은 이미지로 버리는 MariaDB · Mongo 컨테이너(네트워크 없음 · 익명 볼륨)를 띄워 최신 백업을 되살림 → 테이블 수 · `games` · `price_history` · Mongo 문서 수 확인, 마지막 가격 시각 경고 → 컨테이너 삭제 | 로그 + `/srv/gamenuri/backup/.restore-test` (걸린 시간 = 데이터 복구 실측). 지표 전송은 나중 |
| binlog 신선도 | 상시 | 가장 최근 binlog 파일 수정 시각 | 10분 넘으면 경보 (RPO 5분 위반) |
| ES 스냅샷 | 매일 | `GET _slm/stats` 실패 수 | 실패 시 경보 |
| 외부 사본 | 주 1회 | `.offsite-last` 시각 | 8일 넘으면 경보 |
| **DR 리허설** | 월 1회 · 수동 | 시험 스택에서 PITR (예: "14:00 에 실수로 찜 테이블 삭제" → 13:59 로 복구) | 걸린 시간을 기록해 RTO 표 갱신 |

기존 지표 `gamenuri_backup_last_success_timestamp_seconds` · `BackupFailed/Stale` 경보는 그대로 쓰고 위 항목을 더한다.

**컨테이너 환경 실측 기록**
| 날짜 | 환경 | 한 것 | 결과 |
|---|---|---|---|
| 2026-12-14 | node0 (Compose) | 복원 리허설 (`restore.sh`) | MariaDB 14초 · MongoDB 83초 (971,774건 실패 0) — `docs/runbooks/backup-restore.md` |
| 2026-12-14~15 | node0 | 복원 뒤 PC 수집분 replay | 265,916건 실패 0, 연속성 검증 통과 — node0 워크북 9장 |
| 2026-12-16 | node0 | **DB · 상태 볼륨 7개 → `/DATA` 바인드** + binlog 보관 8일 (`node0-bind-migrate.sh --apply`, 3.6) | **63초**(9.2GB 복사 포함, 그동안 DB 멈춤). 복제 정상(MariaDB replica 연결 · Mongo PRIMARY 1 · SECONDARY 2), `binlog_expire_logs_seconds=691200`, `/api/health` 전부 ok, 새 위치에서 백업 ok |
| 2026-12-16 | node0 | **부분 복구 훈련 (B1)** (`restore-test.sh --drill`, 버리는 컨테이너) | `wishlists` 18 → 0건(사고) → 임시 DB 경유로 18건 · 체크섬 같음 — **14초**. 같은 실행의 복구 시험 전체 61초 (MariaDB 14초 · MongoDB 24초) |
| 2026-12-16 | node0 | **자동 복구 시험** 첫 실행 (`restore-test.sh`, 버리는 컨테이너 · 대상은 12/16 01:30 자동 백업) | 전체 50초 — MariaDB 14초 (테이블 29 · games 1,000 · users 12 · price_history 853,296) · MongoDB 26초 (960,031건) · 성공. 12/14 의 MongoDB 83초보다 빠른 것은 복제본 세트가 아닌 단독 서버라서 |
| 2026-12-15 | node0 | 백업 (`run-job.sh compose backup`, ops-tools `sha-fcc3907`) | 약 1분 · MariaDB 19MB · MongoDB 376MB · 정제기 상태 2개 · `SNAPSHOT_AT` · 체크섬 5개 OK — node0 워크북 10장 |

→ **백업 → 복원 → 빈 구간 채우기를 컨테이너 환경에서 한 번씩 끝까지 해 봤다.** 12/16 부터 매일 자동 백업(01:30) · 다른 PC 사본(4.6 · 4.7) · 매주 자동 복구 시험(일 01:40, timer 켬)이 돈다. 아직 없는 것: 외부(USB) 암호화 사본(6장).

### 부분 복구 훈련 (B1) — `restore-test.sh --drill`

```bash
sudo /usr/local/bin/gamenuri-restore-test --drill     # 설치본이 옛 것이면 먼저 install (아래)
```
자동 복구 시험과 같은 **버리는 컨테이너** 안에서: 백업을 되살림 → `wishlists` 를 통째로 지움(사고 흉내) → Runbook 3장 그대로
임시 DB `gamenuri_restore` 에 풀고 `INSERT IGNORE … SELECT` 로 그 테이블만 되돌림 → 건수 · `CHECKSUM TABLE` 이 사고 전과 같은지 확인.
운영 DB 에서는 아무것도 하지 않으므로 `DROP` 도 필요 없다(컨테이너째 지운다).

### 자동 복구 시험 설치 — node0 (root, 한 번)

운영 DB 를 건드리지 않는다: `deploy/restore.sh` 기본값(임시 DB)은 운영 DB **서버 안**에 만들지만, 이 시험은 **서버 자체를 따로** 띄운다.
네트워크가 없어 밖에서 닿을 수 없고, 끝나면(실패해도) 컨테이너와 데이터를 지운다. 메모리는 MariaDB 1g · Mongo 2g 로 묶는다.

```bash
cd ~/game-nuri && git pull
sudo install -m 0755 infra/backup/restore-test.sh /usr/local/bin/gamenuri-restore-test
sudo install -m 0644 infra/backup/node0/gamenuri-restore-test.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start gamenuri-restore-test.service; journalctl -u gamenuri-restore-test -n 8 --no-pager
sudo systemctl enable --now gamenuri-restore-test.timer
sudo cat /srv/gamenuri/backup/.restore-test        # 마지막 결과 한 줄
```
- 실패 조건: 체크섬 불일치 · 시험 DB 가 2분 안에 안 뜸 · 되살리기 오류 · MariaDB 테이블 10개 미만 · `games` / `price_history` / Mongo 문서 0건.
- 경고만: 마지막 가격 시각이 백업 시각보다 2일 넘게 이르다 (복구는 됐지만 수집이 멈췄을 수 있다).

---

## 8. 복구 전략

백업은 복구하려고 하는 것이다. 이 장은 **"사고가 나면 무엇을 보고, 어떤 순서로, 무엇으로 되돌리고, 어떻게 확인하나"** 를 정한다.
명령 단위 상세는 `docs/runbooks/backup-restore.md`(9장 7단계) 에 쓰고, 여기서는 원칙과 흐름을 정한다.

### 8.1 복구 원칙

| # | 원칙 | 이유 |
|---|---|---|
| R1 | **먼저 원인을 보고 "페일오버냐, 복구냐" 를 고른다** | 하드웨어 · 노드 장애는 복제본이 멀쩡하다 → **승격(페일오버)** 이 빠르고 손실이 없다. 실수 삭제 · 잘못된 배포 · 오염은 **복제본에도 같이 퍼져 있다** → 백업에서 **복구**해야 한다 |
| R2 | **운영 DB 에 바로 덮어쓰지 않는다. 임시 DB 에 먼저 푼다** | 고른 백업이 맞는지 확인하기 전에 덮으면 사고가 두 번 난다. 덤프에 `CREATE DATABASE`·`USE` 가 없어 `gamenuri_restore` 같은 다른 이름으로 풀 수 있다 (11/27 확인) |
| R3 | **필요한 만큼만 되돌린다** (테이블 → DB → 전체 순) | 테이블 하나가 망가졌는데 DB 전체를 되돌리면 그 사이 멀쩡한 사용자 데이터까지 잃는다 |
| R4 | **복구 전에 지금 상태를 한 번 더 백업한다** | 복구가 틀렸을 때 돌아올 곳. 망가진 상태라도 남겨 둔다 (`/BACKUP/pre-restore/<시각>/`) |
| R5 | **쓰는 쪽을 먼저 멈춘다** | 복구 중에 Connect · 수집기 · 알림 작업이 쓰면 섞인다 |
| R6 | **복구 뒤 "빈 구간" 은 Kafka 재처리로 메운다** | 백업 시각 ~ 사고 시각 사이의 가격 · 게임 데이터는 Kafka 에 아직 있다 (`refined.*` 3일 · `raw.*` 7일) |
| R7 | **확인 체크리스트를 통과해야 끝** | "명령이 성공했다" ≠ "서비스가 복구됐다" |
| R8 | **사고 기록을 남기고 RTO 표를 고친다** | 실측값으로 2.2 표를 갱신 (ai-monitor 장애 보고서와 함께) |

### 8.2 판단 흐름

```
장애 감지 (경보 · 사용자 신고)
  │
  ├─ 데이터가 "없어졌나 / 틀렸나"?  ── 아니오 ─▶ 서비스 장애 → 재시작 · 롤백 · 페일오버 (복구 아님)
  │
  └─ 예 ─▶ 복제본(Replica · secondary)에도 같은 문제가 있나?
              ├─ 아니오 (디스크 · 노드 손상) ─▶ [A] 페일오버: 복제본 승격 → 망가진 쪽을 복제본으로 다시 만든다
              └─ 예 (실수 · 오염 · 잘못된 배포) ─▶ [B] 백업 복구
                        ├─ 범위가 테이블 · 컬렉션 몇 개 ─▶ [B1] 부분 복구 (임시 DB → 해당 테이블만 옮김)
                        ├─ DB 전체                        ─▶ [B2] 전체 복구 + Kafka 재처리
                        └─ PC · 클러스터 전체              ─▶ [C] 재구축 (8.6)
```

- **누가 정하나**: 담당(한예찬) 이 판단하고, [B2]·[C] 처럼 **운영 DB 를 덮는 복구는 팀장 확인 후** 실행 (CLAUDE.md 4장 6번).
- **어느 백업을 쓰나**: 사고 시각 **직전의 Son**. `SHA256SUMS` 확인이 실패하면 그 전날 Son → 주간 Father → 외부 USB 순으로 내려간다.
  사고가 언제 시작됐는지 모르면(조용한 오염) 여러 Son 을 임시 DB 에 풀어 비교해 "마지막으로 정상이었던 날" 을 찾는다 — GFS 를 두는 이유.

### 8.3 복구 순서 (의존 관계)

데이터 흐름의 **아래쪽(저장소) 부터** 위로 올린다. 위쪽(검색 · 캐시) 은 아래가 맞으면 저절로 다시 채워진다.

| 순서 | 대상 | 방법 | 비고 |
|---|---|---|---|
| 0 | 쓰기 멈춤 | `kafka-connect`·`collector-*`·`backend-alerts`·`es-users-sync` scale 0 | 사용자 API 는 살려 둔다 (짧은 오류 허용). 길어지면 HAProxy 점검 페이지 |
| 1 | **MariaDB** | 덤프 복구 (+ 선택: binlog 재생) | T0 사용자 데이터. Replica 는 Primary 복구를 그대로 받는다. 복제가 깨졌으면 Replica 를 새 덤프로 다시 만든다 |
| 2 | **MongoDB** | `mongorestore` (컬렉션 단위 `--nsInclude`) | `reviews`·`games` 는 고유 키가 있어 재처리해도 중복 없음 |
| 3 | **Kafka 재처리** | 커넥터 consumer group 오프셋을 **백업 시각으로 되감기** (`kafka-consumer-groups.sh --reset-offsets --to-datetime`) 후 Connect 재개 | 8.4 |
| 4 | **Elasticsearch** | 검색 인덱스: `monstache` 재시작 (`resume=false` 라 시작할 때 전체 direct-read) · `clickstream`: 스냅샷(선택 항목) 또는 포기 | 순서 2 가 끝나야 의미가 있다 |
| 5 | **Valkey** | 복구 안 함 — 비워도 됨 | 세션이 끊기면 재로그인 |
| 6 | 쓰기 재개 · 확인 | 0 에서 멈춘 것 되돌림 → 8.5 체크리스트 | |

### 8.4 복구 뒤 빈 구간 메우기 (Kafka 재처리) — 주의할 점

| Sink | 쓰기 방식 | 다시 재생하면 | 대응 |
|---|---|---|---|
| `jdbc-sink-*` 대부분 (`games`, `prices-current`, `review-summary` …) | `upsert` (PK 기준) | **안전** — 같은 행을 덮어씀 | 그대로 되감기 |
| `jdbc-sink-price-history` | **`insert` + 자동 증가 PK** | **중복 행이 생긴다** | 되감는 시점을 덤프 시각에 정확히 맞춘다. **01:30 백업이면 그 시각에 가격 수집이 없어** 경계가 깨끗하다(백업 시각을 옮기는 또 하나의 이유). 재처리 뒤 `(game_id, store, collected_at)` 중복 조회로 확인 |
| `mongo-sink-reviews`·`games`·`game-aliases` | ReplaceOne (업무 키) | 안전 | 그대로 |
| `mongo-sink-raw` | 원본 저장 | 중복 가능 · TTL 14일 | 무시 (T2) |

- 재처리 가능 범위: `refined.*` **3일**, 그보다 오래되면 `raw.*`(7일) 를 refiner consumer group 되감기로 다시 정제. 7일이 넘으면 수집기 재실행으로만 메울 수 있다(과거 가격은 못 메움).
- **사용자 데이터(T0) 는 Kafka 를 거치지 않으므로 재처리로 메울 수 없다** → 백업 시각 이후 사용자 변경은 binlog(선택 항목) 가 없으면 잃는다. 이것이 0.5장 결정 1번의 의미다.
- ⚠ `price_history` 에 고유 키(`game_id, store, edition, platform, collected_at` 등) 를 두면 재처리가 안전해진다. 이건 `docs/contracts/erd.sql`(계약) 변경이라 **별도 PR 로 팀에 제안**한다 — 이 계획에서 바로 고치지 않는다.

### 8.5 복구 확인 체크리스트

| 확인 | 방법 | 기준 |
|---|---|---|
| 건수 | 복구한 백업의 덤프 로그 건수 ↔ 복구 후 `COUNT(*)` · `countDocuments` | 일치 (11/27 Mongo 시험처럼) |
| 핵심 테이블 | `users`·찜·알림·`games`·`price_history` 최근 시각 | 사고 이전 값이 있음, 사고로 지워진 행이 돌아옴 |
| 복제 | `SHOW REPLICA STATUS` (IO/SQL Yes · 지연 0), `rs.status()` | 정상 |
| 파이프라인 | Connect 커넥터 전부 RUNNING, consumer lag 이 0 으로 줄어듦 | Grafana Kafka 대시보드 |
| 검색 | ES `games` 건수 ↔ Mongo `games` 건수, 검색 API 응답 | 일치 |
| 서비스 | `/api/health`, 로그인 · 찜 · 가격 화면 직접 확인 | 정상 |
| 다음 백업 | 복구 직후 수동 백업 1회 | 성공 (복구 상태를 새 기준점으로) |

### 8.6 장애별 복구 시나리오

| 장애 | 유형 | 절차 요약 | RPO | 목표 RTO |
|---|---|---|---|---|
| 컨테이너 죽음 · 재배포 | – | swarm 자동 재시작, 데이터는 `/DATA` 에 그대로 | 0 | 1분 |
| `mariadb-pr` 노드 · 디스크 손상 | A 페일오버 | Replica 승격(기존 Runbook) → backend 접속 대상 전환 → 옛 Primary 를 비우고 새 Replica 로 | 0 | 30분 |
| Mongo Primary 손상 | A | rs0 자동 선출 → 망가진 노드 `/DATA` 비우고 재가입(초기 동기화) | 0 | 자동 · 재가입 30분 |
| 실수로 찜 테이블 `DELETE` | B1 | 쓰기 멈춤 → Son 을 `gamenuri_restore` 에 → 해당 테이블만 `INSERT … SELECT` 로 되돌림 | 24h (binlog 켜면 5분) | 1시간 |
| 잘못된 배포가 가격 데이터 오염 | B1/B2 | 앱 롤백(`docker service rollback`) 먼저 → 오염 테이블 복구 → 사고 이후 구간 Kafka 재처리 | 0 (Kafka 안이면) | 2시간 |
| `reviews` 컬렉션 손상 | B1 | `mongorestore --nsInclude gamenuri_raw.reviews` → Monstache 재시작 | 24h · Kafka 7일 안 재적재 | 2시간 |
| ES 데이터 손상 | B | 검색 인덱스 재색인 · `clickstream` 스냅샷 또는 포기 (검색은 그동안 `SEARCH_BACKEND=db` 로 자동 대체) | 검색 0 · 로그 24h/손실 | 2~4시간 |
| **PC2 전체 손실** | C | ① PC1 에 data 노드 재생성 · 라벨 · `/DATA` 준비 → ② `deploy.sh` 로 빈 DB 기동 → ③ backup VM Son 으로 MariaDB · Mongo 복구 → ④ Kafka 재처리 → ⑤ Monstache 재색인 → ⑥ 확인 | 24h (사용자) | 4시간 |
| devops VM 손상 (Gitea · Harbor) | C | 4.5장 복구 순서: **Harbor 먼저**(노드 pull) → Gitea(다음 배포부터 필요) | 24h (코드 0) | 2~4시간 |
| **PC1·PC2 모두 · 랜섬웨어** | C | ① 새 PC/VM 에 git 저장소(GitHub · 팀원 PC) → ② 이미지: USB 의 이미지 tar `docker load`, 없으면 `deploy/docker/*` 로 직접 빌드 → ③ USB 의 secret 으로 `setup-swarm.sh` → ④ USB 의 Father 로 DB 복구 → ⑤ 수집기 재실행 | 7일 | 1일 |

### 8.7 복구를 가능하게 하는 준비물 (평소에 갖춰 둘 것)

| 준비물 | 왜 | 어디에 |
|---|---|---|
| 복구 도구가 든 이미지 (`ops-tools`: `mariadb`·`mongorestore`·`kafka-consumer-groups`) | 사고 때 설치하고 있으면 RTO 가 늘어난다 | Harbor + 이미지 tar 를 USB 에도 |
| **복구용 계정** (MariaDB root · Mongo admin) | `backup` 계정은 읽기 전용이라 복구를 못 한다 (11/27 확인) | swarm secret, 값 원본은 USB |
| 외부 USB 암호화 키 | 없으면 ③ 사본은 무용지물 | 담당자 2명 |
| **Runbook 오프라인 사본** | Gitea 가 같이 죽으면 문서도 못 연다 | 출력본 · USB |
| 시험 스택 (`deploy/local/`) | 임시 DB · 리허설 장소 | 팀원 PC |
| 연락 · 공지 | 사용자 영향 시간 안내 | Slack 채널 |

### 8.8 복구 훈련

| 훈련 | 주기 | 내용 | 등급 |
|---|---|---|---|
| 부분 복구 (B1) | 첫 1회 + 큰 변경 뒤 | 시험 스택에서 "찜 테이블 삭제" → 임시 DB 복구 → 되돌림. 시간 측정 | **필수** (9장 7단계) — **12/16 완료, 14초** (`restore-test.sh --drill`) |
| 전체 복구 + 재처리 (B2) | 발표 · 큰 변경 전 1회 | 시험 스택에서 DB 비움 → Son 복구 → 오프셋 되감기 → 8.5 체크리스트 | 선택 |
| 재구축 (C) | 1회 (탁상 훈련) | 8.6 마지막 두 줄을 문서만 보고 따라가며 빠진 준비물 찾기 | 선택 |

---

### 8.9 시연 기간 운영 (발표까지 — node0 · Swarm 둘 다 시연)

node0(Compose)와 Swarm 을 **둘 다 시연**한다. node0 와 app1 은 같은 IP(.244)라 **동시에 켤 수 없다.**
**12/16 부터: 켜져 있는 환경이 직접 수집하고, 환경을 바꿀 때 데이터를 옮긴다(전환).** (12/15 까지는 PC 한 곳에서만 수집하고 환경은 replay 로 채웠다 — `docs/decisions.md` 12-16)

> 같게 만드는 것은 **코드 · 설정**(이미지 태그 · stack)이다. 수집이 도는 한 두 환경의 DB 를 실시간으로 같게 둘 수는 없다.
> 데이터는 "스냅샷 + 그 뒤 원본" 으로 옮긴다. 그래서 **같은 데이터에 원본을 쓰는 곳은 한 번에 한 곳**이다.

**원칙: 수집 원본만 지키면 나머지는 다시 만들 수 있다**

| 층 | 무엇 | 잃으면 | 지키는 법 |
|---|---|---|---|
| ① 수집 원본 | 켜진 환경의 MongoDB `raw_*` · 매일 덤프 (+ 예비: PC 임시 수집기 `D:\gamenuri-migration\collected\` zip · `backup-final/2026-12-07`) | **다시 못 만든다** (지난 가격은 다시 못 받음) | 매일 백업 + node0 밖 사본(4.6) · PC 예비 기록 |
| ② 정제된 데이터 | MariaDB 가격 · MongoDB · ES | ①로 다시 만든다 (replay 수 시간) | 덤프는 빨리 되살리는 용도 (실측 MariaDB 14초 · MongoDB 83초) |
| ③ 사용자 데이터 | `users` · 찜 · 알림 | **다시 못 만든다** (Kafka 를 안 거침) | 덤프 (+ binlog). 시연 환경끼리 사용자 데이터는 따로 논다 |

**흐름**
```
켜진 환경의 수집기(호스트 crontab) ──▶ 그 환경의 Kafka raw.* → 정제기 → DB      ← 평소
PC 임시 수집기 (항상 켜 둠, dry_run) ──zip──▶ (보관만)                          ← 예비 기록
                                     └─ 전환 공백 · 장애 구간만 replay.py --since … 로 채움
```
- 환경의 수집기 일정은 호스트 crontab 에 손으로 설치한다: node0 = root crontab 에 `compose.generated.cron` 의 `collector-*` 줄(경로는 레포 위치),
  Swarm = mgr1 crontab 에 `swarm.generated.cron`. 키(ITAD · Twitch · Steam)가 그 환경의 비밀에 실제 값으로 있어야 한다 (12/16 node0 은 `local-dummy` 였다).
- **환경이 직접 수집한 구간에는 PC zip 을 replay 하지 않는다.** 같은 회차를 두 번 넣으면 옛 값이 `prices_current` 의 최신 값을 덮는다.
- node0 과 Swarm 은 동시에 켜지지 않으므로 꺼 둔 환경의 cron 은 지우지 않아도 된다. 다시 켜면 그 환경 자기 DB 에만 쌓인다(전환해 온 데이터와는 따로 논다).

**환경 전환 절차 (예: node0 → Swarm)**
1. 옛 환경 수집 멈춤 — 다음 수집 시각 사이에 한다 (cron 은 그대로 두고 환경을 끄면 된다. 끄기 전에 아래 2번)
2. 옛 환경 마지막 백업: `run-job.sh compose backup` (덤프 · 정제기 상태 · `SNAPSHOT_AT` · `SHA256SUMS`)
3. 새 환경을 띄우고 `deploy/restore.sh --live <2번 폴더>` — 정제기 상태까지 되돌린다
4. 새 환경 수집 일정 설치 · 키 확인 → 수집 job 하나를 손으로 실행해 확인 (`run-job.sh … collector-igdb`)
5. 1 ~ 4 사이에 빠진 회차가 있으면 그 구간만 PC zip 으로 `replay.py --since <SNAPSHOT_AT>` (환경이 직접 받은 뒤 구간은 넣지 않는다)

**처음 띄울 때 · 옛 백업에서 띄울 때 (복구 절차와 같음)**
1. `deploy/restore.sh --live <덤프 폴더>` — 덤프 시각까지 채운다
2. 정제기 상태 파일을 `refiner-state` 볼륨에 넣는다 (**덤프와 같은 시각의 것**). 12/15 이후 백업은 1번이 폴더의 `refiner-state/` 로 자동으로 한다.
   그 전 백업(마이그레이션 `2026-12-07`)은 손으로 — `docs/workbook/한예찬/WORKBOOK-node0-배포.md` 8장
3. `replay.py --since <덤프 시각>` — 그 뒤부터 지금까지 채운다. 시각은 폴더의 `SNAPSHOT_AT` (1번 끝에 출력). checkpoint 는 **환경마다 따로** 둔다
4. 검증 — `D:\gamenuri-migration\tools\verify.md` 2장 (node0 결과: 워크북 9장)
- **DB 를 과거 덤프로 되돌렸으면 수집기 상태 파일을 치운다.** 상태가 DB 보다 새로우면 그 사이의 Steam 리뷰를 다시 받지 않아 **빠진다.**
  Swarm 은 **app1 · app2 양쪽**, node0 은 `/DATA/collector-state` 에서, 리뷰 수집(05:00)이 돌고 있지 않을 때 이름을 바꾼다 (파일이 없는 노드는 넘어간다):
  `sudo mv /var/lib/docker/volumes/gamenuri_collector-state/_data/steam_reviews.json{,.bak}`
  다시 받는 것은 게임당 최신 500건까지라, 되돌린 기간의 새 리뷰가 그보다 많은 게임은 오래된 것이 남는다 (PC zip 에 그 구간이 있으면 `replay.py` 로 채운다).
- 시연 직전에는 3번만 다시 한다 (같은 checkpoint 로 새 zip 만 보낸다).
- 2026-12-14~15 node0 에서 1~4 를 끝까지 해 봤다.

**빈틈 (할 일)**
| # | 빈틈 | 위험 | 대응 |
|---|---|---|---|
| 1 | 수집 원본 사본이 PC 한 곳뿐 | PC 디스크 고장 = 12-07 이후 데이터 손실 | `D:\gamenuri-migration` 을 외장하드에 복사, 정기적으로 갱신 (**가장 급함**) |
| 2 | ~~정제기 상태 파일이 백업에 안 들어간다~~ **해결 (12/15)** | 덤프와 시각이 다른 상태 파일로 replay 하면 `price_history` 중복 | `backup` 이 `refiner-state` 볼륨(읽기 전용)을 `<날짜>/refiner-state/` 로 복사. Swarm 은 정제기를 backup 과 같은 data3 에 고정 (볼륨이 노드에 묶여서). `restore.sh --live` 가 되돌리고 정제기 재시작 |
| 3 | ~~덤프 시각이 기록되지 않는다~~ **해결 (12/15)** | `--since` 를 틀리면 구간이 빠지거나 겹친다 | `<날짜>/SNAPSHOT_AT` (UTC) + `SHA256SUMS`. 상태 파일 → DB 순서로 떠서 상태가 조금 이르다 = 겹침은 있어도 빠짐은 없다. `restore.sh` 가 출력 |

발표가 끝나 PC 를 끌 때는 PC 수집기만 끄면 된다 (환경은 이미 직접 수집한다). Compose 는 호스트 시간대 `Asia/Seoul` 을 확인하고 crontab 을 설치한다 (node0 은 확인함).

## 9. 실행 계획

**필수만 (위에서부터 순서대로)**

| 단계 | 할 일 | 파일 | 담당 | 비고 |
|---|---|---|---|---|
| 1 | 이 계획 팀 확인 · 결정 기록 | `docs/decisions.md` | 한예찬 → 전원 | 10장 결정 항목 |
| 2 | 시험 스택에서 바인드 마운트 + "남아 있다" 시험 | `deploy/docker-stack.yml`, `deploy/setup-swarm.sh`(폴더·UID 준비) | 한예찬 | 3장 |
| 3 | `backup.sh` → 일 7 · 주 4 폴더 · 01:30 · SHA256SUMS | `deploy/docker/backup.sh`, stack `backup` 라벨 | 한예찬 | 5장 (월 세대 없음) |
| 4 | MariaDB `binlog_expire_logs_seconds` 추가 | stack `mariadb-pr` command | 한예찬 | **운영 DB 재시작 필요 → DB 담당 · 시각 확인** |
| 5 | 운영 적용: 복제본 → 원본 순서로 바인드 마운트 이전 | – | 한예찬 (서버 명령은 팀 확인 후) | 01~02시 |
| 6 | 외부 USB 주 1회 · 암호화 절차 | `infra/backup/offsite.sh` | 한예찬 | 6장 ③-a |
| 6-1 | devops VM 백업: Gitea dump · Harbor DB · 키 tar → backup VM NFS (systemd timer), Gitea 볼륨 바인드 마운트 | `devops/backup-devops.sh`, `devops/docker-compose.yml` | 한예찬 | 4.5장 |
| 7 | 복구 Runbook(8장을 명령 단위로) + 8.7 준비물 확인 + 부분 복구(B1) 훈련 1회 · RTO 실측 | `docs/runbooks/backup-restore.md` | 한예찬 + 나태경(QA) | 결과로 2.2 · 8.6 표 갱신 |

**선택 (필요해지면)**: binlog 연속 수집(PITR) → ES 스냅샷(김남국 확인) → 자동 복구 시험 · 경보(경보 규칙은 김남국에게 요청) → Harbor 릴리스 이미지 백업 · Gitea push mirror.

---

## 10. 팀이 정해야 할 것

1. **필수/선택 구분(0.5장)** 에 동의하는지 — 특히 증분(binlog PITR) 을 선택으로 둬도 되는지 (= 사용자 데이터 최대 24시간 손실 허용)
2. **백업 시각 03:00 → 01:30** 이동 (G5)
3. 외부 USB 를 누가 보관하나 · 암호화 키를 누가 갖나
4. MongoDB 일일 백업에서 `raw_*` 제외 (주간에만 포함) — 분석(A1~A8) 에서 `raw_*` 과거 원본이 필요한지
5. MariaDB Primary 설정 변경(binlog 보관 8일) 은 **운영 DB 재시작**이 필요 — 시각 합의
6. **운영 DB 를 덮는 복구(8.2 [B2]·[C]) 의 승인자** — 팀장으로 해도 되는지
7. `price_history` 고유 키 추가 제안(8.4) — 계약(`erd.sql`) 변경이라 별도 PR 로 올릴지
