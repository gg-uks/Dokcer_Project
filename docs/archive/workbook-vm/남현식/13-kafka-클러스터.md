# 13. Kafka 클러스터 (kafka1~3, backup, monitoring)

메시지를 받아 두고 나눠 주는 Kafka 3.8.0 KRaft 클러스터입니다. 브로커 3대(kafka1~3)와 투표 전용 2대(backup, monitoring)로 만듭니다.
설계 이유는 [12-구상.md](12-구상.md). (구축 2026-11-20~21, `infra/kafka/README.md`가 원본 기록)

## 0. 만드는 것
```
           투표(9093) ◀───────────────▶ 5대 모두
[kafka1] [kafka2] [kafka3]          [backup]       [monitoring]
 broker+controller (9092, 9093)      controller만    controller만 (10.0.2.1에만 열림)
 Connect 8083 (14장)                 (9093)          (9093)
```
| 항목 | kafka1~3 | backup | monitoring |
|---|---|---|---|
| node.id | 1 / 2 / 3 | 4 | 5 |
| 역할 | broker, controller | controller | controller |
| Kafka 메모리 | 1G (Connect 512M 따로) | 192M | 256M |
| 데이터 폴더 | `/DATA/kafka` | `/var/lib/kafka-meta` | `/DATA/kafka-meta` |
| 프로그램 로그 | `/DATA/kafka-applog` (Connect `/DATA/connect-applog`) | `/var/log/kafka` | `/DATA/kafka-applog` |
| 버전 | Kafka 3.8.0 (Scala 2.13), Java 21, Rocky Linux 10, SELinux Enforcing | 같음 | 같음 |

> <- 클러스터 ID는 `5CwAAL18QCS90wZSozhe7w` 입니다(새로 만들 때는 6절에서 새로 뽑습니다).
> <- backup에는 `/DATA`가 없어서 `/var/lib`·`/var/log` 아래를 씁니다.

레포 파일:
| 파일 | 서버 위치 |
|---|---|
| `infra/kafka/server.properties.broker.example` | kafka1~3 `/etc/kafka/server.properties` |
| `infra/kafka/server.properties.controller.example` | backup·monitoring `/etc/kafka/server.properties` |
| `infra/kafka/systemd/kafka.service` | 5대 `/etc/systemd/system/kafka.service` |
| `infra/kafka/systemd/kafka-log-cleanup.service`·`.timer` | 5대 |
| `infra/kafka/systemd/kafka-exporter.service` | kafka1 |
| `infra/kafka/create-topics.sh` | kafka1에서 실행 |

## 1. 사전 확인 (5대)
```
# 대상 VM이 맞는지, 디스크·메모리가 충분한지
[adminb@kafka1 ~]$ hostname
[adminb@kafka1 ~]$ df -h / /DATA
[adminb@kafka1 ~]$ free -h

# 5대의 이름이 모두 풀리는지 (설정 파일에는 IP가 아니라 이름을 쓴다)
[adminb@kafka1 ~]$ getent hosts kafka1 kafka2 kafka3 backup monitoring
> 10.0.x.x   kafka1
> ... (5줄)
```
> <- 5줄이 안 나오면 `/etc/hosts`부터 고칩니다(01-공통준비).

```
# GUI를 꺼서 메모리 확보 (kafka1~3)
[adminb@kafka1 ~]$ sudo systemctl set-default multi-user.target && sudo systemctl isolate multi-user.target

# Java 21 (5대)
[adminb@kafka1 ~]$ sudo dnf install -y java-21-openjdk-headless
[adminb@kafka1 ~]$ java -version
> openjdk version "21..."
```

## 2. Kafka 설치 (kafka1에서 받고 나머지는 복사)
```
# kafka1에서만 받는다
[adminb@kafka1 ~]$ curl -fLO https://archive.apache.org/dist/kafka/3.8.0/kafka_2.13-3.8.0.tgz
[adminb@kafka1 ~]$ sha512sum kafka_2.13-3.8.0.tgz

# 나머지 4대로 복사 (kafka2 예시, kafka3·backup·monitoring도 같게)
[adminb@kafka1 ~]$ scp kafka_2.13-3.8.0.tgz adminb@kafka2:~/
[adminb@kafka2 ~]$ sha512sum kafka_2.13-3.8.0.tgz
```
> <- archive.apache.org는 연속 다운로드를 크게 제한합니다(두 번째부터 45분 예상). 5대가 각자 받지 말고 `scp`로 복사하고, `sha512sum` 값이 kafka1과 같은지 봅니다.

```
# 압축 풀기, 버전 없는 경로(/opt/kafka) 링크, 전용 사용자 (5대)
[adminb@kafka1 ~]$ sudo tar -xzf kafka_2.13-3.8.0.tgz -C /opt && sudo ln -sfn /opt/kafka_2.13-3.8.0 /opt/kafka
[adminb@kafka1 ~]$ sudo useradd -r -M -d /opt/kafka -s /sbin/nologin kafka

# 폴더 만들기 (kafka1~3)
[adminb@kafka1 ~]$ sudo mkdir -p /DATA/kafka /DATA/kafka-applog /DATA/connect-applog /etc/kafka
[adminb@kafka1 ~]$ sudo chown -R kafka:kafka /opt/kafka_2.13-3.8.0 /DATA/kafka /DATA/kafka-applog /DATA/connect-applog /etc/kafka

# backup은 /DATA가 없다
[adminb@backup ~]$ sudo mkdir -p /var/lib/kafka-meta /var/log/kafka /etc/kafka
[adminb@backup ~]$ sudo chown -R kafka:kafka /opt/kafka_2.13-3.8.0 /var/lib/kafka-meta /var/log/kafka /etc/kafka

# monitoring
[adminb@monitoring ~]$ sudo mkdir -p /DATA/kafka-meta /DATA/kafka-applog /etc/kafka
[adminb@monitoring ~]$ sudo chown -R kafka:kafka /opt/kafka_2.13-3.8.0 /DATA/kafka-meta /DATA/kafka-applog /etc/kafka

# kafka-*.sh 명령을 경로 없이 쓰기 (5대)
[adminb@kafka1 ~]$ echo 'export PATH=$PATH:/opt/kafka/bin' | sudo tee /etc/profile.d/kafka.sh
[adminb@kafka1 ~]$ source /etc/profile.d/kafka.sh
```
> <- 여러 줄을 붙여 넣다가 `Ctrl+C`를 누르면 **다운로드만 멈추고 다음 줄(tar)은 실행**됩니다. 덜 받은 파일로 압축이 풀린 적이 있습니다. 중요한 단계는 `&&`로 이어서 앞이 실패하면 멈추게 합니다.

## 3. 설정 파일
브로커(kafka1~3)는 `${ID}`, `${NAME}`만 바꿉니다.
```
# 레포 예시를 복사한 뒤 값 채우기 (kafka1 예시: ID=1, NAME=kafka1)
[adminb@kafka1 ~]$ export ID=1 NAME=kafka1
[adminb@kafka1 ~]$ envsubst '${ID} ${NAME}' < /opt/game-nuri/repo/infra/kafka/server.properties.broker.example | sudo tee /etc/kafka/server.properties >/dev/null
[adminb@kafka1 ~]$ sudo chown kafka:kafka /etc/kafka/server.properties
```
파일 내용(핵심):
```
> process.roles=broker,controller
> node.id=1
> controller.quorum.voters=1@kafka1:9093,2@kafka2:9093,3@kafka3:9093,4@backup:9093,5@monitoring:9093
> controller.quorum.fetch.timeout.ms=5000
> listeners=PLAINTEXT://:9092,CONTROLLER://:9093
> advertised.listeners=PLAINTEXT://kafka1:9092
> inter.broker.listener.name=PLAINTEXT
> controller.listener.names=CONTROLLER
> listener.security.protocol.map=CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT
> log.dirs=/DATA/kafka
> num.partitions=3
> default.replication.factor=3
> min.insync.replicas=2
> offsets.topic.replication.factor=3
> transaction.state.log.replication.factor=3
> transaction.state.log.min.isr=2
> auto.create.topics.enable=false
> log.retention.hours=168
```
> <- `controller.quorum.voters`는 **5대 모두 글자 하나까지 같아야** 합니다. 하나라도 다르면 투표가 안 맞습니다.
> <- `advertised.listeners`에 IP가 아니라 이름(`kafka1`)을 씁니다. 클라이언트가 이 주소로 다시 접속합니다.
> <- `controller.quorum.fetch.timeout.ms=5000`은 11/26에 추가했습니다(9절). 처음 설치할 때부터 넣어 둡니다.

투표 전용(backup·monitoring)은 `${ID}`, `${NAME}`, `${META}`를 바꿉니다.
```
[adminb@backup ~]$ export ID=4 NAME=backup META=/var/lib/kafka-meta
[adminb@backup ~]$ envsubst '${ID} ${NAME} ${META}' < <레포 경로>/infra/kafka/server.properties.controller.example | sudo tee /etc/kafka/server.properties >/dev/null
[adminb@backup ~]$ sudo chown kafka:kafka /etc/kafka/server.properties

# monitoring은 ID=5 NAME=monitoring META=/DATA/kafka-meta
```
```
> process.roles=controller
> node.id=4
> controller.quorum.voters=1@kafka1:9093,2@kafka2:9093,3@kafka3:9093,4@backup:9093,5@monitoring:9093
> controller.quorum.fetch.timeout.ms=5000
> listeners=CONTROLLER://backup:9093
> controller.listener.names=CONTROLLER
> listener.security.protocol.map=CONTROLLER:PLAINTEXT
> log.dirs=/var/lib/kafka-meta
```
> <- `listeners`에 이름을 써서 **내부 주소에만** 엽니다. monitoring은 외부(192.168.0.x)와 내부(10.0.2.1) 주소를 둘 다 가진 게이트웨이라, `:9093`으로 쓰면 바깥에도 열립니다.
> <- 레포가 없는 VM(backup 등)은 kafka1에서 `scp`로 예시 파일을 복사해 씁니다. ⚠ 미확인: 각 VM에서 어느 경로로 복사했는지 기록 없음.

## 4. 서비스 파일 (5대)
```
[adminb@kafka1 ~]$ sudo cp <레포 경로>/infra/kafka/systemd/kafka.service /etc/systemd/system/kafka.service
```
```
> [Service]
> User=kafka
> Group=kafka
> Environment="KAFKA_HEAP_OPTS=-Xms1g -Xmx1g"
> Environment="KAFKA_OPTS=-Djava.net.preferIPv4Stack=true"
> Environment="KAFKA_JMX_OPTS=-Djava.rmi.server.hostname=127.0.0.1"
> Environment="LOG_DIR=/DATA/kafka-applog"
> ExecStart=/opt/kafka/bin/kafka-server-start.sh /etc/kafka/server.properties
> ExecStop=/opt/kafka/bin/kafka-server-stop.sh
> SuccessExitStatus=143
> Restart=on-failure
> RestartSec=5
> LimitNOFILE=100000
```
> <- VM마다 바꾸는 줄: `KAFKA_HEAP_OPTS`(backup `-Xms192m -Xmx192m`, monitoring `-Xms256m -Xmx256m`), `LOG_DIR`(backup `/var/log/kafka`).
> <- `preferIPv4Stack`: 자기 이름이 IPv6 링크 로컬(`fe80::`)로 먼저 풀려서 접속이 꼬인 적이 있습니다.
> <- `KAFKA_JMX_OPTS`: 비워 두면 Kafka 시작 스크립트가 **인증 없는 JMX를 0.0.0.0 임의 포트에** 엽니다(11/23 5대 모두 확인). 값을 채워서 기본 동작을 막습니다.
> <- `SuccessExitStatus=143`: 정상 중지(SIGTERM)의 종료 코드 143을 성공으로 봅니다. 없으면 `systemctl stop` 뒤 상태가 `failed`로 보입니다.

## 5. 방화벽
kafka1~3·backup은 firewalld가 켜져 있었습니다(`docs/network.md`의 "끔"과 달랐음). monitoring은 게이트웨이라 손대지 않습니다.
```
# kafka1~3: 브로커 9092, 투표 9093, Connect 8083, node_exporter 9100
[adminb@kafka1 ~]$ sudo firewall-cmd --permanent --add-port=9092/tcp --add-port=9093/tcp --add-port=8083/tcp --add-port=9100/tcp
# kafka1만: kafka_exporter 9308
[adminb@kafka1 ~]$ sudo firewall-cmd --permanent --add-port=9308/tcp
# backup: 투표 9093, node_exporter 9100
[adminb@backup ~]$ sudo firewall-cmd --permanent --add-port=9093/tcp --add-port=9100/tcp

[adminb@kafka1 ~]$ sudo firewall-cmd --reload
[adminb@kafka1 ~]$ sudo firewall-cmd --list-ports
```
> <- 이 단계를 빼면 브로커끼리 `No route to host`가 납니다.
> <- 팀 결정(11/22)은 "내부 VM firewalld 끔"입니다. Kafka VM은 김준영과 함께 끄기로 했고 아직 남아 있습니다(17장 남은 일).

## 6. 포맷 (처음 한 번만)
```
# 클러스터 ID는 한 대에서 한 번만 만든다
[adminb@kafka1 ~]$ kafka-storage.sh random-uuid
> <클러스터 ID>

# 5대 모두 같은 ID로 포맷
[adminb@kafka1 ~]$ export CID=<클러스터 ID>
[adminb@kafka1 ~]$ sudo -u kafka /opt/kafka/bin/kafka-storage.sh format -t "$CID" -c /etc/kafka/server.properties
> Formatting /DATA/kafka with metadata.version 3.8-IV0.
```
> <- ⚠ 되돌릴 수 없음: 이미 돌고 있는 클러스터에서 포맷하면 그 VM의 데이터가 사라집니다. 재포맷은 팀장 확인 후.
> <- 5대가 **같은 클러스터 ID**여야 서로를 받아 줍니다.

## 7. 기동과 확인
```
# 5대 동시에 켠다 (MultiExec). 과반 3대가 모여야 리더가 뽑힌다
[adminb@kafka1 ~]$ sudo systemctl daemon-reload && sudo systemctl enable --now kafka
[adminb@kafka1 ~]$ systemctl is-active kafka
> active

# 투표 상태: 5대가 모두 투표자인지
[adminb@kafka1 ~]$ kafka-metadata-quorum.sh --bootstrap-server kafka1:9092 describe --status
> ClusterId:              5CwAAL18QCS90wZSozhe7w
> LeaderId:               <1~5 중 하나>
> CurrentVoters:          [1,2,3,4,5]

# 5대가 리더를 다 따라왔는지
[adminb@kafka1 ~]$ kafka-metadata-quorum.sh --bootstrap-server kafka1:9092 describe --replication
> NodeId  LogEndOffset  Lag  ...  Status
> 1       ...           0         Leader/Follower
> ... (5줄, Lag 0)
```
> <- `CurrentVoters: [1,2,3,4,5]`와 5대 모두 `Lag 0`이면 성공입니다.

## 8. 토픽 만들기 (kafka1)
```
[adminb@kafka1 ~]$ cd /opt/game-nuri/repo
[adminb@kafka1 repo]$ bash infra/kafka/create-topics.sh
> clickstream
> raw.console
> raw.igdb
> ...
> refined.unmatched
```
스크립트 내용(핵심):
```
> create() { kafka-topics.sh --bootstrap-server $BS --create --if-not-exists --topic "$1" --partitions 3 --replication-factor 3 --config retention.ms="$2"; }
> for t in raw.price raw.console raw.steam raw.igdb; do create $t $((7*D)); done
> for t in refined.games refined.prices ... clickstream; do create $t $((3*D)); done
> for t in refined.game_store_ids ... refined.game_series_map; do create $t $((3*D)); done
```
> <- `--if-not-exists`라 여러 번 돌려도 됩니다. 토픽을 추가할 때는 이 파일에 한 줄 넣고 다시 돌립니다(11/23 `refined.review_stats` 추가 때 그렇게 함).
> <- `min.insync.replicas`는 토픽에 넣지 않습니다. 넣으면 2대 장애 때 브로커 기본값만 바꾸는 절차(10절)가 토픽 설정에 막힙니다.

```
# 확인: 리더가 1·2·3에 흩어지고 Isr이 3개
[adminb@kafka1 ~]$ kafka-topics.sh --bootstrap-server kafka1:9092 --describe --topic raw.price
> Topic: raw.price  Partition: 0  Leader: 1  Replicas: 1,2,3  Isr: 1,2,3
> Topic: raw.price  Partition: 1  Leader: 2  Replicas: 2,3,1  Isr: 2,3,1
> Topic: raw.price  Partition: 2  Leader: 3  Replicas: 3,1,2  Isr: 3,1,2

# 토픽 내용 보기 (처음부터 5개만)
[adminb@kafka1 ~]$ kafka-console-consumer.sh --bootstrap-server kafka1:9092 --topic raw.price --from-beginning --max-messages 5
```
> <- 시험 메시지는 `test.smoke`(보관 1시간)에만 넣습니다. 실제 토픽에 넣으면 Connect와 refiner가 읽어 DB에 들어갑니다.

## 9. 컨트롤러 리더 교체 줄이기 (11/26 추가)
증상: 경보에 컨트롤러 리더 교체가 하루 4~5번 찍혔습니다.
조사 결과:
- GC·부하 아님. 가장 바쁜 04~05시(수집)에는 오히려 교체가 없었습니다.
- 교체 직전에 **backup(00:12, 03:11) 또는 monitoring(09:48)이 먼저 끊겼습니다.** 03:11은 backup의 03:00 백업 작업과 겹칩니다.
- Kafka 3.8에는 **Pre-Vote(KIP-996, 4.0부터)가 없어서**, 투표 노드 하나가 2초(기본값) 넘게 리더 소식을 못 받으면 선거 번호(epoch)를 올리고 후보로 나섭니다. 돌아오면 그 번호 때문에 멀쩡한 리더가 물러납니다.

조치: 대기 시간을 5초로 늘려 짧은 끊김은 넘깁니다. 5대 모두 같은 값을 넣고 **한 대씩** 재시작합니다.
```
# 1) 백업 후 한 줄 추가 (5대 각각)
[adminb@backup ~]$ sudo cp -a /etc/kafka/server.properties /etc/kafka/server.properties.bak-1126
[adminb@backup ~]$ echo 'controller.quorum.fetch.timeout.ms=5000' | sudo tee -a /etc/kafka/server.properties

# 2) 재시작 (투표 전용부터, 한 대씩)
[adminb@backup ~]$ sudo systemctl restart kafka

# 3) 다음 대로 넘어가기 전에: 5대 Lag 0, 브로커라면 Isr 3개
[adminb@kafka1 ~]$ kafka-metadata-quorum.sh --bootstrap-server kafka1:9092 describe --replication
[adminb@kafka1 ~]$ kafka-topics.sh --bootstrap-server kafka1:9092 --describe --under-replicated-partitions
> (아무것도 안 나오면 정상)

# 4) 적용 확인: 로그 대신 실행 중인 값을 직접 묻는다 (node.id 1~5 각각)
[adminb@kafka1 ~]$ kafka-configs.sh --bootstrap-controller kafka1:9093 --describe --entity-type brokers --entity-name 4 --all | grep quorum.fetch
> controller.quorum.fetch.timeout.ms=5000 sensitive=false synonyms={STATIC_BROKER_CONFIG:...=5000, DEFAULT_CONFIG:...=2000}
```
> <- 순서: backup → monitoring → kafka3 → kafka2 → kafka1. 브로커는 앞 대의 `Isr`이 3개로 돌아온 뒤에 다음 대를 끕니다.
> <- 로그(`server.log`)에서 설정값을 grep하면 안 됩니다. 시작할 때 한 번만 찍히고, 로그가 시간별로 나뉘어 옛 값(11/20 시작 때)만 남아 있었습니다.
> <- 대가: 진짜 리더가 죽었을 때 알아채는 데 최대 5초가 걸립니다. 그동안 메타데이터 변경만 멈추고 메시지 읽기·쓰기는 계속됩니다.
> <- 레포 반영: PR #177 (예시 파일 두 개에 추가). 경보 완화는 모니터링 쪽(16장)에서 따로 했습니다.

## 10. 장애 시험 (11/20~21)
| 시나리오 | 방법 | 결과 |
|---|---|---|
| 브로커 1대 중단 | `sudo systemctl stop kafka` (kafka2) | 파티션 리더·컨트롤러 리더가 자동으로 넘어가고 쓰기·읽기 계속. 복구 후 `Isr` 3개, 약 5분 뒤 리더도 원래 자리 |
| 브로커 2대 중단 | kafka2·kafka3 중단 | 투표 과반(1·4·5) 유지, 쓰기는 `NOT_ENOUGH_REPLICAS`로 거부 (데이터 보호) |
| 2대 중단 중 1대 운영 | 아래 명령 | kafka1 혼자 처리. 복구 후 되돌림 |
| Connect 1대 중단 | `sudo systemctl stop kafka-connect` | 1분 뒤 작업이 다른 대로 넘어가 이어서 처리 |

```
# 2대 장애 때만: 복사본 1개로도 쓰기 허용
[adminb@kafka1 ~]$ kafka-configs.sh --bootstrap-server kafka1:9092 --alter --entity-type brokers --entity-default --add-config min.insync.replicas=1

# 복구해서 Isr이 3개로 돌아오면 반드시 되돌린다
[adminb@kafka1 ~]$ kafka-configs.sh --bootstrap-server kafka1:9092 --alter --entity-type brokers --entity-default --delete-config min.insync.replicas
```
> <- 3대 이상 죽으면 투표 과반이 없어서 이 명령조차 안 됩니다.
> <- 시험 중 콘솔 producer는 재시도 3번 뒤 메시지를 버렸습니다. 수집기는 `delivery.timeout.ms`(60초)를 넉넉히 둡니다.
> <- 거부된 뒤 같은 producer로 계속 쓰면 `OUT_OF_ORDER_SEQUENCE_NUMBER`가 납니다. producer를 새로 만들면 됩니다.

## 11. 운영 도구
```
# 프로그램 로그 정리: 7일 지난 시간별 로그 삭제 (5대, 폴더는 VM마다 다름)
[adminb@kafka1 ~]$ sudo cp <레포 경로>/infra/kafka/systemd/kafka-log-cleanup.{service,timer} /etc/systemd/system/
[adminb@kafka1 ~]$ sudo systemctl daemon-reload && sudo systemctl enable --now kafka-log-cleanup.timer
```
> <- Kafka는 `server.log`를 시간별 파일로 나누기만 하고 지우지 않습니다. 메시지 데이터(`/DATA/kafka`)는 토픽 보관 기간에 따라 Kafka가 지우므로 다른 이야기입니다.
> <- `ExecStart`의 폴더를 VM에 맞게 고칩니다(backup `/var/log/kafka`, monitoring `/DATA/kafka-applog`).

```
# kafka_exporter 1.11.0 (kafka1만, 포트 9308)
[adminb@kafka1 ~]$ sudo useradd -r -M -s /sbin/nologin kafka_exporter
[adminb@kafka1 ~]$ sudo install -m 0755 /tmp/kafka_exporter-1.11.0.linux-amd64/kafka_exporter /usr/local/bin/kafka_exporter
[adminb@kafka1 ~]$ sudo cp <레포 경로>/infra/kafka/systemd/kafka-exporter.service /etc/systemd/system/
[adminb@kafka1 ~]$ sudo systemctl daemon-reload && sudo systemctl enable --now kafka-exporter
[adminb@kafka1 ~]$ curl -s http://kafka1:9308/metrics | grep '^kafka_brokers '
> kafka_brokers 3
```
> <- `/tmp`에서 옮길 때 `mv`가 아니라 `install`을 씁니다. SELinux Enforcing이라 `mv`하면 임시 파일 레이블이 남아 실행이 막힐 수 있습니다.
> <- node_exporter(5대, 9100)와 Prometheus 연결은 16장.

## 12. 확인 (모아서)
```
[adminb@kafka1 ~]$ kafka-metadata-quorum.sh --bootstrap-server kafka1:9092 describe --status | grep -E 'LeaderId|CurrentVoters'
[adminb@kafka1 ~]$ kafka-topics.sh --bootstrap-server kafka1:9092 --list | wc -l
> 33   (사용자 28 + test.smoke + 내부 4. ⚠ 미확인: 정확한 숫자는 삭제 예정 토픽 정리 여부에 따라 다름)
[adminb@kafka1 ~]$ kafka-topics.sh --bootstrap-server kafka1:9092 --describe --under-replicated-partitions
> (아무것도 안 나오면 정상)
[adminb@kafka1 ~]$ curl -s http://kafka1:9308/metrics | grep '^kafka_brokers '
> kafka_brokers 3
```

## 13. 지킬 것
- 토픽 삭제, offset 초기화, 재포맷은 **팀장 확인 후**.
- 점검은 **한 대씩**. 다음 대는 앞 대의 `Isr`이 3개로 돌아온 뒤에 끕니다.
- 5대의 Kafka 버전, `controller.quorum.voters`, `controller.quorum.fetch.timeout.ms`를 같게 유지합니다.
- 설정 파일에는 IP 대신 호스트 이름을 씁니다.

## 14. 겪은 문제
| 문제 | 원인 | 해결 |
|---|---|---|
| 브로커끼리 `No route to host` | firewalld가 켜져 있었다 | 5절 포트 열기 |
| 자기 호스트 이름이 `fe80::`로 해석 | IPv6 링크 로컬이 먼저 나옴 | `-Djava.net.preferIPv4Stack=true` |
| 다운로드 45분 예상 | archive.apache.org 연속 다운로드 제한 | kafka1에서 받아 `scp` |
| 덜 받은 파일로 압축이 풀림 | 붙여 넣기 중 `Ctrl+C`는 다운로드만 멈춤 | 다시 받아 덮어씀. `&&`로 연결 |
| `systemctl stop` 후 `failed` | Java 종료 코드 143 | `SuccessExitStatus=143` |
| 인증 없는 JMX 포트가 열려 있음 | `KAFKA_JMX_OPTS`가 비면 기본으로 켬 | 서비스 파일에 값 채움 (PR #81) |
| 컨트롤러 리더가 하루 4~5번 바뀜 | 3.8에 Pre-Vote 없음 + 투표 노드 순간 끊김 | 대기 5초 (9절, PR #177) |
| 설정값을 로그에서 찾으니 옛 값 | 시작 때만 찍히고 로그가 나뉨 | `kafka-configs.sh --bootstrap-controller ... --describe --all` |

## 15. 남은 일
- Kafka VM(kafka1~3, backup) firewalld 끄기 — 김준영과 함께 한 대씩.
- `test.smoke`와 쓰지 않는 토픽 정리 — ⚠ 되돌릴 수 없음, 팀장 확인 후.
- 발표 전 VM 스냅샷, 장애 시연(브로커 1대 중단) 리허설.
- ⚠ 미확인: backup에서 `SIGSTOP`으로 순간 끊김을 일부러 만들어 5초 설정의 효과를 재현하는 시험은 하지 않았습니다.
