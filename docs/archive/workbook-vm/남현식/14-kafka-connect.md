# 14. Kafka Connect (kafka1~3)

토픽의 메시지를 MariaDB·MongoDB·ES로 옮기는 Kafka Connect입니다. 프로그램을 짜지 않고 **커넥터 JSON 설정**으로 동작합니다.
kafka1~3에 분산 모드로 띄우고, 커넥터 25개(JDBC 19, MongoDB 5, ES 1)를 등록합니다.
(구축 2026-11-21~24, 원본 기록 `infra/kafka/README.md` 3장 10~11단계, `pipeline/connect/README.md`)

## 0. 만드는 것
```
                 ┌ kafka1:8083 ┐
Kafka 토픽 ─────▶│ kafka2:8083 │ group.id=gamenuri-connect (3대가 작업을 나눠 맡음)
                 └ kafka3:8083 ┘
                    │  설정·진행 위치는 Kafka 내부 토픽에 저장 (connect-configs / -offsets / -status)
                    ├─ JDBC Sink 19개   ─▶ MariaDB mariadb-pr:3306/gamenuri
                    ├─ MongoDB Sink 5개 ─▶ MongoDB rs0 (gamenuri_raw)
                    └─ ES Sink 1개      ─▶ ES clickstream-YYYY.MM.dd
```
| 항목 | 값 |
|---|---|
| 실행 | `connect-distributed.sh` (Kafka 3.8.0에 포함), 메모리 512M |
| 설정 | `/etc/kafka/connect-distributed.properties` (레포 `infra/kafka/connect-distributed.properties.example`) |
| 서비스 | `/etc/systemd/system/kafka-connect.service` |
| 플러그인 폴더 | `/opt/kafka-plugins` |
| 커넥터 설정 | 레포 `pipeline/connect/*.json`, 등록 `pipeline/connect/apply.sh` |

> <- 커넥터 등록은 **한 대(kafka1:8083)에만** 하면 됩니다. 설정이 Kafka 내부 토픽에 저장되어 3대가 같이 봅니다.

## 1. Connect 설정 (kafka1~3)
```
[adminb@kafka1 ~]$ export NAME=kafka1
[adminb@kafka1 ~]$ envsubst '${NAME}' < /opt/game-nuri/repo/infra/kafka/connect-distributed.properties.example | sudo tee /etc/kafka/connect-distributed.properties >/dev/null
[adminb@kafka1 ~]$ sudo chown kafka:kafka /etc/kafka/connect-distributed.properties
```
```
> bootstrap.servers=kafka1:9092,kafka2:9092,kafka3:9092
> group.id=gamenuri-connect
> key.converter=org.apache.kafka.connect.storage.StringConverter
> value.converter=org.apache.kafka.connect.json.JsonConverter
> value.converter.schemas.enable=false
> config.storage.topic=connect-configs
> offset.storage.topic=connect-offsets
> status.storage.topic=connect-status
> config.storage.replication.factor=3
> offset.storage.replication.factor=3
> status.storage.replication.factor=3
> listeners=http://0.0.0.0:8083
> rest.advertised.host.name=kafka1
> rest.advertised.port=8083
> plugin.path=/opt/kafka-plugins
> offset.flush.interval.ms=10000
> scheduled.rebalance.max.delay.ms=60000
```
> <- `key.converter=StringConverter`: 수집기의 키(`itad_id` 등)는 그냥 문자열입니다. JSON으로 읽으면 오류가 납니다.
> <- `value.converter.schemas.enable=false`: raw.*는 schema 없는 JSON입니다. JDBC 커넥터는 각자 설정에서 `true`로 덮어씁니다(3절).
> <- `rest.advertised.host.name`만 VM마다 다릅니다(kafka1/2/3).
> <- `scheduled.rebalance.max.delay.ms=60000`: 작업자 1대가 빠지면 1분 기다렸다 작업을 옮깁니다(기본 5분). 재시작 정도는 기다려 주고, 진짜 장애는 빨리 넘깁니다.
> <- auto.create가 꺼져 있어도 `connect-*` 내부 토픽 3개는 Connect가 직접 만듭니다.

```
# 서비스 파일 (kafka1~3)
[adminb@kafka1 ~]$ sudo cp /opt/game-nuri/repo/infra/kafka/systemd/kafka-connect.service /etc/systemd/system/
```
```
> [Unit]
> After=network-online.target kafka.service
> [Service]
> User=kafka
> Environment="KAFKA_HEAP_OPTS=-Xms512m -Xmx512m"
> Environment="KAFKA_OPTS=-Djava.net.preferIPv4Stack=true"
> Environment="KAFKA_JMX_OPTS=-Djava.rmi.server.hostname=127.0.0.1"
> Environment="LOG_DIR=/DATA/connect-applog"
> ExecStart=/opt/kafka/bin/connect-distributed.sh /etc/kafka/connect-distributed.properties
> SuccessExitStatus=143
> Restart=on-failure
> RestartSec=10
```
> <- JMX를 막는 줄은 13장 4절과 같은 이유입니다(PR #81).

## 2. 플러그인 (kafka1에서 받고 kafka2·3에 복사)
| 플러그인 | 버전 | 받는 곳 | 폴더 (`/opt/kafka-plugins/` 아래) | 쓰는 커넥터 |
|---|---|---|---|---|
| Confluent JDBC | 10.9.10 | `api.hub.confluent.io` archive | `confluentinc-kafka-connect-jdbc-10.9.10/` | jdbc-sink-* |
| MariaDB 드라이버 | 3.5.11 | Maven Central `org.mariadb.jdbc:mariadb-java-client` | 위 JDBC 폴더의 `lib/` | jdbc-sink-* |
| MongoDB connector | 3.1.3 (`-all.jar`) | Maven Central `org.mongodb.kafka:mongo-kafka-connect` | `mongo-kafka-connect/` | mongo-sink-* |
| Elasticsearch Sink | 16.0.1 (ES 8.x·9.x) | `api.hub.confluent.io` archive | `confluentinc-kafka-connect-elasticsearch-16.0.1/` | es-sink-clickstream |
| connect-transforms | 1.6.2 | `api.hub.confluent.io` archive | `confluentinc-connect-transforms-1.6.2/` | `Filter$Value` (mongo-sink-raw·reviews) |
| File connector (시험용) | 3.8.0 | `/opt/kafka/libs/connect-file-3.8.0.jar` | `file-connector/` | 처음 동작 시험 |

```
# kafka1: 폴더 만들고 받아서 풀기 (JDBC 예시)
[adminb@kafka1 ~]$ sudo mkdir -p /opt/kafka-plugins
[adminb@kafka1 ~]$ curl -fLO <api.hub.confluent.io의 confluentinc-kafka-connect-jdbc-10.9.10.zip 주소>
[adminb@kafka1 ~]$ sudo unzip -q confluentinc-kafka-connect-jdbc-10.9.10.zip -d /opt/kafka-plugins/

# MariaDB 드라이버는 JDBC 폴더의 lib/ 안에
[adminb@kafka1 ~]$ curl -fLO https://repo1.maven.org/maven2/org/mariadb/jdbc/mariadb-java-client/3.5.11/mariadb-java-client-3.5.11.jar
[adminb@kafka1 ~]$ sudo cp mariadb-java-client-3.5.11.jar /opt/kafka-plugins/confluentinc-kafka-connect-jdbc-10.9.10/lib/

# (MongoDB, ES Sink, connect-transforms도 같은 방식)
[adminb@kafka1 ~]$ sudo chown -R kafka:kafka /opt/kafka-plugins

# 묶어서 kafka2·3에 복사
[adminb@kafka1 ~]$ sudo tar -czf /tmp/kafka-plugins.tgz -C /opt kafka-plugins
[adminb@kafka1 ~]$ scp /tmp/kafka-plugins.tgz adminb@kafka2:/tmp/
[adminb@kafka2 ~]$ sudo tar -xzf /tmp/kafka-plugins.tgz -C /opt && sudo chown -R kafka:kafka /opt/kafka-plugins
```
> <- 3대의 플러그인이 **같아야** 합니다. 한 대에만 있으면 그 대로 배정된 작업만 `ClassNotFound`로 실패합니다.
> <- ⚠ 미확인: Confluent Hub archive 주소는 버전별로 다릅니다. 받은 정확한 URL은 기록이 없습니다.

```
# 기동 (kafka1~3) 후 플러그인 인식 확인
[adminb@kafka1 ~]$ sudo systemctl daemon-reload && sudo systemctl enable --now kafka-connect
[adminb@kafka1 ~]$ curl -s http://kafka1:8083/connector-plugins | python3 -m json.tool | grep class
> "class": "com.mongodb.kafka.connect.MongoSinkConnector",
> "class": "io.confluent.connect.elasticsearch.ElasticsearchSinkConnector",
> "class": "io.confluent.connect.jdbc.JdbcSinkConnector",
> ...
```
> <- 플러그인을 추가한 뒤에는 Connect를 **한 대씩** 재시작해야 인식합니다. kafka2·3에도 `curl http://kafka2:8083/connector-plugins`로 같은지 봅니다.

## 3. 커넥터 25개
설정은 모두 `pipeline/connect/`에 있습니다. 토픽별 테이블·키는 `docs/contracts/topics.md`·`messages/`와 같아야 하고, `pipeline/tests/test_connect_configs.py`가 `pk.fields`를 확인합니다.

### JDBC → MariaDB (19개)
| 커넥터 | 토픽 | 테이블 | 방식 (키) |
|---|---|---|---|
| jdbc-sink-games | refined.games | games | upsert (game_id) |
| jdbc-sink-games-steam | refined.games_steam | games의 연령등급·한국어·온라인 칸 | **update** (game_id) |
| jdbc-sink-prices-current | refined.prices | prices_current | upsert (game_id, store, edition, platform, item_condition) |
| jdbc-sink-price-history | refined.price_history | price_history | **insert** |
| jdbc-sink-requirements | refined.requirements | game_requirements | upsert |
| jdbc-sink-review-summary | refined.review_summary | review_summaries | upsert |
| jdbc-sink-review-stats | refined.review_stats | game_review_stats | upsert (game_id) |
| jdbc-sink-player-counts | refined.player_counts | player_counts | upsert |
| jdbc-sink-time-to-beat | refined.time_to_beat | game_time_to_beat | upsert |
| jdbc-sink-game-store-ids | refined.game_store_ids | game_store_ids | upsert |
| jdbc-sink-game-platforms | refined.game_platforms | game_platforms | upsert (game_id, platform) |
| jdbc-sink-stores · genres · companies · tags · game-series · game-aliases · exchange-rates (7개) | 같은 이름의 refined.* | 같은 이름의 테이블 | upsert |
| jdbc-sink-game-links | refined.game_genres · game_companies · game_tags · game_series_map | 토픽에서 `refined.`를 뗀 이름 | upsert (모든 컬럼이 키) |

### MongoDB (5개)
| 커넥터 | 토픽 | 컬렉션 | 방식 |
|---|---|---|---|
| mongo-sink-raw | raw.* (리뷰 제외) | raw_itad · raw_danawa · raw_steam · raw_igdb | 원본 그대로 + `ingested_at` |
| mongo-sink-reviews | raw.steam 중 `kind=review` | reviews | `payload.recommendationid` 기준 교체 |
| mongo-sink-games | refined.games | games (→ Monstache → ES) | game_id 기준 교체 |
| mongo-sink-unmatched | refined.unmatched | unmatched | 그대로 + `ingested_at` |
| mongo-sink-game-aliases | refined.game_aliases | game_aliases (→ ES 별칭 검색) | game_id + alias 기준 (11/27, 15장) |

### Elasticsearch (1개)
| 커넥터 | 토픽 | 인덱스 | 방식 |
|---|---|---|---|
| es-sink-clickstream | clickstream | `clickstream-YYYY.MM.dd` (날짜별) | 문서 ID = 토픽+파티션+오프셋 (중복 없음) |

## 4. 설정 값과 이유
대표 설정 하나(`jdbc-sink-prices-current.json`):
```
> "connector.class": "io.confluent.connect.jdbc.JdbcSinkConnector",
> "connection.url": "jdbc:mariadb://mariadb-pr:3306/gamenuri",
> "dialect.name": "MySqlDatabaseDialect",
> "connection.user": "${MARIADB_USER}",
> "connection.password": "${MARIADB_PASSWORD}",
> "auto.create": "false",
> "value.converter.schemas.enable": "true",
> "topics": "refined.prices",
> "table.name.format": "prices_current",
> "insert.mode": "upsert",
> "pk.mode": "record_value",
> "pk.fields": "game_id,store,edition,platform,item_condition",
> "transforms": "ts",
> "transforms.ts.type": "org.apache.kafka.connect.transforms.TimestampConverter$Value",
> "transforms.ts.field": "collected_at",
> "transforms.ts.target.type": "Timestamp",
> "transforms.ts.format": "yyyy-MM-dd'T'HH:mm:ss",
> "tasks.max": "3"
```
> <- `connection.url`은 IP가 아니라 `mariadb-pr`. Replica(mariadb-re)는 읽기 전용이라 쓰기가 실패합니다(#20).
> <- `dialect.name`: JDBC 커넥터는 `jdbc:mariadb://` 주소로 DB 종류를 못 알아냅니다. 지정하지 않으면 upsert가 동작하지 않습니다.
> <- `${MARIADB_USER}` 같은 자리는 등록할 때 `.env` 값으로 바뀝니다(5절). 파일에는 비밀번호가 없습니다.
> <- `auto.create=false`: 테이블은 ERD(`docs/contracts/erd.sql`, 이고은)로만 만듭니다.
> <- `schemas.enable=true`: JDBC Sink는 컬럼 타입을 알아야 해서 refined.*는 JSON+schema 형식으로 받습니다.
> <- `tasks.max`: 파티션이 3개라 많이 들어오는 토픽은 3, 나머지는 1.

방식별 이유:
- **upsert** (대부분): 같은 키가 다시 오면 덮어씁니다. 수집이 6시간마다 반복돼도 줄이 늘지 않습니다.
- **update** (`games-steam`): `games` 줄은 IGDB 쪽(`jdbc-sink-games`)이 만들고, Steam 쪽은 칸 3개만 채웁니다. 줄이 없으면 아무것도 안 합니다(오류 아님).
- **insert** (`price-history`): 이력은 쌓는 것이 목적입니다. 정제기가 ITAD 이력과 "가격이 바뀐 때"만 보내서 줄이 폭증하지 않습니다(#57). 같은 메시지를 다시 받으면 겹칠 수 있어 Backend가 합쳐 읽습니다.
- **prices-current 키 5개** (11/22 회의 요구): 같은 게임이라도 에디션·플랫폼·중고/새것별로 가격이 따로 있습니다.

변환(transforms) 이유:
- **TimestampConverter 패턴에 `X`를 붙이지 않는다** (#68): refined.*의 시각은 UTC ISO 문자열입니다. `…ssX`로 두었더니 수집기 기본값인 소수 초(`2026-11-23T10:19:27.029971Z`)를 못 읽어 player_counts가 FAILED였습니다. `yyyy-MM-dd'T'HH:mm:ss`는 뒤에 남는 글자를 무시하고 UTC로 읽으므로 `…Z`와 소수 초를 모두 받습니다. 소수 초는 버려집니다(DATETIME도 초 단위). 그래서 **UTC로만** 보내야 합니다.
- **`jdbc-sink-game-links`의 RegexRouter**: 연결 테이블 네 개는 모든 컬럼이 키라 설정이 같습니다. 토픽 이름 `refined.game_genres`에서 `refined.`를 떼 테이블 이름으로 쓰고, `pk.fields`를 비워 모든 필드를 키로 씁니다. 커넥터 하나로 4개를 처리합니다.
- **MongoDB `ingested_at`** (#82): `InsertField`는 schema 없는 JSON에 저장 시각을 Long(밀리초)으로 넣습니다. TTL 인덱스는 BSON Date에만 걸리므로 바로 뒤에 `TimestampConverter`(`ingestedDate`)로 Date로 바꿉니다. 이 설정 전에 쌓인 문서는 Long 그대로입니다.
- **`mongo-sink-raw`의 `topic.override`**: 원본은 출처별 컬렉션에 나눠 담습니다. 목록에 없는 토픽이 오면 `raw_unknown`.
- **리뷰 분리** (#61, #127): `raw.steam`에는 상세·동접자·리뷰가 `kind`로 섞여 옵니다. `mongo-sink-reviews`는 `Filter`로 `kind=review`만 받아 `payload.recommendationid`를 문서 키로 교체 저장(같은 리뷰를 다시 받아도 한 건), `mongo-sink-raw`는 같은 `Filter`를 반대로(exclude) 걸어 리뷰를 뺍니다. 11/24 전에는 두 곳에 이중 저장되고 있었습니다.
- **`max.num.retries=3`, `retries.defer.timeout=5000`** (MongoDB): PRIMARY가 바뀌는 몇 초 동안의 쓰기 오류를 재시도로 넘깁니다.
- **ES Sink**: `TimestampRouter`로 인덱스를 날짜별(`clickstream-yyyy.MM.dd`)로 나눕니다. 이때는 `flush.synchronously=true`가 필요합니다. 계정은 `${ES_USER}`·`${ES_PASSWORD}`.

## 5. 등록 (kafka1)
```
# .env 만들기: 레포 루트, 권한 600, 커밋 금지
[adminb@kafka1 ~]$ cd /opt/game-nuri/repo
[adminb@kafka1 repo]$ vi .env
> KAFKA_CONNECT_URL=http://kafka1:8083
> MARIADB_USER=<Connect용 계정>
> MARIADB_PASSWORD=<비밀번호>
> MONGO_URI=mongodb://<계정>:<비밀번호>@mongodb-pr:27017,mongo-se1:27017,mongo-se2:27017/gamenuri_raw?replicaSet=rs0&authSource=admin
> ES_USER=<ES 계정>
> ES_PASSWORD=<비밀번호>
[adminb@kafka1 repo]$ chmod 600 .env
```
> <- 비밀번호는 이 파일에만 있습니다. 채팅·문서에 붙이지 않고, `.env`가 `git status`에 안 보이는지(`.gitignore`) 확인합니다.

```
# envsubst가 없으면 설치
[adminb@kafka1 repo]$ sudo dnf install -y gettext

# 준비된 것만 골라서, 또는 전부
[adminb@kafka1 repo]$ cd pipeline/connect
[adminb@kafka1 connect]$ ./apply.sh jdbc-sink-prices-current jdbc-sink-price-history
[adminb@kafka1 connect]$ ./apply.sh
> ✓ es-sink-clickstream 등록
> ✓ jdbc-sink-companies 등록
> ...
> jdbc-sink-games                  RUNNING   tasks 0:RUNNING@kafka2:8083
> ...
```
`apply.sh`가 하는 일:
> <- `.env`에서 `MARIADB_USER`, `MARIADB_PASSWORD`, `MONGO_URI`, `ES_USER`, `ES_PASSWORD` **다섯 개만** 바꿉니다. 전부 바꾸면 `TimestampConverter$Value`의 `$`나 `TimestampRouter`의 `${topic}`·`${timestamp}`까지 지워집니다.
> <- 파일이 쓰는 값이 `.env`에 비어 있으면 등록하지 않고, 바꾼 뒤에도 `${...}`가 남아 있으면 멈춥니다.
> <- 설정(비밀번호 포함)은 명령 인자가 아니라 표준 입력으로 `curl`에 넘깁니다. `ps`에 보이지 않게 하려는 것입니다.
> <- `PUT /connectors/<이름>/config`라 이미 있으면 덮어씁니다. 설정을 고치면 같은 명령을 다시 돌립니다.

등록 조건 (먼저 되어 있어야 하는 것):
| 커넥터 | 조건 |
|---|---|
| jdbc-sink-* | `erd.sql`로 테이블이 있어야 함 (이고은 09장) |
| jdbc-sink-prices-current | `erd_alter_1122.sql` (키 5개), `erd_alter_1124` (`variant_name` 칸) 적용 후 |
| jdbc-sink-review-stats | `erd_alter_1123.sql` 적용 후 |
| mongo-sink-reviews | `reviews`에 `payload.recommendationid` 고유 인덱스 (김준영 04장) + connect-transforms 플러그인 |
| es-sink-clickstream | ES 설치·계정 (15장) + ES Sink 플러그인 |

## 6. 상태 확인과 재시작
```
# 전체 상태 한 번에
[adminb@kafka1 ~]$ curl -s "http://kafka1:8083/connectors?expand=status" | python3 -c '
import json,sys
for n,v in sorted(json.load(sys.stdin).items()):
    s=v["status"]; print(n, s["connector"]["state"], [t["state"] for t in s["tasks"]])'
> es-sink-clickstream RUNNING ['RUNNING']
> jdbc-sink-companies RUNNING ['RUNNING']
> ... (25줄 모두 RUNNING)

# 하나의 상태. FAILED면 trace에 원인이 있다
[adminb@kafka1 ~]$ curl -s http://kafka1:8083/connectors/jdbc-sink-player-counts/status | python3 -m json.tool

# 실패한 작업만 다시 시작
[adminb@kafka1 ~]$ curl -s -X POST "http://kafka1:8083/connectors/jdbc-sink-player-counts/restart?includeTasks=true&onlyFailed=true"
```
> <- 설정 내용을 보는 `GET /connectors/<이름>/config`는 비밀번호가 그대로 나옵니다. 화면 공유·채팅에 붙이지 않습니다.
> <- 원인을 고치지 않고 재시작하면 같은 메시지에서 다시 실패합니다. trace를 먼저 봅니다.

```
# 데이터가 실제로 들어갔는지 (Replica에서 읽기)
[adminb@mariadb-re ~]$ mariadb -u <계정> -p gamenuri -e "SELECT COUNT(*) FROM player_counts;"
> 1000
```
> <- 단계별 데이터 확인(토픽 → MariaDB → Replica)은 이고은 `11-connect-데이터확인.md`에 자세히 있습니다.

Connect 상태 지표:
```
# kafka_exporter는 작업이 FAILED인지 모른다. 1분마다 상태를 읽어 node_exporter 파일로 내보낸다 (kafka1)
[adminb@kafka1 ~]$ cat /var/lib/node_exporter/textfile/kafka_connect.prom | head
> kafka_connect_task_failed{connector="jdbc-sink-games"} 0
> kafka_connect_tasks{connector="jdbc-sink-games",state="RUNNING"} 1
> kafka_connect_connector_running{connector="jdbc-sink-games"} 1
```
> <- 스크립트 `infra/kafka/connect-status-exporter.sh`, 타이머와 경보 규칙은 16장.

## 7. 지킬 것
- 커넥터 설정은 `pipeline/connect/*.json` + `apply.sh`로만 바꿉니다. REST로 직접 고치면 레포와 달라집니다.
- 커넥터 삭제·offset 초기화(처음부터 다시 넣기)는 팀장 확인 후. ⚠ 되돌릴 수 없음.
- Connect 재시작은 한 대씩. 작업이 다른 대로 넘어간 것을 보고 다음 대.
- 메시지 형식(필드 이름·타입)을 바꾸면 커넥터 `pk.fields`와 테이블을 같이 바꿉니다. 테스트 `test_connect_configs.py`를 돌립니다.

## 8. 겪은 문제
| 문제 | 원인 | 해결 |
|---|---|---|
| JDBC가 Replica로 접속해 쓰기 실패 | 접속 주소가 mariadb-re | `mariadb-pr`로 (#20) |
| upsert가 INSERT로만 동작 | DB 종류를 못 알아냄 | `dialect.name=MySqlDatabaseDialect` |
| (작성 때 미리 막음) `envsubst`를 그냥 돌리면 `TimestampConverter$Value`의 `$Value`, `${topic}`이 지워짐 | 모든 `$변수`를 바꾸려 함 | 바꿀 변수 5개만 지정, 남은 `${}` 검사 |
| player_counts FAILED (`Unparseable date …029971Z`) | 패턴 `…ssX`가 소수 초를 못 읽음 | 패턴에서 `X` 제거 (#68), 실패한 작업 재시작 → 1000줄 들어옴 |
| MongoDB TTL이 안 걸림 | `ingested_at`이 Long | `TimestampConverter`로 Date (#82) |
| 리뷰가 `raw_steam`과 `reviews`에 이중 저장 | `mongo-sink-raw`가 리뷰도 받음 | `Filter` exclude (#127) |
| 11/24 가격 커넥터 2개 FAILED (`missing fields variant_name`) | refiner가 새 칸을 보내기 시작한 뒤 `erd_alter_1124`가 적용됨 | 테이블 변경 확인 후 `restart?includeTasks=true&onlyFailed=true` |
| kafka1 레포 `git pull` 실패 (`dubious ownership`, `unable to unlink … Permission denied`) | 누군가 `sudo git pull`로 root 소유 파일이 생김 | `safe.directory`, `chown adminb:gamenuri`·`chmod g+w`(.venv·.env 제외), `core.sharedRepository group`. 서버 레포 `git`에는 `sudo` 금지 |

## 9. 남은 일
- `price_history`는 insert라 같은 메시지를 다시 받으면 줄이 겹칠 수 있습니다(Backend가 합쳐 읽음, #48).
- 연결 테이블(`game_genres` 등)은 행을 지우지 않습니다. 원본에서 빠진 장르·태그는 옛 행이 남습니다.
- 11/24 전에 `raw_steam`에 들어간 리뷰, `ingested_at`이 Long인 옛 문서는 남아 있습니다.
- ⚠ 미확인: refiner가 Kafka 쓰기 실패(전달 실패)를 받았을 때 commit을 건너뛰는지(이고은 확인 필요).
