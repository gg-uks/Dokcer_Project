# 겜누리 백업 복원 절차 (런북)

> 담당: 한예찬 (백업). 원칙과 판단 흐름은 `infra/backup/README.md` 8장(R1~R8). 이 문서는 **명령 단위** 절차다.
> 도구: `deploy/restore.sh` (MariaDB + MongoDB 한 폴더 복원). 12/14 node0 리허설로 확인했다 (5장).

## 1. 언제 쓰나

| 상황 | 쓰나 | 방법 |
|---|---|---|
| 평소 배포 (`up -d` · `stack deploy`) | **안 쓴다** | 데이터는 볼륨에 남는다 |
| 노드 · 디스크 고장, 복제본은 멀쩡 | **안 쓴다** (R1) | 복제본 승격(페일오버) |
| 실수로 지움 · 잘못된 데이터가 복제본까지 퍼짐 | 쓴다 | 2장 → 3장(임시) → 필요하면 4장(운영) |
| 새 환경으로 데이터 이전 (옛 VM → 도커, Compose → Swarm) | 쓴다, 환경마다 **한 번** | 4장(운영)을 빈 환경에 바로 |

## 2. 준비

1. **쓰는 쪽을 멈춘다 (R5)** — 수집기 · 알림(`backend-alerts`) 작업이 안 도는지, Connect 를 멈출지 판단.
   Compose 는 수집기 · 알림이 기본으로 꺼져 있다 (`profiles: jobs`).
2. **지금 상태를 백업한다 (R4)** — 운영을 덮어쓸 때만. 백업 작업을 한 번 수동 실행:
   `sudo ./deploy/targets/run-job.sh compose backup` (Swarm: `swarm`). 결과는 `/BACKUP/<오늘>/`.
   백업 저장소 볼륨에 `.backup-store` 표식이 없으면 백업 작업이 실패한다 (`deploy/targets/README.md` Compose 절). node0 은 아직 표식을 안 만들었다.
3. **백업 폴더를 고른다** — `mariadb.sql.gz` · `mongo.archive.gz` 가 같이 있는 폴더.
   - 매일 백업: backup VM `/BACKUP/YYYY-MM-DD/` (7일 보관)
   - 마이그레이션: PC `D:\gamenuri-migration\backup-final\2026-12-07\` (12/7 05:50 UTC, VM 최종)
4. **실행할 곳으로 옮긴다** — Compose 는 node0, Swarm 은 manager. 체크섬 파일이 있으면 같이:
   ```powershell
   scp -r D:\gamenuri-migration\backup-final node0:~/          # PC → node0 (255MB, 1분 이내)
   ```
   덤프에는 **사용자 개인정보**가 들어 있다. 끝나면 VM 에서 지운다 (6장).

## 3. 임시 DB 로 복원 (기본 · R2)

운영 데이터는 건드리지 않고 `gamenuri_restore`(MariaDB) · `gamenuri_restore`(MongoDB) 에 푼다.
```bash
cd ~/game-nuri
sudo COMPOSE=1 ./deploy/restore.sh ~/backup-final/2026-12-07       # Swarm: COMPOSE=1 없이 manager 에서
```
- 출력 끝의 건수 · `last_price` · `last_players` 로 **고른 백업이 맞는지** 본다.
- 필요한 테이블만 되돌릴 때 (R3) — 예: 찜을 실수로 지움
  ```sql
  -- mariadb-pr 에서 (비밀번호는 컨테이너 안 secret 으로)
  INSERT IGNORE INTO gamenuri.wishlists SELECT * FROM gamenuri_restore.wishlists;
  ```
- 다 쓰면 임시 DB 를 지운다 (**사람이 직접**, 이름을 두 번 확인 — 운영 DB 이름과 헷갈리지 않게):
  `DROP DATABASE gamenuri_restore;` · MongoDB `db.getSiblingDB('gamenuri_restore').dropDatabase()`

## 4. 운영 DB 로 복원 (`--live`)

**운영 데이터를 백업 내용으로 덮어쓴다.** 백업 시각 이후의 데이터는 사라진다 → 2장 1·2 를 먼저.
```bash
sudo COMPOSE=1 ./deploy/restore.sh --live ~/backup-final/2026-12-07
# "계속하려면 restore 를 입력" → restore
```
| 단계 | 하는 일 | 12/14 node0 실측 |
|---|---|---|
| 0 | 체크섬 · 덤프에 `USE`/`CREATE DATABASE` 없는지 · 지금 건수 | – |
| 1 | MariaDB `gamenuri` — 덤프가 테이블마다 `DROP TABLE` 후 다시 만든다. `mariadb-re` 는 복제로 따라온다 | 14초 |
| 2 | MongoDB `gamenuri_raw` — `--drop` 으로 컬렉션을 지우고 채운다 | 83초, 971,774건 실패 0 |
| 2-1 | 백업에 `refiner-state/` 가 있으면 정제기 `/state` 에 되돌리고 정제기 재시작 (12/15 이후 백업). 없으면 경고 → 손으로 (node0 워크북 8장) | – |
| 3 | Monstache 재시작 → ES `games` · `reviews` · `game_aliases` 를 MongoDB 에서 다시 채운다 | 수 분 |

ES 가 다 찼는지 (MongoDB 건수와 같으면 끝):
```bash
C="sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose -f deploy/targets/compose.generated.yml"
$C exec -T elasticsearch sh -c 'f=$(mktemp); printf "machine localhost login elastic password %s\n" "$(cat /run/secrets/es_elastic_password)" > $f; curl -s --netrc-file $f "localhost:9200/_cat/indices/games,reviews,game_aliases?v&h=index,docs.count"; rm -f $f'
```

### 복원 뒤 (R6 · R7)
- **빈 구간 메우기** — 백업 시각 ~ 지금 사이의 데이터는 Kafka(`raw.*` 7일 · `refined.*` 3일)에서 재처리.
  환경 전환이면 옛 환경의 마지막 백업으로 복원했으므로 보통 채울 구간이 없다. 전환 사이에 빠진 회차만 PC 수집분 replay: `replay.py --since <SNAPSHOT_AT>` (`restore.sh` 가 끝에 출력, 환경이 직접 받은 구간은 넣지 않는다 — `infra/backup/README.md` 8.9).
  12/15 이전 백업은 `SNAPSHOT_AT` · 상태 파일이 없다 → 정제기 상태 파일을 먼저 손으로 넣는다.
- **확인** — `/api/health` 가 모두 `ok`, 화면에 목록 · 검색, 경보 없음.
- **캐시** — Valkey 에 옛 응답이 남아 있을 수 있다. TTL 이 지나면 사라진다 (급하면 담당자와 상의 후 비운다).
- **기록 (R8)** — 걸린 시간을 `infra/backup/README.md` 2.2 RTO 표에 반영.

## 5. 기준 건수 (마이그레이션 백업 2026-12-07)

12/14 node0 에서 복원한 결과 (`restore.sh` 임시 복원 98초 · 수동 운영 복원 모두 같은 건수). 다른 백업은 이보다 많아야 정상이다.

| 저장소 | 항목 | 건수 · 시각 |
|---|---|---|
| MariaDB | games · prices_current · users · wishlists | 1,000 · 7,457 · 12 · 18 |
| | price_history | 728,929 (2024-12-07 ~ **2026-12-07 05:33**) |
| | player_counts | 332,000 (마지막 **2026-12-07 05:25**) |
| MongoDB | reviews · games · game_aliases · unmatched | 462,069 · 1,000 · 3,836 · 14,791 |
| | raw_steam · raw_itad · raw_igdb · raw_danawa | 복원 직후 351,307 · 59,985 · 26,685 · 41,431 → 곧 줄어든다 — `ttl_ingested_at_14d` (14일 지난 원본 자동 삭제, 설계대로) |
| ES | games · game_aliases · reviews | MongoDB 와 같음 (1,000 · 3,836 · 462,069) |

- 마지막 시각이 백업 시각(05:50) **직전**이면 빠진 것이 없다.
- 사이트 검색이 된다고 ES 가 찬 것은 아니다 — 기본 검색은 MariaDB (`SEARCH_BACKEND=db`). ES 는 위 명령으로 따로 본다.
- `raw_*` 원본 전체가 필요하면(정제 규칙을 바꿔 다시 정제) 백업 파일에서 임시 DB 로 풀어 쓴다. **백업 파일은 지우지 않는다.**

## 6. 끝나면

```bash
rm -r ~/backup-final          # VM 에 남은 덤프 (개인정보). 원본은 PC · backup VM 에 있다
```

## 7. 겪은 문제

| 증상 | 원인 | 조치 |
|---|---|---|
| 복원 명령이 출력 없이 멈춤 | `docker exec -i` 가 터미널 입력을 기다림 | 스크립트가 `exec </dev/null` 로 막는다 |
| 건수 확인 명령이 아무것도 안 나옴 | 새 SSH 창이라 `C` 변수가 없거나 `sudo` 비밀번호 대기 | 같은 창에서 `C=` 부터 다시, SQL 은 따옴표 대신 입력(`<<'SQL'`)으로 |
| `raw_*` 건수가 12/4 기록보다 적음 | 14일 TTL 인덱스가 복원 직후부터 지운다 | 정상. 원본 전체는 백업 파일에 |
