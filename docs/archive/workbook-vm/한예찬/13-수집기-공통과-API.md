# 13. 수집기 공통 구조와 API 수집 (ITAD · IGDB · Steam)

외부 API에서 받은 데이터를 **정제하지 않고 원본 그대로** Kafka `raw.*` 토픽에 보내는 프로그램입니다.
코드는 `collector/`, 서버 실행 설정은 `infra/collector/`, 출처별 상세는 `collector/docs/*.md`입니다.
다나와 크롤링과 주기 실행(systemd)은 [14장](14-다나와-크롤링과-스케줄.md)입니다.

> <- **핵심 규칙**: 수집기는 정제하지 않는다. 필드를 빼거나 바꾸지 않는다. 가공이 필요하면 정제 프로그램(refiner)에 요청한다.
> <- 서버에서 명령을 실행하기 전에는 팀장 확인을 받습니다. 개발 중에는 `--dry-run`으로 Kafka 없이 시험합니다.

## 13-1. 구상
| 출처 | 모듈 | 토픽 | 수집 대상 | 주기 | 제한 | 키 필요 |
|---|---|---|---|---|---|---|
| ITAD (IsThereAnyDeal) | `sources/itad.py` | `raw.price` | PC 스토어 현재가, 가격 이력 | 6시간 / 주 1회 | 5분당 1,000건 | `ITAD_KEY` |
| IGDB | `sources/igdb.py` | `raw.igdb` | 게임 정보, 클리어 시간 | 매일 | 초당 4회 | Twitch 클라이언트 ID·시크릿 |
| Steam | `sources/steam.py` | `raw.steam` | 사양, 동접자, 리뷰, 리뷰 통계 | 매일 / 1시간 | 호출 간격 0.3~1.6초 | 불필요 |

수집 대상은 `analysis/game_list/games_1000.csv`의 **게임 1,000개**입니다. 열: `game_id`(= IGDB ID), `name`, `name_ko`, `steam_appid`, `itad_id`, `platforms` 등.
기준 게임 ID는 IGDB ID이고, 수집기는 출처별 ID(`itad_id`, `steam_appid`)를 이 CSV에서 읽어 각 API를 부릅니다.

### 데이터가 가는 길
```
CSV(1,000게임) → 수집기 → [RawEnvelope 봉투로 감싸기] → producer.publish() → Kafka raw.* → (refiner)
```
봉투 모양(`shared/gamenuri_common/messages.py`의 `RawEnvelope`):
```json
{
  "schema_version": 1,
  "source": "itad",
  "kind": "price",
  "collected_at": "2026-11-29T03:05:00Z",
  "request": { "country": "KR", "steam_appid": "1091500" },
  "payload": { "...API 응답 원본 그대로..." }
}
```
- `request`에는 **어떻게 불렀는지**(국가, appid 등)만 담습니다. 정제기가 게임 ID를 못 찾을 때 힌트로 씁니다. **API 키는 절대 넣지 않습니다.**
- 시간은 UTC ISO 8601. 형식 약속은 `docs/contracts/messages/raw.*.json`입니다.

## 13-2. 준비
### 13-2-1. API 키 받기
| 키 | 받는 곳 | `.env` 이름 |
|---|---|---|
| ITAD | IsThereAnyDeal 개발자 페이지에서 앱 등록 → API key | `ITAD_KEY` |
| IGDB | Twitch 개발자 콘솔에서 애플리케이션 등록 → Client ID·Secret (IGDB는 Twitch 계정으로 인증) | `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET` |
| Steam | 사양·리뷰·동접자는 키 없이 호출. 보유 게임 조회용 키만 별도 | `STEAM_KEY` |

> <- 각 사이트의 가입 화면은 서비스가 바뀔 수 있어 메뉴 이름은 적지 않았습니다. 값만 아래 `.env`에 넣습니다.
> <- 키는 서버의 `/etc/game-nuri/collector.env`와 내 PC의 `.env`에만 둡니다. 커밋하지 않습니다.

### 13-2-2. 내 PC에서 개발 환경 (코드 작성·시험)
```
# 레포 루트에서 가상환경 만들기 (Python 3.12)
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e shared -r collector/requirements.txt
```
`collector/requirements.txt`: `requests`, `beautifulsoup4`, `lxml`, `confluent-kafka`.
`.env.example`을 복사해 `.env`를 만들고 위 키와 `KAFKA_BOOTSTRAP`을 채웁니다(`.env`는 레포 루트, 수집기도 **루트에서 실행**).

### 13-2-3. 실행해 보기 (Kafka 없이)
```
# --dry-run: Kafka 대신 collector/samples/ 에 JSON 파일로 저장. --limit 5: 앞의 5개 게임만
PYTHONPATH=collector python -m collector.main --source itad --dry-run --limit 5
PYTHONPATH=collector python -m collector.main --source igdb  --dry-run --limit 5
PYTHONPATH=collector python -m collector.main --source steam --kind app_details --dry-run --limit 3
```
> <- 성공 기준: `collector/samples/raw.price.price.<itad_id>.json` 같은 파일이 생기고 로그 끝에 `collect done ... messages=5`가 나옵니다.
> <- `samples/`는 Git에 올라가지 않습니다(`.gitignore`).

## 13-3. 코드 구조 (만드는 순서)
| 순서 | 파일 | 만드는 것 |
|---|---|---|
| 1 | `shared/gamenuri_common/messages.py` | `RawEnvelope`, 토픽 이름 표 `TOPIC_RAW` (팀 약속. 바꿀 때는 별도 PR) |
| 2 | `collector/producer.py` | Kafka로 보내는 **유일한 곳**. 전송 성공·실패를 센다 |
| 3 | `collector/sources/<출처>.py` | 출처별 호출·재시도·봉투 만들기 (`collect()`가 `(Kafka 키, 봉투)`를 차례로 내보낸다) |
| 4 | `collector/main.py` | 명령줄 옵션을 받아 출처별 실행기를 고르고 전송 |
| 5 | `collector/tests/test_*.py` | 가짜 응답으로 하는 단위 시험(pytest) |

### 13-3-1. `producer.py`의 규칙 (모든 수집기 공통)
| 규칙 | 이유 |
|---|---|
| `acks=all`로 보낸다 | 브로커 복제까지 확인 |
| 전달 결과 콜백으로 성공·실패를 센다 | `produce()`는 대기열에 넣고 바로 돌아와서, 실패는 콜백으로만 알 수 있다 |
| 끝에서 `flush()`가 최대 60초 기다리고, 실패가 있으면 `DeliveryError` → **종료 코드 1** | systemd가 실패를 알 수 있게 |
| 메시지당 `message.timeout.ms=60000` | Kafka에 안 닿을 때 5분 기다리지 않게 |
| 대기열이 가득 차면 잠깐 비우고 5번까지 재시도 | `BufferError` 대응 |
| 한 건의 로컬 오류로 전체를 멈추지 않는다 | 메시지가 너무 큰 경우 등 |
| 로그에 메시지 본문을 남기지 않는다 | 개인정보·키 노출 방지 |
| `--dry-run`은 `samples/<토픽>.<kind>.<키>.json`으로 저장 | 같은 키의 두 kind가 덮어쓰지 않게 kind를 파일명에 넣는다 |

### 13-3-2. 공통 안전장치 (모든 출처)
- 요청 제한을 **코드로 강제**합니다(호출 사이 `sleep`). 429·5xx는 지수 백오프(2·4·8초) 또는 `Retry-After`로 **최대 3회** 재시도.
- 한 게임이 실패하면 그 게임만 건너뛰고 계속합니다(다음 실행에서 다시 시도).
- 예외 문구에 키·쿼리 문자열을 넣지 않습니다(ITAD는 키가 쿼리 파라미터라 경로와 상태 코드만 씁니다). 시험으로 확인합니다.

## 13-4. ITAD (가격) — `raw.price`
| 항목 | 값 |
|---|---|
| 엔드포인트 | `POST /games/prices/v3?country=KR` (가격은 KRW로 와서 환산 불필요) |
| 호출 | 100게임씩 한 번에(`BATCH_SIZE`). 1,000게임 = 10회, 호출 간격 0.5초 |
| 봉투 | 게임 1건 = 봉투 1개. `payload` = 응답 한 항목 `{id, historyLow, deals[]}` 그대로. Kafka 키 `itad_id` |
| `request.params` | `country`, `steam_appid` (정제기의 게임 찾기 힌트) |
| 예외 | `itad_id`가 빈 게임은 건너뛰고 경고. ITAD가 안 돌려준 게임도 경고 |

### 가격 이력 (`kind=price_history`)
| 항목 | 값 |
|---|---|
| 호출 | `GET /games/history/v2?id=<itad_id>&country=KR&since=<시각>` (게임당 1회) |
| 최초 1회 | `--kind price_history` (전체 이력, `since=2000-01-01`). **`since`가 없으면 최근 약 3개월만 온다** |
| 주기 실행 | `--since-days 14` (주 1회, 최근 14일분만) |
| 봉투 | `payload = {"id": itad_id, "history": [...]}` |

```
PYTHONPATH=collector python -m collector.main --source itad                       # 현재가
PYTHONPATH=collector python -m collector.main --source itad --kind price_history  # 처음 1번(전체)
PYTHONPATH=collector python -m collector.main --source itad --kind price_history --since-days 14
```

## 13-5. IGDB (게임 정보) — `raw.igdb`
| kind | 엔드포인트 | 봉투 | Kafka 키 |
|---|---|---|---|
| `game_info` | `/v4/games` | 게임 1건 = 봉투 1개 | `igdb_id` |
| `time_to_beat` | `/v4/game_time_to_beats` | 행 1건 = 봉투 1개(payload에 `game_id`) | `game_id` |

- 200건씩 호출(게임 정보 5회 + 클리어 시간 5회), **초당 4회 한도 → 호출 사이 0.26초**.
- IGDB는 Twitch 토큰으로 인증합니다. 401이 오면 토큰을 **한 번 다시 받습니다**.
- 요청 필드(`GAME_FIELDS`)는 정제기(`pipeline/refiner/rules/game.py`, `links.py`)가 쓰는 것을 모두 포함하고, 하위 객체는 `genres.name`처럼 이름까지 펼쳐서 요청합니다(`docs/collector-test/column-mapping.md`).
- 일부 `game_localizations`에 `name`이 없는 것은 IGDB 원본이 그렇습니다. 정제기가 건너뜁니다.
```
PYTHONPATH=collector python -m collector.main --source igdb
```

## 13-6. Steam — `raw.steam` (Kafka 키 `steam_appid`)
모든 봉투의 `request.params.appid`에 appid를 넣습니다.
| kind | 호출 | 봉투 단위 | 주기 | 호출 간격 |
|---|---|---|---|---|
| `app_details` (사양) | `store.steampowered.com/api/appdetails` (`cc=kr`, `l=koreana`) | 게임 1건 | 매일 | 1.6초 (약 30분) |
| `player_count` (동접자) | `ISteamUserStats/GetNumberOfCurrentPlayers/v1` | 게임 1건 | 1시간 | 0.3초 (약 10분) |
| `review` | `IUserReviewsService/GetAppReviews/v1` (한국어, 최신순, 100건씩) | **리뷰 1건** | 매일 | 0.5초 |
| `review_summary` | `IStoreBrowseService/GetItems/v1` 50게임씩 | 게임 1건 | 매일 | 1초 (약 1분) |

### 리뷰 증분 수집 (가장 신경 쓴 부분)
- 최신순으로 받다가 **이미 받은 리뷰를 만나면 그 페이지에서 멈춥니다**. 이미 받은 리뷰는 다시 보내지 않습니다.
- 리뷰 **1건 = 봉투 1개**: MongoDB `reviews`·Elasticsearch에서 한 건이 문서 하나가 되게 하려는 선택입니다. 최초 실행은 게임당 최대 500건(`--max-reviews`)이라 메시지가 최대 약 50만 개입니다.
- 어디까지 받았는지는 `collector/state/steam_reviews.json`(운영 서버는 `/var/lib/game-nuri/collector/steam_reviews.json`)에 게임별로 저장합니다.
- **전송 성공을 확인한 뒤에만 저장**합니다. 전송이 실패했는데 "받았다"고 기록하면 그 리뷰가 영영 빠지기 때문입니다. 대신 도중에 오류가 나면 일부 리뷰를 다시 보낼 수 있습니다(중복 허용, 유실 방지).
- ⚠ 이 파일을 지우면 처음부터 다시 받습니다. `--dry-run` 시험 때는 `--state-file <임시경로>`를 줍니다(안 주면 시험한 만큼 "받았다"고 기록돼 진짜 첫 수집에서 빠집니다).
```
PYTHONPATH=collector python -m collector.main --source steam --kind app_details --dry-run --limit 3
PYTHONPATH=collector python -m collector.main --source steam --kind review --max-reviews 500 --state-file /tmp/s.json --dry-run --limit 2
PYTHONPATH=collector python -m collector.main --source steam --kind player_count
PYTHONPATH=collector python -m collector.main --source steam --kind review_summary
```
- 아직 하지 않은 것: 수정된 리뷰·삭제된 리뷰 처리, 사용자 보유 게임(`owned_games`, 사용자 요청 때 Backend가 부르는 흐름이라 주기 수집기가 아님).

## 13-7. 시험 (pytest)
```
pytest collector/tests -q
```
| 파일 | 확인하는 것 |
|---|---|
| `test_itad.py` | 원본 유지, appid 힌트, 키 미포함, 배치 분할, Retry-After, 재시도 포기, 오류에 키 없음, 호출 간격 |
| `test_igdb.py` | 원본 유지, 배치, 429 재시도, 401 토큰 재발급, 호출 간격 |
| `test_steam.py` | 원본 유지, 한 게임 실패 건너뛰기, 증분 멈춤, 상한, cursor 반복, 상태 저장 |
| `test_producer.py` | 전송 성공·실패 집계, 대기열 가득 참, 종료 코드 |

2026-11-23 시험 결과: ITAD 8개·IGDB 8개·Steam 14개 단위 시험 통과, 각 `--dry-run --limit` 실제 호출 성공, 정제기(`refine_price` 등)에 샘플을 넣어 `unmatched` 0건.

## 13-8. 서버(proxy)에서 한 번 실행해 보기 (타이머 켜기 전)
설치와 권한은 [14장](14-다나와-크롤링과-스케줄.md)의 설치 절차를 먼저 합니다.
```
[admind@proxy ~]$ hostname
[admind@proxy ~]$ sudo systemctl start collector@steam-players.service
[admind@proxy ~]$ journalctl -u collector@steam-players.service -n 50 --no-pager
> collect done source=steam messages=1000
> Kafka 전송 결과: 성공 1000, 실패 0
```
Kafka에 쌓였는지는 `python scripts/verify_flow.py` 또는 `kafka-console-consumer`로 `raw.steam`을 읽어 봅니다(`--max-messages 3`).

## 13-9. 겪은 문제와 선택의 이유
| 문제·결정 | 내용 |
|---|---|
| 같은 키의 두 kind가 샘플 파일을 덮어씀 | IGDB `game_info`·`time_to_beat`. 파일명에 kind를 넣어 해결 |
| 리뷰 위치를 먼저 저장하면 유실 | 전송 성공 확인 후 저장으로 변경 |
| 전송 실패가 "성공"처럼 보임 | 콜백으로 센 뒤 `flush()` 끝에서 `DeliveryError`, 종료 코드 1 |
| ITAD 가격 이력이 3개월치만 옴 | 최초 1회는 `since=2000-01-01`, 이후 `--since-days 14` |
| Steam 리뷰 전체가 많음 | 게임당 최신 500건 상한(임시값). 수집량은 ⑤ 품질과 함께 정한다 |
