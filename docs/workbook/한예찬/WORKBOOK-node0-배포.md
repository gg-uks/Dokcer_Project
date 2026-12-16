# node0 (Compose · Single) 배포 워크북 (2026-12-14)

node0 VM 한 대에 겜누리 전체 스택을 docker compose 로 띄운 과정이다. 처음부터 따라 하면 같은 결과가 나오도록 실제로 한 순서대로 적었다.
설정 파일과 명령의 기준은 `deploy/targets/README.md` (Compose 절)이다. 이 문서는 그 절차를 실제로 돌린 기록과 겪은 문제를 남긴다.

## 0. 완성된 모습

| 항목 | 값 |
|---|---|
| VM | node0 · `192.168.0.244` (app1 과 같은 IP — **둘 중 하나만 켠다**) · 8 vCPU · 12GiB · Ubuntu 26.04 · Docker 29.10.1 · Compose v5.8.1 |
| 프로젝트 이름 | `gamenuri-compose` |
| 이미지 | Harbor `gamenuri/*:sha-a33492f` (main 빌드 9개) + `dockerhub/*` 프록시 캐시 — 28개 |
| 서비스 | 52개 중 상시 41개. 나머지 11개(수집기 8 · `connect-apply` · `backend-alerts` · `backup`)는 정해진 시간에만 도는 작업이라 `up -d` 로 켜지지 않는다 |
| 접속 | `http://192.168.0.244:8081` · `:8082` (frontend 1 · 2). HTTPS(HAProxy)는 아직 없다 |
| 확인 | `/api/health` → `db_write` · `db_read` · `valkey` · `es` 모두 `ok`, 커넥터 25개 RUNNING |
| 걸린 시간 | 이미지 pull 약 5분 · `up -d` 1분 · `post-deploy.sh` 약 3분 |

## 1. node0 사전 확인 (읽기만)

```bash
hostname; ip -4 -br addr                          # node0 · 192.168.0.244
docker --version; docker compose version
free -h; nproc; df -h /
grep gamenuri /etc/hosts                          # 192.168.0.240 harbor… git…
curl -I https://harbor.gamenuri.internal:8443     # -k 없이 200
sysctl vm.max_map_count                           # 262144 (Elasticsearch)
```

## 2. 준비 (처음 한 번)

### 2-1. Gitea 인증서 (내부 CA)
Harbor 는 자체 서명 인증서라 VM 워크북 6-2 에서 이미 등록했지만, **Gitea 는 내부 CA 로 서명돼 있어 따로 등록**해야 clone 이 된다.
```bash
scp kevin@192.168.0.240:/opt/ca/ca.crt /tmp/gamenuri-ca.crt      # ca.crt 만. ca.key 는 절대 옮기지 않는다
sudo cp /tmp/gamenuri-ca.crt /usr/local/share/ca-certificates/gamenuri-ca.crt
sudo update-ca-certificates                                       # 1 added
curl -I https://git.gamenuri.internal:3000/                       # -k 없이 200
```
Swarm 에서는 레포가 필요한 곳(배포 명령을 실행하는 manager)에만 등록하면 된다. 워커는 Harbor 인증서만 있으면 된다.

### 2-2. 레포 · 렌더링
```bash
sudo apt install -y python3-venv
git clone https://git.gamenuri.internal:3000/gamenuri/docker-project.git ~/game-nuri && cd ~/game-nuri
python3 -m venv .venv && . .venv/bin/activate && pip install -r deploy/targets/requirements.txt
python3 deploy/targets/render.py compose          # … 52 services
grep -n "8081\|8082" deploy/targets/compose.generated.yml    # 192.168.0.244:8081 · :8082
```
- Gitea 로그인은 **영문 입력 상태**에서. 한글 상태로 치면 아이디 앞에 보이지 않는 글자가 붙어 `Authentication failed` 가 난다.
- `python` 이 아니라 `python3`. venv 는 레포 안(`cd` 뒤)에서 만든다.

### 2-3. 비밀 파일 · `.env.compose`
비밀 파일을 먼저 만든다 (`MONGO_EXPORTER_URI` 가 비밀 파일의 값을 쓴다).
```bash
cd ~/game-nuri/deploy
sudo python3 targets/prepare-compose-secrets.py   # Secrets prepared; no values printed. (파일 36개)

cp .env.example .env.compose && chmod 600 .env.compose
s(){ if grep -q "^$1=" .env.compose; then sed -i "s|^$1=.*|$1=$2|" .env.compose; else echo "$1=$2" >> .env.compose; fi; }
s REGISTRY harbor.gamenuri.internal:8443
s HUB harbor.gamenuri.internal:8443/dockerhub
s TAG sha-a33492f
s ES_VERSION 8.19.26
s KAFKA_CLUSTER_ID "$(python3 -c 'import uuid,base64;print(base64.urlsafe_b64encode(uuid.uuid4().bytes).decode().rstrip("="))')"
s PUBLIC_BASE_URL http://192.168.0.244:8081
s COOKIE_SECURE false                             # HTTPS 가 없어서. HAProxy 를 붙이면 true
s MONGO_EXPORTER_URI "$(sudo cat .secrets-compose/mongo_exporter_uri)"
grep -E '^[A-Z_]+=$' .env.compose | cut -d= -f1   # 빈 항목 이름만 (값은 출력하지 않는다)
```
- 12/14 에 비어 있던 것: `GOOGLE_CLIENT_ID`(구글 로그인) · `TWITCH_CLIENT_ID`(IGDB 수집) · `SMTP_USER`(메일). 비어 있으면 그 기능만 안 되고 나머지는 뜬다.
- 외부 API 키(Gemini · Steam 등)는 비밀 파일에 `local-dummy` 로 들어간다 → 수집기 · AI 만 실패한다.
- `.env.compose` 는 비밀번호가 들어 있으니 `cat` 하지 않는다 (git 에는 `.gitignore` 로 안 올라간다).

### 2-4. Harbor 로그인 (pull 전용 로봇)
```bash
sudo docker login harbor.gamenuri.internal:8443 -u 'robot$gamenuri+deploy'    # 작은따옴표 필수
```
- 비밀 폴더가 root 전용이라 compose 를 `sudo` 로 돌린다 → 로그인도 root 로 한다.
- 12/14 에 deploy 로봇 secret 을 잃어버려 **Harbor → gamenuri → 로봇 계정 → deploy 선택 → 작업 → 시크릿 새로고침** 으로 다시 받았다. deploy 는 아직 어디서도 안 써서 영향이 없었다.
  **`+ci` 는 새로고침하지 않는다** (CI 가 Gitea Secrets 의 값으로 push 중 — 바꾸면 CI 가 깨진다).

## 3. 띄우기

```bash
cd ~/game-nuri
C="sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose -f deploy/targets/compose.generated.yml"
$C config --quiet 2>&1 | grep -v 'variable is not set'; echo "config exit=${PIPESTATUS[0]}"   # 0
$C pull 2>&1 | grep -v 'variable is not set' | tail -20                                        # 약 5분
$C up -d 2>&1 | grep -v 'variable is not set' | tail -15
```
`variable is not set` 경고는 Swarm 에서만 쓰는 변수(`CFG_*` 등)라 무시한다.

1~2분 뒤:
```bash
$C ps -a --format 'table {{.Service}}\t{{.Status}}' 2>/dev/null | grep -Ei 'restart|exit|unhealthy|starting'
$C ps -q 2>/dev/null | wc -l                     # 41
```
이 시점에는 백엔드 5개(`*-svc`)가 `unhealthy` 인 것이 정상이다 (DB 계정이 아직 없다).

## 4. 초기화 (`post-deploy.sh`)

```bash
sudo COMPOSE=1 ./deploy/post-deploy.sh
```
| 단계 | 정상 출력 |
|---|---|
| 1. MongoDB | `rs0 초기화`(또는 `이미 있음`) · `+ gamenuri_connect` 등 계정 4개 · `건너뜀 … 컬렉션이 아직 없음`(데이터가 없어서 정상) |
| 2. MariaDB | `= 테이블 29개` |
| 3. Elasticsearch | `✔ kibana_system · 인덱스 4 · …` |
| 4. Kafka | `Created topic …` 29개 + 목록. 토픽마다 나오는 `WARNING: … period ('.') or underscore ('_')` 는 무시 (토픽 이름은 계약이라 바꾸지 않는다) |
| 5. Connect | 커넥터 25개 `등록` → 모두 `RUNNING`. 가장 오래 걸린다 |
| 끝 | `✔ 완료.` |

여러 번 실행해도 결과가 같다. 중간에 실패하면 다시 실행한다.

## 5. 확인

```bash
curl -s -o /dev/null -w "frontend1 %{http_code}\n" http://192.168.0.244:8081/    # 200
curl -s -o /dev/null -w "frontend2 %{http_code}\n" http://192.168.0.244:8082/    # 200
curl -s http://192.168.0.244:8081/api/health; echo                              # "status":"ok" …
```
PC 브라우저에서 `http://192.168.0.244:8081` → 겜누리 화면. 데이터를 아직 안 넣어서 목록은 비어 있다.

## 6. 겪은 문제

| 증상 | 원인 | 조치 |
|---|---|---|
| `git clone` 이 `certificate signer not trusted` | node0 에 내부 CA(Gitea 서명) 미등록 | 2-1 |
| `ensurepip is not available` | `python3-venv` 미설치 | `sudo apt install -y python3-venv`, 홈에 반쯤 생긴 `~/.venv` 삭제 |
| `Password for 'https://%E3hahnka@…'` · `Authentication failed` | 한글 입력 상태로 아이디 입력 | 영문으로 바꿔 다시 |
| `ssh app1` 에서 `This host key is known by … node0` | node0 이 켜진 상태에서 app1 으로 접속 → node0 키가 app1 이름으로 저장 | `ssh-keygen -R app1`. 이 문구가 나오면 `yes` 하지 않는다 (PC `~/.ssh/config` 에 `HostKeyAlias` 로 둘을 구분) |
| `post-deploy.sh` 가 1단계 `mongosh` 에서 멈추고 `Ctrl+C` 도 안 먹음 | `docker exec -i` 가 터미널 입력을 기다림 | 다른 창에서 `sudo pkill -f post-deploy.sh` → `< /dev/null` 로 다시 실행. **스크립트를 고쳐 이제는 그냥 실행해도 된다** |
| `ps` 에 MongoDB root 비밀번호가 보임 | 스크립트가 비밀번호를 명령줄 인자로 넘김 | 스크립트 수정: 관리자 비밀번호는 컨테이너 안 `/run/secrets` 에서, 새 계정 비밀번호는 표준 입력으로만. node0 은 시험 환경이라 비밀 재발급은 하지 않았다 |
| deploy 로봇 secret 을 모름 | 메모장에 적어 둔 것이 사라짐 | 2-4 의 시크릿 새로고침. 새 값은 비밀번호 관리자에 |

## 7. 데이터 복원 리허설 (12/14)

마이그레이션 백업(`D:\gamenuri-migration\backup-final\2026-12-07`)을 node0 운영 DB 에 넣었다.
절차 · 기준 건수 · 겪은 문제는 `docs/runbooks/backup-restore.md`. 이제는 `deploy/restore.sh --live` 한 번으로 한다.
결과: MariaDB games 1,000 · price_history 728,929 · MongoDB reviews 462,069 · ES 가 MongoDB 와 같은 건수. 사이트에 목록 · 검색이 보인다.
PC 수집분(`collected/`) replay 는 아직 — 정제기 상태 저장(볼륨 · `PRICE_STATE_PATH`)을 먼저 고친다.

## 8. 정제기 상태 파일 넣기 (12/14)

> 12/15 이후 백업은 `restore.sh --live` 가 백업 폴더의 `refiner-state/` 로 자동으로 한다. 아래는 그 전 백업(마이그레이션 `2026-12-07`)용.

replay 전에 옛 정제기의 상태(지난 가격 · 배운 게임 ID 대응표)를 `refiner-state` 볼륨에 넣는다.
없으면 모든 가격을 처음 본 것으로 보고 `price_history` 에 한 줄씩 더 쌓인다. **`raw.*` 가 비어 있을 때** 넣는다 (정제기가 덮어쓰기 전에).
```powershell
scp -r D:\gamenuri-migration\refiner-state node0:~/          # PC 에서
```
```bash
C="sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose -f deploy/targets/compose.generated.yml"
$C up -d refiner                                              # 볼륨을 붙여 다시 만든다
for f in refiner_id_map.json refiner_last_prices.json; do
  $C cp ~/refiner-state/var/lib/game-nuri/$f refiner:/state/$f
done
$C restart refiner
$C logs --tail 3 refiner          # "대응표 itad 1000, steam 1036, alias 1571" 이면 읽은 것
```
- 넣은 파일은 kevin(1000) 소유로 남지만 괜찮다. 정제기는 임시 파일에 쓰고 바꿔 끼우므로 **폴더(`/state`, app 소유)에 쓰기 권한만 있으면 된다**.
  확인: `$C exec -T refiner sh -c 'touch /state/.w && rm /state/.w && echo 쓰기 OK'`
- 컨테이너 안에서 `chown` 은 안 된다 (`cap_drop: ALL` → root 도 `Operation not permitted`). 필요 없으니 하지 않는다.

## 9. PC 수집분 replay 리허설 (12/14 ~ 12/15)

PC 임시 수집기가 모은 zip(`D:\gamenuri-migration\collected\`, 백업 시각 `2026-12-07T05:50:47Z` 이후)을 node0 Kafka `raw.*` 로 다시 보냈다.
- 옮기기: PC 에서 `collected/` · `tools/` 를 tar 로 묶어 `scp` → node0 `~/migration/` 에 풀었다 (약 270MB).
  처음 실패는 tar 문제가 아니라 풀 폴더를 잘못 잡은 것이었다.
```bash
# node0 — 정제기 이미지로 일회용 컨테이너를 띄워 Kafka 망에 붙인다
IMG=$(docker inspect -f '{{.Config.Image}}' gamenuri-compose-refiner-1)   # compose images 는 비어 나온다
docker run --rm --network gamenuri-compose_kafka-net -u "$(id -u):$(id -g)" \
  -v ~/migration:/m -w /m/tools --entrypoint python "$IMG" \
  replay.py --collected /m/collected --checkpoint /m/replay-checkpoint.json \
  --bootstrap kafka1:9092,kafka2:9092,kafka3:9092
```
- `--since` 기본값이 백업 시각(`2026-12-07T05:50:47Z`)이다. 최종 replay 에는 `--exclude-kind player_count` 를 붙인다 (`docs/decisions.md` 12-14).
- 결과: **265,916건 전송, 실패 0.** checkpoint 는 node0 `~/migration/` 에만 둔다 (최종 replay 는 처음부터 보낸다).
- 정제는 약 1%/분. 진행은 consumer group lag 대신 `logs --tail` 로 본다 (lag 조회는 느리다).
- 검증 (`D:\gamenuri-migration\tools\verify.md` 2장, `deploy/lib/stack-exec.sh` 의 `mdb` 로):

| 항목 | 결과 |
|---|---|
| `player_counts` | 332,000 → **506,000** (+174,000). 12-06 00시 ~ 12-14 11시 UTC **매시간 1000게임**, 경계(12-07 05시) 포함 빈 시간 없음 |
| `prices_current` 최신 시각 | ITAD 판매처 모두 12-14 09:15Z, 다나와 11:51Z = PC 마지막 회차 |
| 같은 줄 두 번 (재처리 흔적) | 1건 (at-least-once 재전달 수준) |
| `price_history` 연속 같은 가격 | 2,535건. ITAD 판매처는 12-12 에서 끊김 = 주간 `itad-history`(최근 14일 재수집)가 겹친 것. VM 운영 때와 같고 Backend 가 조회할 때 합친다. 다나와 61건은 한 게임에 상품 번호 여럿으로 추정 |
| node0 수집기 | 안 돌았음 (crontab 없음, `jobs` 프로필 컨테이너 없음, `raw_itad` 회차당 999건 그대로) |

- node0 수집기 cron(`deploy/targets/compose.generated.cron`)은 **일부러 설치하지 않는다.** PC 임시 수집기가 계속 모으고 있어서, 둘 다 돌면 같은 회차가 두 번 들어간다.
  켜는 순서는 마이그레이션 계획 A: PC 수집 끄기 → 남은 zip replay → 새 수집기 켜기.

## 10. 백업 확인 (12/15)

새 백업(정제기 상태 · `SNAPSHOT_AT` · `SHA256SUMS` 포함, #105)을 node0 에서 한 번 손으로 돌렸다.
운영 중인 컨테이너는 그대로 두고 **백업 job 하나만** 새 이미지로 실행한다.
```bash
cd ~/game-nuri && git pull --ff-only && python deploy/targets/render.py compose
# backup-store 볼륨은 backup job 이 처음 뜰 때까지 없다 (job 은 up -d 로 안 뜸) → Compose label 을 달아 만들고 표식을 넣는다
sudo docker volume create \
  --label com.docker.compose.project=gamenuri-compose \
  --label com.docker.compose.volume=backup-store \
  gamenuri-compose_backup-store
sudo touch /var/lib/docker/volumes/gamenuri-compose_backup-store/_data/.backup-store   # 없으면 backup.sh 가 일부러 실패
sudo TAG=sha-fcc3907 ./deploy/targets/run-job.sh compose backup; echo "rc=$?"         # TAG 는 이번 실행만 덮어씀
D=$(sudo sh -c 'ls -d /var/lib/docker/volumes/gamenuri-compose_backup-store/_data/20??-??-?? | tail -1')
sudo sh -c "cd $D && cat SNAPSHOT_AT && sha256sum -c SHA256SUMS"
```
| 항목 | 결과 |
|---|---|
| 실행 | `rc=0`, **약 1분** (KST 11:53 → 11:54) |
| `mariadb.sql.gz` · `mongo.archive.gz` | 19MB · 376MB |
| `refiner-state/` | `refiner_last_prices.json` 568KB · `refiner_id_map.json` 121KB |
| `SNAPSHOT_AT` | `2026-12-15T02:53:48Z` (폴더 이름은 KST 날짜 `2026-12-15`) |
| `SHA256SUMS` | 5개 모두 OK · 파일은 전부 `600 root` |

- 이 폴더 하나로 `restore.sh --live <폴더>` → `replay.py --since <SNAPSHOT_AT>` 하면 이 시각 상태로 되돌린다 (`infra/backup/README.md` 8.9).
- 백업은 **node0 디스크 안에만** 있다 (볼륨). node0 가 망가지면 같이 잃는다 → 다른 곳으로 옮기는 방법은 남은 일.
- 크기 기준: 1회 약 400MB → 7일 보관이면 약 2.8GB.

## 11. 1.0.0 으로 다시 띄우기 (12/15)

첫 정식 버전 `1.0.0`(9개 이미지, 커밋 `26b4faa`, `docs/runbooks/release-tags.md`)으로 바꿨다. 이미지별 태그(#110)가 들어간 뒤 처음 띄운 것이다.

```bash
cd ~/game-nuri && git pull --ff-only
. .venv/bin/activate && python3 deploy/targets/render.py compose      # 52 services
grep '^TAG=' deploy/.env.compose                       # 이전 값 기록: TAG=sha-a33492f
sed -i 's|^TAG=.*|TAG=1.0.0|' deploy/.env.compose
grep '^[A-Z_]*_TAG=' deploy/.env.compose               # 이미지별 태그가 남아 있지 않은지 (없어야 함)
C="sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose -f deploy/targets/compose.generated.yml"
$C --profile jobs config --images 2>/dev/null | grep gamenuri/ | sort | uniq -c   # ES · Kibana 빼고 모두 :1.0.0
$C pull 2>&1 | tail -5
$C up -d 2>&1 | grep -v 'variable is not set' | tail -15
```

확인 (1~2분 뒤. 바로 하면 `health: starting` 이라 `000` 이 나온다):

```bash
$C ps --format 'table {{.Service}}\t{{.Status}}' | grep -E 'starting|unhealthy|Restarting|Exit'   # 비어 있어야
B=http://192.168.0.244:8081/api        # frontend 는 localhost 가 아니라 LAN 주소에만 열려 있다
curl -s -o /dev/null -w '%{http_code}\n' $B/health
curl -s -o /dev/null -w '%{http_code}\n' $B/games/popular
sudo docker exec gamenuri-compose-connect-exporter-1 sh -c 'curl -s "$KAFKA_CONNECT_URL/connectors?expand=status"'
```

| 항목 | 결과 |
|---|---|
| 다시 만들어진 것 | 우리 이미지를 쓰는 서비스(백엔드 5 · frontend 2 · 정제기 · connect · monstache · ai-monitor · cadvisor · ops-tools 계열)와 ES · Kibana(Kibana 는 `8.19.26-wolfi.1` 을 이번에 처음 받음). Kafka · DB · 모니터링은 그대로 (Up 19 hours) |
| 이미지 | 9종 모두 `:1.0.0` |
| 정제기 | `refiner:1.0.0`, 메모리 제한 256M 적용 (`268435456`). 시작 로그에 대응표 itad 1000 · steam 1036 · alias 1571 — 상태 파일 그대로 읽음 |
| 컨테이너 | `starting · unhealthy · Restarting · Exit` 없음 |
| 입구 | frontend 8081 · frontend2 8082 → 200 |
| API | `/api/health` · `/api/games/popular` · `/api/games/1877/prices` · `/api/games?q=elden` → 모두 200 (`/api/games/1/prices` 는 404 — 1번 게임이 없어서. IGDB ID 기준) |
| 커넥터 | 25개 모두 RUNNING (task 포함). 시작 직후 `Connection refused` 로그는 있었지만 1분 뒤 0건 |

되돌릴 때: `sed -i 's|^TAG=.*|TAG=sha-a33492f|' deploy/.env.compose` → `$C up -d`.
이미지 하나만 바꿀 때: `.env.compose` 에 `BACKEND_TAG=1.0.1` 처럼 한 줄 넣거나 `sudo BACKEND_TAG=1.0.1 docker compose … up -d` (명령줄이 우선).

## 12. 남은 일

- 백업 사본을 node0 밖으로 → **devops 가 매일 02:00 당겨 감** · 매일 백업 01:30 은 root crontab 에 backup 한 줄 (12/16 부터 수집기 일정 8줄도 같은 crontab — `인프라-변경기록-2026-12-16.md`) — `infra/backup/README.md` 4.6

- HTTPS 입구 (HAProxy — `deploy/targets/haproxy.cfg` 에 옛 주소가 남아 있다) → 그 뒤 `COOKIE_SECURE=true`
- 되돌리기 시험: 다음 릴리스(예: `backend/1.0.1`)가 나오면 그 이미지만 올렸다가 `BACKEND_TAG=1.0.0` 으로 되돌리고 걸린 시간을 잰다 (전체는 `TAG=sha-a33492f` 로)
- 자동 배포: CI 가 node0 에 SSH 로 `git pull` → `render.py` → `TAG` 변경 → `pull` → `up -d` → `post-deploy.sh` → 헬스체크 · 실패 시 이전 TAG

## 13. 내리기 · 다시 올리기 (12/16)

Swarm 으로 넘어가려고 **12/16 16:4x KST 에 node0 를 내렸다.** node0 과 Swarm 은 IP(.244)가 같아 동시에 켜지 않는다.

내리기 전에 한 것:

| 순서 | 명령 | 결과 |
|---|---|---|
| 1 | node0 `sudo /bin/bash ~/game-nuri/infra/backup/node0-backup.sh` | 마지막 백업 |
| 2 | devops `sudo systemctl start gamenuri-backup-pull` | `/srv/backup/node0/2026-12-16/SNAPSHOT_AT` = `2026-12-16T07:36:28Z` (16:36 KST) — Swarm 은 이 사본으로 복원한다 |
| 3 | node0 `docker compose … down` (`-v` 없이) → `sudo poweroff` | 컨테이너 41개 · 네트워크 제거. 볼륨 · `/DATA` 는 그대로 |

```bash
cd ~/game-nuri/deploy/targets
docker compose --project-name gamenuri-compose --env-file ../.env.compose -f compose.generated.yml down
sudo poweroff
```

**다시 올릴 때** (Swarm 이 꺼져 있을 때만):

```bash
cd ~/game-nuri/deploy/targets
docker compose --project-name gamenuri-compose --env-file ../.env.compose -f compose.generated.yml up -d
```

- restart 정책이 `unless-stopped` 라 `down` 으로 내린 컨테이너는 부팅해도 저절로 뜨지 않는다 → 위 `up -d` 가 꼭 필요하다. `post-deploy.sh` 는 다시 돌릴 필요 없다 (DB · 커넥터 설정은 데이터에 남아 있다).
- 노출 포트 방화벽(`GAMENURI_PUBLISH`)은 `gamenuri-publish-firewall.service` 가 Docker 와 같이 켜져 다시 건다 (12/16 설치, `docs/runbooks/auto-deploy.md`). devops 에서 `curl -m 5 -o /dev/null -w '%{http_code}\n' http://192.168.0.244:8081/nginx-health` 가 200 이면 자동 배포 대상으로 잡힌다.
- 꺼져 있는 동안: node0 01:30 백업 · 02:30 devops 당겨 오기는 안 돈다 (02:30 timer 는 `Persistent` 라 켜면 바로 한 번). devops 02:00 node0 당겨 오기는 접속 실패로 남는다 — 예상된 실패.
- 수집 cron 은 지우지 않았다. 다시 켜면 node0 자기 DB 에만 쌓인다 (`인프라-변경기록-2026-12-16.md` 2장).

### 13.1 다시 올리기 시험 (12/16 17:0x)

| 항목 | 결과 |
|---|---|
| 방화벽 | 부팅 뒤 `gamenuri-publish-firewall` active, `.240` RETURN 2줄 (8081 · 8082) — 손대지 않아도 걸림 |
| `up -d` | 28초. 1분 안에 모두 healthy (ES 가 가장 늦음) |
| API | `/api/health` · `/api/games/popular` → 200 |
| 커넥터 | 상태 56개 모두 RUNNING (커넥터 + task) |
| 자동 배포 감지 | devops → `:8081/nginx-health` 200 |
| **haproxy** | **처음엔 실패** — 아래 두 문제를 고친 뒤 `https://gamenuri.store/api/health` → 200 |

겪은 문제 (한 번만 고치면 된다):

| 증상 | 원인 | 해결 |
|---|---|---|
| `haproxy` 컨테이너 `failed to bind host port 192.168.0.244:80: address already in use` | VM 에 직접 설치한 haproxy(`haproxy.service`)가 `enabled` 라 부팅 때 먼저 80 · 443 을 잡음. 그동안 입구는 이 VM haproxy 가 맡고 있었고 컨테이너 haproxy 는 node0 에서 한 번도 뜬 적이 없었다 | `sudo systemctl disable --now haproxy` |
| 그 뒤 `haproxy` 가 `Restarting (1)` 반복, 로그 `no SSL certificate specified for bind ':443'` | `deploy/.tls/gamenuri.store.pem` 파일이 없어 **Docker 가 같은 이름의 빈 폴더를 만들어** 넣음 | `sudo rmdir ../.tls/gamenuri.store.pem` → VM haproxy 가 쓰던 `/etc/haproxy/certs/gamenuri.store.pem` 을 `install -m 644` 로 복사, `.tls` 는 700 (`deploy/targets/README.md` 1단계) → `up -d --force-recreate haproxy` |

Swarm 의 입구는 gw1 의 HAProxy 라 이 두 문제와 상관없다.
