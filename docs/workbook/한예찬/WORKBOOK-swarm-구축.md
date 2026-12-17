# Swarm 구축 (12/16)

node0(Compose 한 대)을 내리고 VM 9대 Docker Swarm 으로 옮긴 기록. 명령의 원본은 `deploy/README.md` · `deploy/targets/README.md` 이고,
여기에는 **우리가 실제로 한 순서 · 확인한 값 · 겪은 문제**를 적는다.

## 0. 완성된 모습

| 노드 | IP | 역할 |
|---|---|---|
| mgr1 | 192.168.0.241 | manager (Leader, active) — 배포 · 크론 · 자동 배포 |
| mgr2 · mgr3 | .242 · .243 | manager (drain) |
| app1 | .244 | 앱 · **사용자 입구(HAProxy)** |
| app2 | .245 | 앱 |
| data1 · data2 · data3 | .246 · .247 · .248 | DB · Kafka (백업은 data3) |
| mon1 | .249 | 모니터링 · 관제상황판 `http://<mon1>:8001/noc` |
| devops (Swarm 밖) | .240 | Gitea · Harbor · CI runner |

- Ubuntu 26.04, Docker 29.10.1. 스택 이름 `gamenuri`, 서비스 52개, secret 29개.
- ingress `10.11.254.0/24`, 사용자 → app1 HAProxy(80 · 443) → app1 · app2 `:8080`.
- app1 은 node0 과 같은 IP 다 → **둘을 동시에 켜지 않는다.**

## 1. 구축 순서

1. 9대 확인(IP · 호스트 이름 · Docker · Harbor/Gitea 인증서). 내부 CA 를 노드에 설치.
2. `swarm init` → manager · worker join. ingress 를 `10.11.254.0/24` 로 다시 만듦.
3. mgr1 에 레포(`/opt/game-nuri/repo`) · `deploy/.env` · `.venv` 준비, mgr1 에서 노드 6대로 SSH 키 배포.
4. `deploy/setup-swarm.sh` — 노드 라벨 · secret.
5. `render.py swarm` → `prepare-data-dirs.sh swarm` — 노드별 `/DATA` 폴더.
6. 릴리스 태그로 이미지 준비 → `TARGET_V2=1 bash deploy.sh 1.0.0`.
7. `TARGET_V2=1 bash post-deploy.sh` — DB 계정 · ES 인덱스 · Kafka 토픽 · 커넥터.
8. node0 백업 복원 `bash restore.sh --live <폴더>`.
9. app1 에 HAProxy (`deploy/targets/README.md` "Swarm 입구").
10. mgr1 root crontab 에 `swarm.generated.cron` 10줄 (로그 `/var/log/gamenuri-swarm.log`).
11. 자동 배포: mgr1 에 `gamenuri-auto-deploy`, Gitea 변수 `SWARM_DEPLOY_HOST` · `SWARM_DEPLOY_USER` · `SWARM_ZAP_TARGET`, Secret `DEPLOY_KNOWN_HOSTS`.

## 2. 확인한 것

| 항목 | 결과 |
|---|---|
| 복원 (node0 `SNAPSHOT_AT 2026-12-16T08:18:55Z`, 80초) | games 1,000 · prices_current 7,615 · users 12 · wishlists 18 · price_history 857,973 · player_counts 513,000 · reviews 465,261 |
| 입구 | `https://gamenuri.store/api/health` 200, 응답이 app1 · app2 번갈아 |
| 커넥터 | 상태 56개 RUNNING |
| 자동 배포 | `backend` 1.0.3 → 1.0.5, backend 계열 서비스 6개 교체 (롤링 업데이트) |
| 크론 | 10줄, 시간대 `Asia/Seoul` |

### 2.1 마운트 (12/16 밤 확인)

| 서비스 | 노드 | 호스트 폴더 | `/DATA` 사용률 |
|---|---|---|---|
| mariadb-pr | data1 | `/DATA/mariadb-pr` | 17% |
| mariadb-re | data3 | `/DATA/mariadb-re` | 16% |
| mongodb-pr | data1 | `/DATA/mongodb-pr` | 17% |
| mongo-se1 | data2 | `/DATA/mongo-se1` | 10% |
| mongo-se2 | data3 | `/DATA/mongo-se2` | 16% |
| refiner | data3 | `/DATA/refiner-state` | 16% |

Kafka · Elasticsearch · Prometheus 는 `/DATA` 바인드가 아니라 Docker 볼륨이다.

### 2.2 백업

- data3 `/srv/gamenuri/backup` (볼륨 `gamenuri_backup-store`), 매일 01:30, 7일 보관.
- 12/16 은 손으로 돌려 확인: 226MB, `.last-success` 있음. **첫 예약 실행(12/17 01:30)도 확인** — `2026-12-17` 폴더가 생겼다.
- **data3 밖 사본**: devops 가 02:10 에 당겨 간다 (`/srv/backup/swarm`, 8일 + 일요일 것 28일). 12/16 손 실행 `pull ok` 227M.
- **devops 백업의 밖 사본**: data3 가 02:30 에 당겨 간다 (`/srv/backup/devops`). 12/16 손 실행 `pull ok` 52M.

## 3. 겪은 문제

| 증상 | 원인 | 해결 |
|---|---|---|
| mgr2 · mgr3 가 worker 로 들어감 | worker 용 join 명령을 씀 | `docker node promote mgr2 mgr3` |
| `prepare-data-dirs.sh` 가 이미지 이름을 잘못 읽음 | `.env` 값 뒤의 `# 설명` 까지 읽음 | 줄 뒤 주석 제거 (#177) |
| `backend:1.0.2` 배포 불가 | Harbor 가 취약 이미지 pull 차단 (19건, 오래된 apk 캐시) | `backend/1.0.3` 새 릴리스 |
| `deploy.sh` 가 `interpolation` 오류 | socket-proxy 정규식의 `$` 를 변수로 읽음 | `$$` (#178) |
| socket-proxy 가 `Pending` | manager 3대가 모두 drain | mgr1 은 active (#179) |
| `post-deploy.sh` 뒤 테이블 0개 · ES 400 | 첫 `ssh` 가 표준 입력(SQL · JSON)을 먼저 읽음 | `ssh -n` (#180) |
| 자동 배포가 `env=none` | Gitea 변수 값 끝에 줄바꿈 | 다시 입력 + 감지에서 공백 제거 (#184 · #186) |
| 관제 화면에 노드 · 입구 빨간불 | 감시 대상이 없는 VM(gw-a · gw-b · backup)과 옛 입구 `.243` | 현재 구성에 맞춤 (#185) |
| Elasticsearch `yellow`, 한글 분석기 없음 | `games` 인덱스가 기본 매핑으로 자동 생성됨 (시점은 확인 못 함) | monstache 를 끄고 다시 생성 → `green` · 1,000건. 스크립트 보강 (#190) |
| `backend-alerts` 실패 | `SMTP_USER` 비어 있음 | 메일 설정 담당자에게 넘김 |

## 4. 남은 일

- 12/17 아침 확인 끝: 수집기 경보 해제 · 01:30 백업 생성 · devops(02:10) · data3(02:30) 당겨 오기 성공.
- Swarm app 노드에 포트 방화벽 (`host-publish-firewall.sh`, node0 에만 설치돼 있다).
