# 겜누리 백업 전략 워크북 (2026-12-15 ~ 12-16 구축 기준)

12/15 저녁 ~ 12/16 에 **node0 · devops 의 매일 백업, 서로 다른 PC 에 사본, 복구 시험, DB 데이터 폴더 이전**을 만든 과정을 정리했다.
설계(왜 이렇게 하나 · RPO/RTO · 복구 판단)는 [`infra/backup/README.md`](../../../infra/backup/README.md), 복구 명령은 [`docs/runbooks/backup-restore.md`](../../runbooks/backup-restore.md) 가 기준이다.
이 문서는 **무엇을 어떤 순서로 설치했고, 무엇이 실제로 나왔고, 어디서 막혔는지**를 남긴다.

> PR: #144 · #147 (node0 백업) → devops 백업 → #159 (harbor.yml) → #161 · 실측 기록 (복구 시험) → #164 (`/DATA` · binlog · 훈련) → run-job `-T` → Swarm 준비.

---

## 0. 완성된 모습

```
01:30  node0   root crontab → node0-backup.sh → 서비스 DB 덤프 (/srv/gamenuri/backup/날짜, 7일)
01:40  node0   (일요일) gamenuri-restore-test.timer → 최신 백업을 버리는 DB 에 되살려 확인
01:50  devops  gamenuri-devops-backup.timer → Gitea · Harbor (/srv/backup/devops/날짜, 2일)
02:00  devops  gamenuri-backup-pull.timer → node0 백업을 당겨 옴 (/srv/backup/node0, 일 10 + 일요일 28일)
02:30  node0   gamenuri-backup-pull-devops.timer → devops 백업을 당겨 옴 (/srv/backup/devops, 일 7 + 일요일 28일)
```

| 항목 | 값 |
|---|---|
| node0 서비스 백업 | MariaDB 덤프 20MB · MongoDB 아카이브 약 360MB · 정제기 상태 2개 · `SNAPSHOT_AT` · `SHA256SUMS` (하루 약 393MB) |
| devops 백업 | `gitea-dump` 47MB · `gitea-db` 4MB · `harbor-db` 2.3MB · `keys` 12KB (Harbor secretkey · harbor.yml · 인증서) — 하루 52MB |
| 사본 방식 | **받는 쪽이 읽기 전용으로 당겨 온다.** 키는 받는 쪽만 갖고, 보내는 쪽 계정 `backup-pull` 은 `rrsync -ro` 로 백업 폴더 읽기만 · `from=` 으로 상대 IP 만 |
| DB 데이터 위치 (node0) | `/DATA/{mariadb-pr,mariadb-re,mongodb-pr,mongo-se1,mongo-se2,refiner-state,collector-state}` (bind 볼륨) |
| binlog | 보관 8일 (`--binlog-expire-logs-seconds=691200`) |
| 실측 | 복구 시험 50 ~ 61초 (MariaDB 14초 · MongoDB 24 ~ 26초), 부분 복구 14초, `/DATA` 이전 63초 |

**RPO / RTO 를 어떻게 정했나** (README 2장)
- 다시 만들 수 있나: 사용자 데이터는 못 만든다 → 가장 엄격. 가격 · 리뷰는 수집기 재실행 · Kafka 7일로 다시 채울 수 있다 → 24시간.
- 수집 주기: 가격 6시간 · 리뷰 하루 1번 → 그보다 자주 백업해도 건질 게 없다. 백업 시각은 가장 조용한 **01:00 ~ 02:00** 에서 01:30 (03:00 은 IGDB 수집과 겹쳤다).
- RTO 는 실측 복구 시간 + 판단 · 확인 시간. **지금 실제 RPO 는 전부 24시간** (사용자 데이터 5분은 binlog 연속 수집 = 선택 항목, 아직 안 함).

---

## 1. node0 매일 백업 + devops 사본 (12/15)

### 1.1 레포 (#144 · #147)
- 백업 시각 03:00 → **01:30** (`deploy/docker-stack.yml` 라벨).
- node0 백업 저장소를 Docker 볼륨 → 호스트 폴더 `/srv/gamenuri/backup` (render.py) — 호스트에서 다른 서버로 복사하려고.
- `infra/backup/node0-backup.sh`: `run-job.sh compose backup` 뒤 그룹 `backup-pull` 에 읽기 권한만 연다 (backup.sh 는 umask 077 로 root 전용 파일을 만든다).
- `infra/backup/devops/pull-node0.sh` + timer: devops 가 당겨 오고 `SHA256SUMS` 로 확인, 보관 정리.
- #147: 두 스크립트가 실행 권한 없이(100644) 들어가 고침. crontab 은 그래서 `/bin/bash <스크립트>` 로 부른다.

### 1.2 node0 (README 4.6)
1. 시간대 `Asia/Seoul` 확인, `/srv/gamenuri/backup` + `.backup-store` 표식.
2. 옛 Docker 볼륨 `gamenuri-compose_backup-store` 에 12/15 손 백업이 있었다 → 새 폴더로 `cp -a`, 체크섬 5개 OK 확인 뒤 볼륨 삭제 (사람이 실행).
3. 읽기 전용 계정 `backup-pull`, `authorized_keys` 에 devops 공개키:
   `restrict,from="192.168.0.240",command="/usr/bin/rrsync -ro /srv/gamenuri/backup" ssh-ed25519 …`
4. `sudo bash infra/backup/node0-backup.sh` 손 실행 → `node0 backup ok` → root crontab 한 줄
   `30 1 * * * /bin/bash /home/kevin/game-nuri/infra/backup/node0-backup.sh >> /var/log/gamenuri-backup.log 2>&1`

### 1.3 devops (README 4.6)
1. 계정 `gamenuri-backup`(nologin) · `/srv/backup/node0`(0750) · 키 생성 (공개키만 출력).
2. devops 는 `node0` 이름을 몰랐다 → `/etc/hosts` 에 `192.168.0.244 node0`.
3. 접속 확인: `rsync … backup-pull@node0:/` 는 목록이 나오고, `ssh backup-pull@node0 id` 는 `rrsync error: SSH_ORIGINAL_COMMAND does not run rsync` 로 **거절돼야 정상**.
4. 스크립트 · 유닛은 devops 에 레포가 없어 PC 에서 `scp` → `/usr/local/bin/gamenuri-backup-pull` · `/etc/systemd/system/`.
5. 손 실행: `pull ok 2026-12-15 (379M)` **22초** → timer 켬.

**devops 를 고른 이유**: backup VM 이 아직 없고, devops 는 node0 과 다른 PC 다. CI · Harbor 로 바쁘지만 하루 약 393MB 한 번이라 `IOSchedulingClass=idle` · `Nice=19` · `--bwlimit=20m` 로 충분히 비킨다. Windows 작업 스케줄러는 PC 가 꺼지면 빠지고 node0 과 같은 PC 일 수 있어 쓰지 않았다.

---

## 2. devops(Gitea · Harbor) 백업 + node0 사본 (12/16, README 4.7)

방향만 반대인 같은 구조. devops 디스크가 빠듯해(76 ~ 80%) **devops 에는 2일만** 두고 node0 이 가져간다.

| 파일 | 왜 |
|---|---|
| `gitea-dump.tar.gz` | 저장소 · 첨부 · `app.ini`(SECRET_KEY — 없으면 Actions Secrets 를 못 푼다) |
| `gitea-db.sql.gz` | 이슈 · PR · 리뷰 · 보호 규칙 (Postgres 로 바로 되살리기 쉬운 형식) |
| `harbor-db.sql.gz` | 프로젝트 · robot 계정 · 보관/불변 정책 |
| `keys.tar.gz` | Harbor `secretkey` · `harbor.yml` · 인증서, Gitea 인증서 · compose. **키 없이 Harbor DB 만 있으면 못 쓴다** |

설치 순서: devops 에 `backup-pull` 계정 · `/srv/backup/devops` → 스크립트 `scp` → 손 실행 → timer. node0 에 `gamenuri-backup` 계정 · 키 → devops `authorized_keys`(`from="192.168.0.244"`) → `pull-node0.sh` 를 그대로 쓰고 service 의 `Environment=` 로 받는 곳만 바꿈 → 손 실행 `pull ok 2026-12-16 (52M)` 4초 → timer.

---

## 3. 복구 시험 · 부분 복구 훈련 (12/16, README 7장)

`infra/backup/restore-test.sh` — 최신 node0 백업을 **버리는 컨테이너**(운영과 같은 MariaDB 10.11 · Mongo 8.0 이미지, `--network none`, 메모리 1g · 2g)에 되살리고 건수를 확인한 뒤 지운다. 운영 DB 서버는 건드리지 않는다 (`restore.sh` 의 임시 DB 는 운영 서버 안에 만든다).

| 실행 | 결과 |
|---|---|
| 12/16 13:23 첫 실행 (01:30 자동 백업 대상) | 전체 **50초** — MariaDB 14초 (테이블 29 · price_history 853,296) · MongoDB 26초 (960,031건) |
| 12/16 14:30 `--drill` (부분 복구 훈련 B1) | `wishlists` 18 → 0건(사고 흉내) → 임시 DB `gamenuri_restore` → `INSERT IGNORE … SELECT` 로 18건 · **체크섬 같음, 14초**. 전체 61초 |

- MongoDB 가 12/14 리허설(83초)보다 빠른 것은 복제본 세트가 아닌 단독 서버라서.
- timer 는 매주 일 01:40. 발표 전(12/18) 자동 실행이 없는 것은 손 실행 결과로 대신한다 (매일로 바꾸는 안은 하지 않음).
- 훈련을 운영 DB 에서 하지 않은 이유: `INSERT IGNORE` 가 백업 뒤에 사용자가 지운 찜을 되살리고, 임시 DB `DROP` 도 필요해진다.

---

## 4. DB 데이터를 `/DATA` 로 + binlog 보관 (12/16, README 3.6)

**왜**: named volume 은 `docker volume rm` · `prune` 한 번에 DB 가 사라진다 (G1). binlog 는 보관 기간이 없어 디스크가 계속 찬다 (G3). 둘 다 DB 재시작이 필요해 한 번에 했다.

**방식**: 서비스 정의는 그대로, 볼륨 **정의만** "local 드라이버 + bind 옵션" 으로 (`render.py` `COMPOSE_BIND`). 볼륨을 지워도 폴더는 남는다. 새 볼륨 이름을 `…-bind` 로 바꿔 옛 볼륨과 부딪히지 않게 하고, **옛 볼륨은 되돌리기용으로 남겼다** (12/23 이후 사람이 삭제).

```bash
python deploy/targets/render.py compose
sudo bash infra/backup/node0-bind-migrate.sh            # 계획: 볼륨 7개 9.2GB, 디스크 여유 21GB
sudo bash infra/backup/node0-bind-migrate.sh --apply    # 수집 job 잠금 → 6개 서비스 멈춤 → rsync -aHAX → up -d --no-deps
```

| 확인 | 결과 |
|---|---|
| 걸린 시간 | **63초** (9.2GB 복사 포함, 그동안 DB 멈춤) |
| 복제 | MariaDB replica(server_id 2) 연결 · Mongo PRIMARY 1 · SECONDARY 2 |
| binlog | `binlog_expire_logs_seconds = 691200` |
| 서비스 | `/api/health` 전부 ok |
| 마운트 | `docker inspect` 에는 `/var/lib/docker/volumes/…-bind/_data` 로 보인다 (Docker 가 `/DATA/…` 를 그 자리에 붙인다). 실제 위치는 `findmnt` |

**파일 복사 vs 덤프**: 덤프(논리)는 DB 가 켠 채로 한 시점 스냅샷을 주지만 다시 넣어야 쓰고, 계정 · 복제 위치 · binlog · 복제본 세트 설정이 빠진다. 데이터 폴더를 옮기는 이번 일은 파일 복사(물리)가 맞고, 그건 DB 가 멈춰 있어야 시점이 섞이지 않는다.

---

## 5. Swarm 준비 (12/16, README 3.7)

Swarm 은 아직 구축 전 → 옮길 것 없이 **처음부터 `/DATA` 바인드로** 시작한다.
- `render.py` `SWARM_BIND`: data1(mariadb-pr · mongodb-pr) · data2(mongo-se1) · data3(mariadb-re · mongo-se2 · refiner-state). render 때 `swarm.data-dirs` 생성.
- `deploy/targets/prepare-data-dirs.sh swarm`: 첫 배포 전에 manager 에서 한 번 → 노드마다 ssh + root 컨테이너로 폴더 (노드 sudo 불필요). refiner 는 `app` 계정 `100:101`.
- collector-state 는 Swarm 에서 named volume 그대로: 수집기가 app1 · app2 중 아무 데서나 떠 상태가 노드마다 따로 — 폴더만 옮겨서는 안 풀리는 별개 문제.
- binlog · 01:30 백업 · data3 백업 폴더는 stack · render.py 에 이미 들어 있다.
- **구축 뒤 확인 (12/16 밤)**: 6개 모두 `/DATA/…` 바인드, 백업은 data3 `/srv/gamenuri/backup` 에 226MB (손 실행). 값과 표는 `WORKBOOK-swarm-구축.md` 2장.

---

## 6. 겪은 문제

| 증상 | 원인 | 해결 |
|---|---|---|
| devops 백업 첫 실행 `harbor-db 덤프에 project 테이블이 없다` (`gzip: stdout: Broken pipe`) | `zcat \| grep -q` — grep 이 찾자마자 끝나 zcat 이 Broken pipe → `pipefail` 로 실패 처리. 로컬 시험은 덤프가 한 줄이라 안 드러남 | `grep -c … >/dev/null` (끝까지 읽음). 3백만 줄로 재현 · 확인 |
| 키 묶음에 `harbor.yml` 없음 | 실제 위치가 `/opt/harbor/harbor/harbor.yml` (설치 폴더) | 경로 수정 + 같은 폴더 `docker-compose.yml` 도 넣음 |
| `/DATA` 이전 직전 백업 실패 `mount /DATA/refiner-state … no such file` | render 하자마자 backup 도 새 bind 볼륨을 쓰는데 폴더는 이전해야 생긴다 | 이전 뒤 다시 백업 — 옛 볼륨이 직전 상태 사본이라 데이터 위험은 없었다 |
| `node0-backup.sh \| tail -1` 이 끝나지 않음, Ctrl+C · `kill` 도 안 먹음 | `docker compose run` 이 터미널을 잡으려다 파이프 때문에 포그라운드가 아니어서 **일시정지(T)**. 마지막 권한 단계가 안 돌아 devops 가 못 읽을 뻔함 | `kill -9` → 권한 손으로 → `run-job.sh` 에 `run -T … </dev/null`. 이후 같은 명령이 끝까지 돌아옴. cron 은 터미널이 없어 원래 괜찮았다 |
| PC · node0 `git pull` 이 `Authentication failed` | Gitea 계정에 비밀번호 대신 토큰이 필요 | repository **읽기 전용** 토큰 `node0-pull` 을 만들어 Password 자리에 (저장하지 않음) |
| devops 에서 백업 폴더 `ls` 가 `Permission denied` / `No such file` | 폴더가 0750 전용 계정 소유. `*` 는 kevin 셸이 펼친다 | `sudo sh -c 'ls …/*/'` |

---

## 7. devops 로그 · 설치 파일 — 백업 대상이 아닌 것 (12/17)

devops 디스크를 정리하면서 확인한 것. 정리 내용은 [`인프라-변경기록-2026-12-17.md`](인프라-변경기록-2026-12-17.md) 5장.

| 대상 | 백업 | 잃으면 |
|---|---|---|
| journal (`act_runner` · 백업 · 캐시 정리 등) | **하지 않는다.** VM 디스크에 14일 (상한 2G) | 지난 작업 · 장애 로그를 볼 수 없다. 서비스 복구에는 지장 없음 |
| Harbor 설치 파일 · Harbor 이미지 | 하지 않는다 (4.7 묶음에 없음) | `harbor-offline-installer-v2.15.5.tgz` 를 다시 내려받는다 |
| Trivy DB (CI · Harbor 스캐너) | 하지 않는다 | 다시 내려받는다 |

- **devops 로그는 Loki 로 가지 않는다.** Alloy 는 Swarm 노드에만 뜨고(devops 는 Swarm 밖), 설정도 컨테이너 로그만 읽는다. 모니터링에 가는 것은 Gitea · Harbor 생존 확인과 node-exporter 지표 설정뿐이다.
- journal 을 파일 백업에 넣지 않은 이유: 복구에 필요한 데이터가 아니고, 접속 기록이 섞인 사본이 늘어난다. VM 을 잃은 뒤에도 원인을 봐야 하면 Loki 로 보내는 쪽이 맞다 (devops 에 Alloy + journal 수집 + 네트워크 허용, 모니터링 담당과 결정).
- 설치 파일 `.tgz` 를 지운 뒤 devops 에는 `/opt/harbor/harbor/harbor.v2.15.5.tar.gz` 만 남는다. **VM 을 통째로 잃으면 이것도 없어지므로** 복구 때 `.tgz` 를 내려받을 인터넷 연결이 필요하다.

---

## 8. 매일 확인 · 남은 일

```bash
# node0
sudo tail -2 /var/log/gamenuri-backup.log; journalctl -u gamenuri-backup-pull-devops -n 2 --no-pager
sudo cat /srv/gamenuri/backup/.restore-test          # 마지막 복구 시험
# devops
journalctl -u gamenuri-devops-backup -u gamenuri-backup-pull -n 4 --no-pager
```

| 언제 | 할 일 |
|---|---|
| ~~12/17 아침~~ | **확인 12/17**: devops 백업이 01:50 에 처음 자동으로 돎 (`devops backup ok 2026-12-17 (57M)`). node0 은 12/16 16:4x 에 내려(마지막 사본 16:36, node0 워크북 13장) devops 02:00 당겨 오기는 접속 실패가 정상 — node0 쪽 세 작업은 node0 · Swarm 을 켠 뒤 확인 |
| ~~12/17 아침~~ | **확인 12/17**: Swarm 01:30 예약 백업이 처음 자동으로 돎 (data3 `/srv/gamenuri/backup/2026-12-17`) |
| ~~12/17 아침~~ | **확인 12/17**: 서로 당겨 오기가 예약 시각에 성공 — devops `gamenuri-backup-pull-swarm` 02:10 · data3 `gamenuri-backup-pull-devops` 02:30 |
| 12/23 이후 | node0 옛 볼륨 7개 삭제 (이름은 README 3.6) — 사람이 확인하고 실행 |
| 안 하기로 함 | 외부(USB) 암호화 사본 — 두 서버 동시 손실 대비지만 사람이 매주 꽂아야 한다. 코드는 GitHub 미러가 다른 장소에 있다 |
| 선택 (필요해지면) | binlog 연속 수집 → 시점 복구(PITR, 사용자 데이터 RPO 5분) · ES `clickstream` 스냅샷 · devops 백업 · 사본 · 복구 시험 실패 경보 (지금은 `systemctl --failed` 에만 남는다) |
