# 15. ES·Kibana·Monstache (elk, proxy)

게임 검색·리뷰 키워드·사용자 행동 분석을 맡는 Elasticsearch 8.19.25와 Kibana, MongoDB를 ES로 옮겨 주는 Monstache 6.8.0입니다. 모두 elk VM 한 대에 설치합니다.
(구축 2026-11-23~29, `infra/elk/README.md`·`infra/monstache/README.md`가 원본 기록, 결정은 `docs/decisions.md`)

## 0. 만드는 것
```
MongoDB rs0 (games, reviews, game_aliases) ──Monstache(change stream)──▶ ES games · reviews · game_aliases
Kafka clickstream ──es-sink-clickstream(14장)──▶ 파이프라인 clickstream-game-name ──▶ ES clickstream-YYYY.MM.dd
MariaDB users (mariadb-re) ──es-users-sync(1분)──▶ ES users ──enrich──┘ (게임 이름·사용자 이름 붙이기)

[elk 10.0.2.103]  Elasticsearch :9200 (http, 로그인)   Kibana :5601   Monstache   es-users-sync 타이머   node_exporter :9100
[proxy]           HAProxy :5601 ──▶ elk:5601   (강의실 LAN에서 Kibana 보기, 11/29부터 HTTPS)
[backend1·2]      게임 검색(#5) ──▶ ES games·game_aliases (SEARCH_BACKEND=es, 김준영)
```
| 항목 | 값 |
|---|---|
| VM | `elk` 10.0.2.103, RAM 5.5Gi, vCPU 2, `/` 15G, `/DATA` 20G, Rocky 10 (커널 6.12.0-264), SELinux Enforcing |
| Elasticsearch | 8.19.25 (공식 RPM, 저장소 `enabled=0`), 클러스터 `gamenuri`, 노드 1대, 힙 2GB, 플러그인 `analysis-nori` |
| 데이터·로그 | `/DATA/elasticsearch` · `/var/log/elasticsearch/gamenuri.log` |
| 보안 | 로그인 켬, **HTTP TLS 끔**(`http://elk:9200`), 접속 범위 `["_local_", "_site_"]` |
| 계정 | `elastic` 하나를 사람·Connect·Monstache·Backend가 같이 씀, `kibana_system`은 Kibana 키스토어에만 |
| Kibana | 8.19.25, `server.host: "elk"`, Node 힙 1GB |
| Monstache | 6.8.0, systemd `monstache`(DynamicUser), `resume = false` |
| 인덱스 | `games` 1,000 · `reviews` 455,159(11/27) · `game_aliases` 3,827 · `users` 5 · `clickstream-*`(날짜별) — 모두 복사본 0 |

> <- ES가 1대라 복사본을 1로 두면 상태가 계속 yellow입니다. 그래서 모든 인덱스를 `number_of_replicas: 0`으로 만듭니다.
> <- 버전은 Kafka Connect ES Sink 16.0.1(8.x·9.x 지원)과 Monstache 호환을 보고 8.19로 정했습니다(`docs/decisions.md` 11/23).

레포 파일:
| 파일 | 서버 위치 |
|---|---|
| `infra/monstache/games-index.json` · `reviews-index.json` · `game-aliases-index.json` | ES 인덱스 매핑 (Dev Tools 또는 curl로 PUT) |
| `infra/monstache/monstache.toml` | elk `/etc/monstache/monstache.toml` |
| `infra/monstache/monstache.env.example` | elk `/etc/monstache/monstache.env` (root 600) |
| `infra/monstache/monstache.service` | elk `/etc/systemd/system/monstache.service` |
| `infra/elk/clickstream-template.json` · `clickstream-pipeline.json` · `users-index.json` | ES 템플릿·파이프라인·인덱스 |
| `infra/elk/es-users-sync` · `.service` · `.timer` · `.env.example` | elk `/usr/local/bin/`, `/etc/systemd/system/`, `/etc/es-users-sync/env` |
| `infra/elk/kibana-user-activity.esql` | Kibana 대시보드 "사람별 실시간 활동" 표 |
| `infra/haproxy/haproxy.cfg` (`frontend kibana`) | proxy `/etc/haproxy/haproxy.cfg` |
| `pipeline/connect/es-sink-clickstream.json` · `mongo-sink-game-aliases.json` | kafka1 `apply.sh`로 등록 (14장) |

## 1. 사전 확인 (elk)
```
# 대상 VM이 맞는지, 디스크·메모리
[adminb@elk ~]$ hostname
> elk
[adminb@elk ~]$ df -h / /DATA
[adminb@elk ~]$ free -h

# 다른 VM 이름이 풀리는지 (Monstache·Connect가 이름으로 접속한다)
[adminb@elk ~]$ getent hosts elk kafka1 mongodb-pr mongo-se1 mongo-se2 mariadb-re
```
```
# 새 커널이 설치만 돼 있고 적용 전이었다 (실행 6.12.0-124, 설치 6.12.0-264) → 재부팅
[adminb@elk ~]$ uname -r
[adminb@elk ~]$ sudo reboot

# GUI 끄기 (사용 메모리 975Mi → 698Mi)
[adminb@elk ~]$ sudo systemctl set-default multi-user.target && sudo systemctl isolate multi-user.target
```
> <- ES 힙 2GB + Kibana 1GB + Monstache가 5.5Gi에 들어가야 해서 GUI를 끕니다.
> <- 재부팅·스냅샷은 설치 전에 합니다. ⚠ 미확인: 설치 뒤 elk 스냅샷은 찍지 못했습니다(17장 남은 일).

## 2. Elasticsearch 설치
```
# 공식 저장소 (enabled=0: 평소 dnf update에 섞여 버전이 바뀌지 않게)
[adminb@elk ~]$ sudo rpm --import https://artifacts.elastic.co/GPG-KEY-elasticsearch
[adminb@elk ~]$ sudo tee /etc/yum.repos.d/elasticsearch.repo >/dev/null <<'EOF'
> [elasticsearch]
> name=Elasticsearch repository for 8.x packages
> baseurl=https://artifacts.elastic.co/packages/8.x/yum
> gpgcheck=1
> gpgkey=https://artifacts.elastic.co/GPG-KEY-elasticsearch
> enabled=0
> autorefresh=1
> type=rpm-md
> EOF

# 설치 (출력에 자동 생성 비밀번호가 찍히므로 화면에서 거른다. 4절에서 새로 정함)
[adminb@elk ~]$ sudo dnf install -y --enablerepo=elasticsearch 'elasticsearch-8.19.*' 2>&1 | grep -v -i password
[adminb@elk ~]$ rpm -q elasticsearch
> elasticsearch-8.19.25-1.x86_64

# 한국어 형태소 분석기 nori
[adminb@elk ~]$ sudo /usr/share/elasticsearch/bin/elasticsearch-plugin install --batch analysis-nori
> -> Installed analysis-nori
```
> <- nori는 "엘든링을"을 `엘든`+`링`으로 나누고 조사 `을`을 뗍니다. 게임 검색의 띄어쓰기·조사 처리와 리뷰 키워드(⑤)가 이것에 기대고 있습니다.

## 3. 설정 파일
```
# 원본을 남기고 고친다: 데이터 경로, 접속 범위, HTTP TLS 끄기, 클러스터 이름
[adminb@elk ~]$ F=/etc/elasticsearch/elasticsearch.yml
[adminb@elk ~]$ sudo cp -a $F $F.orig
[adminb@elk ~]$ sudo sed -i \
  -e 's|^path.data: /var/lib/elasticsearch|path.data: /DATA/elasticsearch|' \
  -e 's|^http.host: 0.0.0.0|network.host: ["_local_", "_site_"]|' \
  -e '/^xpack.security.http.ssl:/,/^xpack.security.transport.ssl:/ s/enabled: true/enabled: false/' $F
[adminb@elk ~]$ echo 'cluster.name: gamenuri' | sudo tee -a $F >/dev/null
[adminb@elk ~]$ sudo grep -nE '^(path.data|network.host|cluster.name)|enabled:' $F
> path.data: /DATA/elasticsearch
> network.host: ["_local_", "_site_"]
> xpack.security.enabled: true
> xpack.security.http.ssl: enabled: false
> xpack.security.transport.ssl: enabled: true
> cluster.name: gamenuri

# 힙 2GB
[adminb@elk ~]$ printf -- '-Xms2g\n-Xmx2g\n' | sudo tee /etc/elasticsearch/jvm.options.d/heap.options >/dev/null
[adminb@elk ~]$ sudo chown root:elasticsearch /etc/elasticsearch/jvm.options.d/heap.options
[adminb@elk ~]$ sudo chmod 660 /etc/elasticsearch/jvm.options.d/heap.options

# 데이터 폴더
[adminb@elk ~]$ sudo install -d -o elasticsearch -g elasticsearch -m 2750 /DATA/elasticsearch
```
> <- `/etc/elasticsearch`와 `/etc/kibana`는 adminb가 `cd`할 수 없습니다(권한 750). `cd` 후 상대 경로로 고치려다 **홈 폴더에 엉뚱한 `elasticsearch.yml`이 생긴 적**이 있습니다. 항상 전체 경로를 씁니다.
> <- HTTP TLS를 끈 이유: 내부망이고, Connect·Monstache·Backend가 인증서 없이 `http://elk:9200`으로 붙게 하려고. 로그인(아이디·비밀번호)은 켜 둡니다. 노드 간 TLS는 자동 설정 그대로입니다.
> <- `_site_` = 이 VM의 사설 주소(10.0.2.103). 다른 VM이 9200에 붙으려면 필요합니다.

## 4. 기동과 비밀번호
```
[adminb@elk ~]$ sudo systemctl daemon-reload && sudo systemctl enable --now elasticsearch
[adminb@elk ~]$ systemctl is-active elasticsearch
> active

# 비밀번호는 -i 프롬프트로만 정한다 (명령 인자·채팅에 쓰지 않음)
[adminb@elk ~]$ sudo /usr/share/elasticsearch/bin/elasticsearch-reset-password -u elastic -i
> Please confirm that you would like to continue [y/N] y
> Enter password for [elastic]: (입력, 화면에 안 보임)
[adminb@elk ~]$ sudo /usr/share/elasticsearch/bin/elasticsearch-reset-password -u kibana_system -i

# 확인 (-u elastic만 쓰면 curl이 비밀번호를 묻는다)
[adminb@elk ~]$ curl -s -u elastic 'http://elk:9200/?pretty'
> "cluster_name" : "gamenuri",  "number" : "8.19.25"
[adminb@elk ~]$ curl -s -u elastic 'http://elk:9200/_cluster/health?pretty'
> "status" : "green"
[adminb@elk ~]$ curl -s -u elastic 'http://elk:9200/_cat/plugins?v'
> ... analysis-nori 8.19.25

# 다른 VM(kafka1)에서 닿는지: 401이면 연결은 정상 (비밀번호 없이 물었으니 거부)
[adminb@kafka1 ~]$ curl -s -o /dev/null -w '%{http_code}\n' http://elk:9200
> 401
```
> <- ES 계정은 `elastic` 하나로 갑니다(11/23 결정). 학습 프로젝트·내부망이고, 프로그램마다 계정과 권한을 따로 관리하는 비용이 커서입니다. 나중에 계정을 나눠도 데이터는 그대로입니다.
> <- `elastic` 비밀번호를 바꾸면 같이 바꿀 곳: kafka1 `/opt/game-nuri/repo/.env`(`ES_PASSWORD`) → `apply.sh es-sink-clickstream`, elk `/etc/monstache/monstache.env` → `restart monstache`, elk `/etc/es-users-sync/env`, backend `.env`.

## 5. Kibana 설치
```
[adminb@elk ~]$ sudo dnf install -y --enablerepo=elasticsearch kibana-8.19.25

# kibana_system 비밀번호는 kibana.yml이 아니라 키스토어에 (입력 프롬프트)
[adminb@elk ~]$ sudo /usr/share/kibana/bin/kibana-keystore add elasticsearch.password
[adminb@elk ~]$ sudo chown root:kibana /etc/kibana/kibana.keystore && sudo chmod 660 /etc/kibana/kibana.keystore

# 설정: 원본 남기고 끝에 추가
[adminb@elk ~]$ K=/etc/kibana/kibana.yml; sudo cp -a $K $K.orig
[adminb@elk ~]$ sudo tee -a $K >/dev/null <<'EOF'
> # --- gamenuri ---
> server.host: "elk"
> elasticsearch.hosts: ["http://elk:9200"]
> elasticsearch.username: "kibana_system"
> EOF
[adminb@elk ~]$ echo '--max-old-space-size=1024' | sudo tee -a /etc/kibana/node.options >/dev/null
[adminb@elk ~]$ sudo systemctl enable --now kibana
[adminb@elk ~]$ curl -s -o /dev/null -w '%{http_code}\n' http://elk:5601/api/status
> 200   (켜지는 데 1~2분)
```
> <- `kibana_system`은 Kibana 프로그램이 ES에 붙을 때만 쓰는 내장 계정입니다. 사람은 Kibana 화면에 `elastic`으로 로그인합니다(Password 칸에 "elastic"을 넣어 로그인이 안 된 적이 있음: 4절에서 정한 비밀번호를 넣습니다).
> <- `server.host: "elk"`라 elk 사설 주소에서만 열립니다. PC에서 보는 방법은 6절.

## 6. Kibana 접속
**관리용: SSH 터널** (PC → monitoring 게이트웨이 → elk)
```
# MobaXterm Tunneling → New SSH tunnel → Local port forwarding
> Forwarded port 5601 / SSH server 192.168.0.223, 자기 계정, 22 / Remote server elk, 5601
# 또는 PC 터미널
> ssh -N -L 5601:elk:5601 <계정>@192.168.0.223
# 브라우저 http://localhost:5601 → elastic 로그인
```
> <- elk는 PC-2 내부망(10.0.2.x)이라 강의실 PC에서 바로 닿지 않습니다. monitoring(192.168.0.223)이 PC-2의 게이트웨이입니다.

**발표용: 강의실 LAN에서 바로 (11/26, 팀장 확인)** — proxy의 HAProxy가 5601을 elk:5601로 넘깁니다.
```
# proxy에서 elk까지 닿는지 먼저 확인
[adminb@proxy ~]$ curl -s -o /dev/null -w 'kibana %{http_code}\n' --max-time 5 http://elk:5601/api/status
> kibana 200

# 백업 후 kibana 블록 추가, 검사
[adminb@proxy ~]$ sudo cp -a /etc/haproxy/haproxy.cfg /etc/haproxy/haproxy.cfg.bak-20261126
[adminb@proxy ~]$ sudo tee -a /etc/haproxy/haproxy.cfg >/dev/null <<'EOF'
> frontend kibana
>     bind *:5601
>     mode http
>     default_backend kibana
> backend kibana
>     mode http
>     server elk elk:5601 check
> EOF
[adminb@proxy ~]$ sudo haproxy -c -V -f /etc/haproxy/haproxy.cfg; echo $?
> Configuration file is valid
> 0

# SELinux Enforcing: HAProxy가 5601을 쓰려면 웹 포트로 등록
[adminb@proxy ~]$ sudo semanage port -a -t http_port_t -p tcp 5601
[adminb@proxy ~]$ sudo systemctl reload haproxy
[adminb@proxy ~]$ sudo ss -ltnp | grep -E ':(80|5601)\b'
> LISTEN ... 0.0.0.0:80 ...   LISTEN ... 0.0.0.0:5601 ...
```
> <- 0.223(monitoring iptables DNAT)이 아니라 0.222(proxy HAProxy)로 연 이유: monitoring은 PC-2 전체의 게이트웨이라 규칙을 잘못 넣으면 DB·ES 통신이 다 영향을 받습니다. HAProxy는 `haproxy -c`로 검사한 뒤 적용할 수 있고, "외부 입구는 proxy"라는 원래 구조와 맞습니다.
> <- HAProxy 3.0은 검사를 통과해도 아무것도 출력하지 않을 수 있습니다. `-V`와 `echo $?`(0이면 통과)로 확인합니다.
> <- proxy의 `iptables -P INPUT ACCEPT`라 방화벽은 고치지 않았습니다.
> <- 11/29 김준영이 5601을 HTTPS로 바꿨습니다(`bind *:5601 ssl crt /etc/haproxy/certs/gamenuri.store.pem`, PR #194). 지금 주소는 `https://gamenuri.store:5601`입니다(IP로 들어가면 인증서 경고). 그 전 http에서는 `elastic` 비밀번호가 LAN에 암호화 없이 지나갔습니다.
> <- 발표 뒤 닫을 때: kibana 두 블록을 지우고 `sudo haproxy -c -f /etc/haproxy/haproxy.cfg && sudo systemctl reload haproxy`.

```
# 로그인하면 바로 대시보드가 열리게 (Kibana → Stack Management → Advanced Settings → defaultRoute)
> /app/dashboards#/view/f8a35db7-9dae-4ce9-b98c-24495bcf6ead?_g=(filters:!(),refreshInterval:(pause:!f,value:10000),time:(from:now-7d,to:now))
```
> <- `/app/`부터 넣습니다. 앞에 `http://localhost:5601`을 붙이면 저장해도 `/app/home`으로 되돌아갑니다(두 번 겪음).
> <- 대시보드를 편집한 뒤 **Save**를 눌러야 다른 브라우저에도 보입니다. 저장 전 편집은 그 브라우저(그 주소)에만 남아서, 다른 PC에서 빈 대시보드가 보인 적이 있습니다.

## 7. 인덱스 만들기 (Monstache보다 먼저)
```
# 레포가 있는 kafka1에서 (elk에는 레포가 없다). -u elastic은 비밀번호를 묻는다
[adminb@kafka1 ~]$ cd /opt/game-nuri/repo/infra/monstache
[adminb@kafka1 monstache]$ curl -s -u elastic -X PUT http://elk:9200/games        -H 'Content-Type: application/json' --data-binary @games-index.json
[adminb@kafka1 monstache]$ curl -s -u elastic -X PUT http://elk:9200/reviews      -H 'Content-Type: application/json' --data-binary @reviews-index.json
[adminb@kafka1 monstache]$ curl -s -u elastic -X PUT http://elk:9200/game_aliases -H 'Content-Type: application/json' --data-binary @game-aliases-index.json
> {"acknowledged":true,"shards_acknowledged":true,"index":"..."}   (3번)

# clickstream 템플릿 (날짜별 인덱스는 Connect가 첫 기록 때 만든다)
[adminb@kafka1 monstache]$ curl -s -u elastic -X PUT http://elk:9200/_index_template/clickstream -H 'Content-Type: application/json' --data-binary @../elk/clickstream-template.json
```
| 인덱스 | 핵심 필드 | 분석기 |
|---|---|---|
| `games` | `game_id`(long), `name`(+`name.raw`), `name_ko` | `korean` = nori + 소문자 |
| `game_aliases` (11/27) | `game_id`, `alias`(+`alias.raw`), `source`, `reviewed` | `korean` |
| `reviews` | `steam_appid`, `recommendationid`, `review`, `review.nouns`, `voted_up`, `created_at`(epoch_second) | `review` = nori, `review.nouns` = 명사만·2글자 이상·불용어 제외, `fielddata`는 이 필드에만 |
| `clickstream-*` | `session_id`, `user_id`, `event`, `game_id`, `game_name`, `user_name`, `query`, `occurred_at` | `query.text` = nori |

> <- ⚠ 순서가 중요합니다. 인덱스가 없을 때 Monstache가 문서를 넣으면 ES가 **nori 없이** 인덱스를 자동으로 만듭니다. 그때는 인덱스를 지우고 다시 만든 뒤 Monstache를 재시작합니다(ES 인덱스 삭제는 남현식이 직접 해도 됨, 11/23 확인).
> <- `review.nouns`를 따로 둔 이유: 기본 nori로 키워드를 세면 `하`, `것` 같은 동사·의존 명사가 상위를 차지합니다. `fielddata`(집계용 메모리)를 이 필드에만 둬서 힙 사용이 12MB입니다.
> <- `reviews`의 게임 키는 IGDB `game_id`가 아니라 **`steam_appid`**입니다. 원본(Steam 리뷰)에 IGDB 번호가 없어서입니다.

## 8. Monstache 설치
```
# 받기와 검사 (elk, 폴더는 명령 안에서 만든다)
[adminb@elk ~]$ V=v6.8.0; mkdir -p ~/monstache-dl && cd ~/monstache-dl
[adminb@elk monstache-dl]$ curl -sSLO https://github.com/rwynn/monstache/releases/download/$V/monstache_${V}_linux_x86_64.tar.gz
[adminb@elk monstache-dl]$ curl -sSLO https://github.com/rwynn/monstache/releases/download/$V/checksums.txt
[adminb@elk monstache-dl]$ sha256sum -c checksums.txt --ignore-missing
> monstache_v6.8.0_linux_x86_64.tar.gz: OK
[adminb@elk monstache-dl]$ tar -xzf monstache_${V}_linux_x86_64.tar.gz
[adminb@elk monstache-dl]$ sudo install -o root -g root -m 755 monstache /usr/local/bin/monstache
[adminb@elk monstache-dl]$ ls -lZ /usr/local/bin/monstache
> -rwxr-xr-x. root root ... bin_t ...
```
> <- `mv` 대신 `install`을 씁니다. SELinux Enforcing에서 `mv`는 홈 폴더 레이블을 그대로 가져가 systemd 실행이 막힐 수 있습니다.

```
# 설정·비밀 값·서비스 (<레포> = kafka1 레포의 infra/monstache 사본)
[adminb@elk ~]$ sudo install -d -m 755 /etc/monstache
[adminb@elk ~]$ sudo install -m 644 <레포>/infra/monstache/monstache.toml /etc/monstache/
[adminb@elk ~]$ sudo install -m 600 <레포>/infra/monstache/monstache.env.example /etc/monstache/monstache.env
[adminb@elk ~]$ sudo vi /etc/monstache/monstache.env
> MONSTACHE_MONGO_URL=mongodb://monstache:<비밀번호>@mongodb-pr:27017,mongo-se1:27017,mongo-se2:27017/?replicaSet=rs0&authSource=admin
> MONSTACHE_ES_USER=elastic
> MONSTACHE_ES_PASS=<비밀번호>
[adminb@elk ~]$ sudo install -m 644 <레포>/infra/monstache/monstache.service /etc/systemd/system/
[adminb@elk ~]$ sudo systemctl daemon-reload && sudo systemctl enable --now monstache
```
설정 내용(핵심):
```
> elasticsearch-urls = ["http://elk:9200"]
> direct-read-namespaces   = ["gamenuri_raw.games", "gamenuri_raw.reviews", "gamenuri_raw.game_aliases"]
> change-stream-namespaces = ["gamenuri_raw.games", "gamenuri_raw.reviews", "gamenuri_raw.game_aliases"]
> resume = false
> [[mapping]] namespace = "gamenuri_raw.games"        index = "games"
> [[mapping]] namespace = "gamenuri_raw.reviews"      index = "reviews"
> [[mapping]] namespace = "gamenuri_raw.game_aliases" index = "game_aliases"
> [[script]]  namespace = "gamenuri_raw.reviews"   (payload 안의 리뷰 필드를 최상위로 펼친다)
> [Service] DynamicUser=yes, EnvironmentFile=/etc/monstache/monstache.env, Restart=on-failure, RestartSec=10
```
> <- 접속 주소에 **복제 셋 3대를 다** 적습니다. Primary가 바뀌어도 새 Primary를 찾아가고, change stream은 복제 셋에서만 됩니다. Monstache는 elk 한 곳에만 둡니다(MongoDB 서버에는 아무것도 설치하지 않음).
> <- `direct-read`: 시작할 때 컬렉션 전체를 한 번 복사. `change-stream`: 그 뒤 바뀐 것만 실시간. 같은 `_id`로 덮어쓰므로 다시 복사해도 중복이 없습니다.
> <- `resume = false`는 11/27에 바꿨습니다(10절). 처음 설치할 때부터 `false`로 둡니다.
> <- elk에는 레포가 없습니다. 레포 파일을 kafka1에서 `scp`로 가져오거나 내용을 붙여 넣습니다. ⚠ 미확인: 11/23에 어느 방법으로 옮겼는지 기록 없음.
> <- MongoDB 비밀번호에 `@ : / ? # %`가 있으면 URL 인코딩합니다(`@` → `%40`).
> <- MongoDB 쪽(11/23): `monstache` 계정(`gamenuri_raw` read, `clusterMonitor`)에 `monstache` DB readWrite를 추가하고, `reviews`에 고유 인덱스 `uq_payload_recommendationid`를 만들었습니다. ⚠ 미확인: 실행한 명령 원문은 기록이 없고 결과만 확인했습니다. `resume = false` 뒤로 `monstache` DB 쓰기는 쓰지 않습니다.

```
# 확인
[adminb@elk ~]$ systemctl is-active monstache
> active
[adminb@elk ~]$ sudo journalctl -u monstache -n 12 --no-pager
> Successfully connected to Elasticsearch version 8.19.25
> Successfully connected to MongoDB version 8.0.38
> Watching changes on collection gamenuri_raw.games
> Watching changes on collection gamenuri_raw.reviews
> Watching changes on collection gamenuri_raw.game_aliases
```
> <- 호환 시험(11/23): 시험 문서 3건으로 추가·수정·삭제가 ES에 반영되는 것을 확인한 뒤 실제 데이터를 붙였습니다. `games` 1,000 = 1,000, `reviews` 451,368건.

## 9. node_exporter (elk)
```
# 1.13.1, 포트 9100. 설치 방식은 16장과 같고 elk는 감시할 서비스만 바꾼다
> --collector.systemd.unit-include=(elasticsearch|kibana|monstache)\.service
[adminb@elk ~]$ curl -s localhost:9100/metrics | grep '^node_systemd_unit_state{.*state="active"'
> ...elasticsearch.service... 1 / ...kibana.service... 1 / ...monstache.service... 1
```
> <- monitoring의 Prometheus가 `elk:9100`을 수집합니다(11/24 확인). 경보와 대시보드는 16장.

## 10. 별칭 검색 인덱스 `game_aliases` (11/27, PR #183)
Backend 게임 검색(PR #182)이 `games`와 함께 `game_aliases`를 읽습니다. ES 색인은 Monstache만 한다는 구조를 지키려고 MariaDB에서 직접 복사하지 않고 **Kafka → MongoDB → Monstache** 길로 넣습니다.
```
# 1) 인덱스 먼저 (7절 game-aliases-index.json)

# 2) 토픽에 별칭이 남아 있는지: 오래된 위치가 0이면 지워진 것 없음
[adminb@kafka1 ~]$ kafka-get-offsets.sh --bootstrap-server kafka1:9092 --topic refined.game_aliases --time -2
> refined.game_aliases:0:0   (1·2도 0)
[adminb@kafka1 ~]$ kafka-get-offsets.sh --bootstrap-server kafka1:9092 --topic refined.game_aliases --time -1
> refined.game_aliases:0:6314  1:6356  2:6460   (합 19,130)

# 3) Mongo Sink 등록 (설정은 14장, 키 game_id + alias) → 다 읽었는지
[adminb@kafka1 repo]$ ./pipeline/connect/apply.sh mongo-sink-game-aliases
> ✓ mongo-sink-game-aliases 등록
[adminb@kafka1 ~]$ kafka-consumer-groups.sh --bootstrap-server kafka1:9092 --describe --group connect-mongo-sink-game-aliases
> LAG 0 (3줄)

# 4) Monstache 설정에 추가 (8절 설정 내용) → 재시작
[adminb@elk ~]$ sudo cp -a /etc/monstache/monstache.toml /etc/monstache/monstache.toml.bak-20261127
[adminb@elk ~]$ sudo systemctl restart monstache
```
건수 비교:
| 위치 | 건수 | 비고 |
|---|---|---|
| Kafka `refined.game_aliases` | 19,130 메시지 | 다시 수집할 때마다 같은 별칭이 또 옴 |
| MariaDB `game_aliases` | 3,712 | 모두 `source=igdb`, `llm` 0 |
| MongoDB `game_aliases` | 3,827 | `game_id + alias` 완전 중복 0 |
| ES `game_aliases` | 3,827 | MongoDB와 같음 |

> <- MariaDB보다 115건 많은 이유: `Reanimal`/`REANIMAL`처럼 **대소문자·공백만 다른 별칭 108건 + 악센트 등 비교 규칙 차이 7건**. MariaDB PK는 대소문자를 구분하지 않아 한 줄로 합치고, MongoDB는 따로 저장합니다. 검색 결과는 같습니다(ES 분석기가 소문자로 바꿈).
> <- MongoDB 확인은 `admin` 계정으로 `{game_id, alias}` 묶음 중 2개 이상인 수(0이어야 함)와 `{game_id, toLower(trim(alias))}` 묶음의 여분 수를 셌습니다.

**재시작 때 실시간 반영이 멈춘 문제 → `resume = false`**
```
[adminb@elk ~]$ sudo journalctl -u monstache -n 15 --no-pager
> Resuming from timestamp {T:1795723695 I:3}
> ERROR Error resuming change stream: (ChangeStreamHistoryLost) ... the resume point may no longer be in the oplog.

# 해결: 이어 읽지 않고, 시작 때 전체를 다시 맞춘 뒤 그 시점부터 읽는다
[adminb@elk ~]$ sudo sed -i 's/^resume = true$/resume = false/' /etc/monstache/monstache.toml
[adminb@elk ~]$ sudo grep -n '^resume' /etc/monstache/monstache.toml
> 6:resume = false
[adminb@elk ~]$ sudo systemctl restart monstache
[adminb@elk ~]$ sudo journalctl -u monstache -n 10 --no-pager
> Watching changes on collection ... (3줄, "Resuming from timestamp" 없음)
```
> <- 원인: `resume = true`는 마지막으로 처리한 변경 시각(위 값은 11/27 새벽 5시)부터 이어 읽습니다. 이 시각은 **감시하는 컬렉션에 변경이 있을 때만** 갱신되는데, 그사이 다른 컬렉션(raw 수집, TTL 삭제)의 쓰기로 MongoDB 변경 기록(oplog)이 밀려 그 시각이 지워졌습니다. 프로세스는 `active`인데 실시간 반영만 멈춥니다.
> <- 대가: 재시작할 때마다 reviews 45만 건을 다시 복사합니다(수 분). 저장 위치 문서를 지우는 방법은 같은 문제가 다시 나서 쓰지 않았습니다.
> <- 서버 파일에는 `resume = true` 뒤에 주석이 없어서, 주석이 붙은 레포 모양으로 찾은 첫 `sed`가 아무것도 바꾸지 못했습니다. 서버 파일을 `grep`으로 먼저 보고 고칩니다.

## 11. clickstream에 게임 이름·사용자 이름 붙이기 (11/26, PR #184)
Kibana에서 `game_id`, `user_id` 숫자 대신 이름으로 보려고 ES **enrich**(다른 인덱스에서 값을 찾아 붙이기)를 씁니다. 기록이 들어올 때 붙으므로 지난 기록은 한 번 다시 처리합니다.

```
# 1) MariaDB 읽기 전용 계정 (mariadb-pr에서 만들면 Replica에도 복제된다)
[adminb@mariadb-pr ~]$ sudo mariadb
> CREATE USER 'es_reader'@'10.0.2.103' IDENTIFIED BY '<비밀번호>' WITH MAX_USER_CONNECTIONS 2;
> GRANT SELECT (user_id, nickname, email) ON gamenuri.users TO 'es_reader'@'10.0.2.103';
> SHOW GRANTS FOR 'es_reader'@'10.0.2.103';

# 2) elk에 MariaDB 클라이언트, 세 칸만 읽히는지
[adminb@elk ~]$ sudo dnf install -y mariadb
[adminb@elk ~]$ mariadb -h mariadb-re -u es_reader -p -e 'SELECT user_id, nickname FROM gamenuri.users LIMIT 3'
> 1 테스트 / 2 한예찬 / 3 김준영
[adminb@elk ~]$ mariadb -h mariadb-re -u es_reader -p -e 'SELECT password_hash FROM gamenuri.users LIMIT 1'
> ERROR 1143 ... SELECT command denied ... column 'password_hash'
```
> <- 실제로는 비밀번호를 `read -s`로 받아 `sudo mariadb`에 넘겼습니다. 비밀번호가 명령 기록에 남지 않게 하려는 것입니다.
> <- `skip_name_resolve`가 ON이라 계정 호스트는 이름이 아니라 IP(`10.0.2.103`)로 만듭니다.
> <- 칸 단위 권한: 비밀번호 해시 같은 칸은 읽을 수 없습니다. 표시 이름에 이메일 앞부분이 쓰일 수 있어 Kibana는 **팀 내부용**입니다.

```
# 3) ES users 인덱스 (Dev Tools)
> PUT users  ← infra/elk/users-index.json (user_id long, display_name keyword, synced_at date, 복사본 0)

# 4) 복사 스크립트·비밀 값·타이머 (elk)
[adminb@elk ~]$ sudo install -m 755 <레포>/infra/elk/es-users-sync /usr/local/bin/
[adminb@elk ~]$ sudo install -d -m 700 /etc/es-users-sync
[adminb@elk ~]$ sudo install -m 600 <레포>/infra/elk/es-users-sync.env.example /etc/es-users-sync/env
[adminb@elk ~]$ sudo vi /etc/es-users-sync/env     # 비밀번호 두 곳 (vi에서 cw로 바꾸기)
[adminb@elk ~]$ sudo grep -c '<' /etc/es-users-sync/env
> 0   (예시의 <비밀번호> 자리를 모두 바꿈)
[adminb@elk ~]$ sudo bash -c 'set -a; . /etc/es-users-sync/env; set +a; /usr/local/bin/es-users-sync --no-enrich'
> 2026-11-26T09:41:12Z users 5건 동기화
```
> <- 11/26에는 스크립트와 env를 elk에서 `tee`·`printf`로 직접 만들었고, 같은 내용을 PR #184로 레포에 올렸습니다.
> <- 표시 이름 = 닉네임 → 없으면 이메일 `@` 앞 → 없으면 `user-<번호>`. 이메일 전체는 ES에 넣지 않습니다.
> <- 첫 실행은 `--no-enrich`: 아직 enrich 정책이 없어서 정책 재실행 단계가 실패하기 때문입니다.

```
# 5) enrich 정책 2개 만들고 실행 (Dev Tools)
> PUT _enrich/policy/games-name { "match": { "indices": "games", "match_field": "game_id", "enrich_fields": ["name", "name_ko"] } }
> POST _enrich/policy/games-name/_execute?wait_for_completion=true
> PUT _enrich/policy/users-name { "match": { "indices": "users", "match_field": "user_id", "enrich_fields": ["display_name"] } }
> POST _enrich/policy/users-name/_execute?wait_for_completion=true
> "phase": "COMPLETE"

# 6) 1분마다 동기화 + users-name 재실행 (정책을 만든 뒤에 켠다)
[adminb@elk ~]$ sudo install -m 644 <레포>/infra/elk/es-users-sync.service <레포>/infra/elk/es-users-sync.timer /etc/systemd/system/
[adminb@elk ~]$ sudo systemctl daemon-reload && sudo systemctl enable --now es-users-sync.timer
[adminb@elk ~]$ sudo journalctl -u es-users-sync.service -n 6 --no-pager
> es-users-sync[...]: ... users 5건 동기화   (1분 간격)
```
> <- enrich는 정책을 **실행한 시점의 복사본**을 씁니다. 새 가입자는 타이머가 정책을 다시 실행한 뒤(최대 1분)부터 이름이 붙습니다. `games`가 바뀌면 `games-name`은 손으로 다시 실행합니다.

```
# 7) 순서대로: 템플릿 → 기존 인덱스 매핑 → 파이프라인 → 지난 기록 다시 처리 (Dev Tools)
> PUT _index_template/clickstream               ← clickstream-template.json (index.default_pipeline, game_name·user_name keyword)
> PUT clickstream-*/_mapping {"properties":{"game_name":{"type":"keyword"},"user_name":{"type":"keyword"}}}
> PUT _ingest/pipeline/clickstream-game-name    ← clickstream-pipeline.json
> POST _ingest/pipeline/clickstream-game-name/_simulate   (user_id 4 → user_name 붙음, 999·없음 → 그대로)
> POST clickstream-*/_update_by_query?pipeline=clickstream-game-name&conflicts=proceed&wait_for_completion=true
> "updated": 1372, "failures": []
> POST clickstream-*/_refresh
```
> <- 결과(11/26): 1,372건 중 이름이 붙은 기록 638건(로그인 사용자), 게임 이름 1,079건.
> <- ⚠ 실제로는 파이프라인을 템플릿보다 **먼저** 바꿔서 문제가 났습니다(16절). 위 순서를 지킵니다.
> <- `_update_by_query` 직후 검색 결과가 0이면 `_refresh` 전이라 그렇습니다.

## 12. Kibana 대시보드 "겜누리 사용자 행동 (clickstream)" (11/26)
```
# Data View (Stack Management → Data Views)
> clickstream : clickstream-*, 시간 필드 occurred_at
> reviews     : reviews, 시간 필드 없음

# 사람별 실시간 활동 표 (Add panel → ES|QL → Table) ← infra/elk/kibana-user-activity.esql
> 칸: 이름, 접속 시간, 종료 시간, 머문 시간(분), 총 행동, 검색, 상세 조회, 스토어 클릭, 알림 설정
> 발표: 시간 Last 15 minutes~1 hour, 자동 새로고침 10초, Save 때 Store time with dashboard 켬
```
> <- `event` 값은 `search`, `view_game`, `click_store`, `set_alert` 네 가지입니다(실제 데이터에서 확인).
> <- 한 줄 = **사람 + 날짜(한국 시간)**. `session_id`는 브라우저에 저장돼 며칠 이어지므로 기간으로 나눕니다. 접속·종료 시간은 그날 첫 행동·마지막 행동이고, 창을 닫은 시각은 기록되지 않습니다(추정치).
> <- "고유 방문" 지표는 `session_id`의 Unique Count라서 **서로 다른 브라우저 수**입니다. 같은 계정도 PC·휴대폰·시크릿 창이면 따로 셉니다.
> <- ES|QL 표는 처음 만든 칸만 기억합니다. 쿼리의 칸 이름을 바꾸면 패널 편집의 Rows/Metrics에서 칸을 다시 추가합니다.
> <- 다른 PC로 로그인해서 행동하면 10~20초 안에 표에 이름이 생기고 순위가 바뀌는 것을 확인했습니다.

## 13. 게임 검색 벤치마크: MariaDB vs ES (11/29)
PR #182로 검색을 MariaDB `LIKE`에서 ES로 바꾼 근거를 측정했습니다. 두 방식 모두 실제 서비스 코드와 같은 검색을 씁니다.
```
# kafka1(PC-1)에서 두 DB(PC-2)로: 같은 네트워크 조건. 읽기만 한다
[adminb@kafka1 ~]$ cd /tmp && python3 -m venv venv && ./venv/bin/pip install -q pymysql matplotlib
[adminb@kafka1 tmp]$ ./venv/bin/python bench_search_full.py
> 데이터: MariaDB games 1000·별칭 3712 / ES games 1000·별칭 3827
> 검색어: exact_en 400, exact_ko 400, ko_nospace 400, ko_particle 400, en_typo 400, en_prefix 400, ko_word 299, alias 400
> ... 소요 2.7분, 결과 폴더 /tmp/bench-full-20261129-1423
```
| | MariaDB | Elasticsearch |
|---|---|---|
| 정확도 Recall@5 (검색어 3,099개, 95% 신뢰구간) | 61.2% (59.5~62.9%) | 99.3% (99.0~99.6%) |
| 띄어쓰기 없음 / 조사 / 영문 오타 | 0.2% / 0% / 0.2% | 98.5% / 99.8% / 100% |
| 평균 / p95 응답 (ms) | 2.88 / 3.26 | 5.50 / 13.43 |
| 동시 8개 p95 (ms) | 24.0 | 39.9 |

> <- 검색어는 게임 1,000개·별칭에서 규칙으로 자동 생성(시드 20261129). 처음 손으로 고른 30개는 표본이 적어서 다시 했습니다.
> <- 정확도 차이: ES만 맞힘 1,194개, MariaDB만 13개 (McNemar p < 0.001). 속도는 MariaDB가 빠르지만 둘 다 p95 50ms 이하라 체감 차이가 없습니다. → 검색은 ES, 호출이 잦은 자동완성은 MariaDB(PR #182 설계와 같음).
> <- ES가 진 곳: 한글 이름 중 한 단어(96.3% vs 100%), 사전에 없는 합성어 띄어쓰기(`게리모드`, `킬링플로어`). 사용자 사전·n-gram으로 개선할 수 있습니다.
> <- MongoDB(`$regex`)와도 같은 방식으로 재 봤습니다(검색어 30개): 정확도 17/30 vs ES 30/30, 평균 4.4ms vs 5.3ms.
> <- 발표용 정리는 Claude Docs "게임 검색 벤치마크: MariaDB vs Elasticsearch". ⚠ 미확인: 스크립트와 결과는 kafka1 `/tmp`에 있어 재부팅하면 지워질 수 있습니다(17장 남은 일).

## 14. 확인 (모아서)
```
[adminb@elk ~]$ systemctl is-active elasticsearch kibana monstache es-users-sync.timer
> active (4줄)
[adminb@elk ~]$ curl -s -u elastic 'http://elk:9200/_cluster/health?pretty' | grep status
> "status" : "green"
[adminb@elk ~]$ curl -s -u elastic 'http://elk:9200/_cat/indices/games,reviews,game_aliases,users,clickstream-*?v&h=index,docs.count,store.size'
> games 1000 / reviews 455159 / game_aliases 3827 / users 5 / clickstream-2026.11.xx ...
[adminb@elk ~]$ sudo journalctl -u monstache -n 5 --no-pager | grep -c ERROR
> 0

# nori 동작
> POST games/_analyze {"analyzer":"korean","text":"엘든링을 샀다"}   → 엘든, 링, ...
# 검색이 오타·띄어쓰기를 찾는지
> GET games/_search { "query": { "multi_match": { "query": "엘든링", "fields": ["name^2","name_ko^2"], "fuzziness": "AUTO" } } }   → Elden Ring (game_id 119133)
> GET game_aliases/_search { "query": { "match": { "alias": "레인월드" } } }   → 레인 월드 (14761)
```

## 15. 지킬 것
- 인덱스는 **매핑 파일로 먼저 만들고** Monstache를 켭니다. 새 칸은 **템플릿 → 매핑 → 파이프라인** 순서로 넣습니다.
- ES 인덱스 삭제·재생성은 남현식이 직접 해도 됩니다(11/23 확인). MongoDB·MariaDB·Kafka 쪽 삭제·계정 정리는 팀장 확인 후.
- 비밀번호는 `-i`·`-p` 프롬프트와 600 권한 파일(`monstache.env`, `es-users-sync/env`, Kibana 키스토어)에만. 명령 인자·문서·채팅에 쓰지 않습니다.
- `/etc/elasticsearch`·`/etc/kibana`는 `cd`하지 말고 전체 경로로. 레포 파일은 kafka1에 있고 elk에는 레포가 없습니다.
- Kibana 대시보드는 편집 후 **Save**. 발표 뒤 proxy 5601은 닫습니다.
- `elastic` 비밀번호를 바꾸면 kafka1 `.env`, `monstache.env`, `es-users-sync/env`, backend `.env`를 같이 바꿉니다.

## 16. 겪은 문제
| 문제 | 원인 | 해결 |
|---|---|---|
| `cd /etc/elasticsearch` Permission denied, 홈에 엉뚱한 `elasticsearch.yml` 생김 | adminb는 그 폴더에 들어갈 수 없음 | 전체 경로로 다시 실행, 잘못 생긴 파일 지움 |
| Kibana 로그인 실패 | Password 칸에 "elastic"을 넣음 | 4절에서 정한 비밀번호 |
| Monstache 받는 폴더가 없다고 나옴 | 없는 폴더로 `cd`하는 안내 | 명령 안에 `mkdir -p` 포함 |
| clickstream 게임 이름이 0건으로 보임 | `_update_by_query` 직후 `_refresh` 전 | `POST clickstream-*/_refresh` 뒤 922건 확인 (11/26 오전) |
| `user_name`이 text로 생겨 `_mapping` 거부 (`cannot be changed from type [text] to [keyword]`) | 파이프라인을 템플릿보다 먼저 바꿔, 그사이 들어온 기록으로 ES가 자동 생성 | 그날 인덱스를 `clickstream-2026.11.26-r`로 `_reindex`(223건 그대로) 후 원래 인덱스 삭제, 이후 순서 지킴 |
| 다른 PC에서 대시보드가 비어 있음 | 편집만 하고 Save 안 함 (편집 내용은 그 브라우저에만) | 원래 브라우저에서 Save |
| `defaultRoute` 저장해도 `/app/home`으로 돌아감 | 앞에 `http://…:5601`을 붙임 | `/app/`부터 |
| HAProxy 검사 출력이 없음 | 3.0은 통과해도 조용함 | `-V`, `echo $?` |
| Monstache 재시작 뒤 실시간 반영이 멈춤 (`ChangeStreamHistoryLost`) | 저장된 재개 위치가 oplog 밖 | `resume = false` (10절) |
| `resume` 줄 `sed`가 안 바뀜 | 서버 파일과 레포 파일 모양이 다름 | 서버 파일을 `grep`으로 보고 고침 |
| MongoDB 확인 `Authentication failed` | 안내 문구의 자리 표시(`몽고관리자계정`)를 그대로 실행 | 실제 계정 `admin` |
| MongoDB 별칭이 MariaDB보다 115건 많음 | 대소문자·악센트 비교 규칙 차이 | 완전 중복 0 확인, 그대로 둠 (10절) |
| kafka1 `git pull` 중 `unable to unlink ... Permission denied` | root로 작업해 생긴 root 소유 파일 | 변경 내용이 새 버전과 같은지 확인 후 `chown -R adminb:gamenuri` → `git reset --hard origin/main` (11/27) |

## 17. 남은 일
- 발표 뒤 proxy의 Kibana 5601 닫기(6절).
- elk 스냅샷 — 가능할 때.
- 벤치마크 스크립트(`bench_search_full.py`)와 결과를 레포 `analysis/benchmark/`로 옮기기 — 지금은 kafka1 `/tmp`.
- 검색 개선(선택): nori 사용자 사전 또는 n-gram으로 `게리모드` 같은 합성어 띄어쓰기 처리.
- `games`의 `genres`·`platforms`는 실제 데이터에 없음 — 필터가 필요하면 정제에서 넣거나 매핑에서 뺄지 팀 결정.
- 리뷰 키워드 불용어(`review_stop`)·품사 조정 — 결과를 보며. 바꾸면 인덱스 재생성 + Monstache 재시작(수 분).
- 백업 파일 정리(발표 뒤): proxy `haproxy.cfg.bak-20261126`, elk `monstache.toml.bak-20261127`, elk `~/monstache-dl`.
- ⚠ 미확인: Kibana를 강의실 PC 여러 대에서 동시에 열었을 때의 elk 메모리 여유는 재지 않았습니다.
