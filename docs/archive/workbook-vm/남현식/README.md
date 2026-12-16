# 남현식 워크북: Kafka·Connect·ES·모니터링 (12~17)

팀 구축 워크북(`docs/archive/workbook-vm/김준영/01~07`)과 이고은 워크북(`docs/archive/workbook-vm/이고은/08~11`)에 **이어서 읽는** 문서입니다. 번호를 12부터 시작합니다.
목표는 "처음 보는 사람이 이 문서만 보고 같은 서버를 다시 만들 수 있게"입니다.
원본 기록은 레포의 `infra/kafka/README.md`, `pipeline/connect/README.md`, `infra/elk/README.md`, `infra/monitoring/README.md`이고, 이 워크북은 그 내용을 **입력 순서대로** 다시 쓴 것입니다.

## 목차
| 순서 | 문서 | 서버 | 내용 |
|---|---|---|---|
| 12 | [12-구상.md](12-구상.md) | - | Kafka를 왜 쓰는지, 투표 5대·복사본 3개·토픽 설계와 이유 |
| 13 | [13-kafka-클러스터.md](13-kafka-클러스터.md) | kafka1~3, backup, monitoring | KRaft 클러스터 설치, 토픽 만들기, 장애 시험, 운영 설정 |
| 14 | [14-kafka-connect.md](14-kafka-connect.md) | kafka1~3 | Connect 분산 모드, 플러그인, 커넥터 25개 설정과 이유 |
| 15 | [15-es-kibana-monstache.md](15-es-kibana-monstache.md) | elk, proxy, kafka1 | ES·Kibana·Monstache 설치, 인덱스, Kibana 대시보드, 별칭 검색, 검색 벤치마크 |
| 16 | [16-모니터링.md](16-모니터링.md) | monitoring, 전체 17대, kafka1, backup | Prometheus·Alertmanager·Slack·Grafana, exporter 연결, 경보 규칙, 백업 알림 |
| 17 | [17-작업내역.md](17-작업내역.md) | - | 날짜별 작업, 결정과 이유, 겪은 문제, 남은 일 (Kafka·Connect, ES, 모니터링) |

> <- 읽는 순서: VM·네트워크·계정은 `docs/archive/workbook-vm/김준영/01-공통준비.md`, MariaDB·MongoDB는 `02`·`04`에서 끝낸 뒤 13번부터 합니다.
> <- 14번(커넥터 등록)은 이고은 `09-erd-테이블.md`(테이블 만들기)와 `10-정제프로그램.md`(refined 토픽을 채우는 정제기)가 있어야 데이터가 들어갑니다. 등록 후 데이터 확인은 이고은 `11-connect-데이터확인.md`.

## 표기 방법 (팀 워크북과 같음)
```
# 회색 줄 : 바로 아래 명령이 하는 일
[adminb@서버이름 ~]$ 실제로 입력하는 명령
> 설정 내용, 명령 결과
```
> <- 명령 앞의 `[adminb@서버이름 ~]$`에서 **서버 이름을 꼭 확인**합니다. 모르면 `hostname`을 먼저 입력합니다.
> <- MobaXterm MultiExec으로 여러 대에 같은 명령을 넣을 때는 **Exclude 목록을 먼저 확인**합니다.
> <- `<꺾쇠>` 값은 환경에 맞게 바꿔서 입력합니다. 비밀번호는 문서·채팅·명령 인자에 남기지 않고 `.env`(권한 600)에만 둡니다.
> <- `⚠ 미확인`은 실행 기록이 없는 것, `⚠ 되돌릴 수 없음`은 실행 전에 팀장 확인이 필요한 것입니다.
> <- 기본 계정은 `adminb`, 필요한 곳에만 `sudo`. 서버 레포의 `git`에는 `sudo`를 붙이지 않습니다.

## 다루지 않는 것
| 내용 | 문서 |
|---|---|
| VM 만들기, 고정 IP, `/etc/hosts`, 팀 계정 | `docs/archive/workbook-vm/김준영/01-공통준비.md` (김준영) |
| MariaDB·MongoDB 서버, 테이블·컬렉션·인덱스 | `docs/archive/workbook-vm/김준영/02`·`04` (김준영), `docs/archive/workbook-vm/이고은/09` |
| 수집기(proxy의 타이머) | 한예찬 담당 (`infra/collector/`) |
| 정제기(refiner) 코드와 규칙 | `docs/archive/workbook-vm/이고은/10-정제프로그램.md` |
| ES·Kibana·Monstache, 모니터링 | [15번](15-es-kibana-monstache.md)·[16번](16-모니터링.md) |
| Loki·Alloy 설치, DB exporter(mysqld·mongodb) 설치 | `infra/monitoring/README.md` |

## 전체 구조
```
[proxy 수집기] ──raw.*──▶ ┌──────────── Kafka 클러스터 (KRaft) ────────────┐
[Backend]   ──clickstream▶│ kafka1  kafka2  kafka3   : 브로커 + 투표         │
                          │ backup  monitoring       : 투표만 (데이터 없음)  │
                          └──────┬──────────────────────────┬──────────────┘
                     raw.* 읽기 │                           │ refined.*, raw.*, clickstream 읽기
                                ▼                           ▼
                     [refiner (kafka1)]          [Kafka Connect kafka1~3, 커넥터 25개]
                      raw → refined.* 쓰기         ├─ JDBC 19개  ──▶ MariaDB (mariadb-pr)
                                                    ├─ Mongo 5개  ──▶ MongoDB (rs0) ──Monstache──▶ ES
                                                    └─ ES 1개     ──▶ ES clickstream-YYYY.MM.dd
```
