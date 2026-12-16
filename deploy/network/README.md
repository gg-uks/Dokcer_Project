# 네트워크 설계 (Swarm)

기존 구조(PC마다 내부망 1개 + 게이트웨이 VM, PC 사이 정적 경로 — `docs/network.md`)를 그대로 두고, 그 위에 Swarm을 올린다.
바뀌는 것은 세 가지다: **게이트웨이 전용화**, **기본 차단 방화벽**, **overlay 주소 분리**.

## 1. 구간 (zone)

```
                      공유기 192.168.0.0/24  (팀원 PC · 강의실)
                 ┌───────────────┴────────────────┐
     gw1 192.168.0.222 (HAProxy · bastion)   gw2 192.168.0.223 (bastion · devops 웹 DNAT)
     10.0.1.1                                10.0.2.1
 ─── PC1 zone a 10.0.1.0/24 ───            ─── PC2 zone b 10.0.2.0/24 ─────────────────
   app1 .11  MANAGER                         data1 .11  worker   (쓰기 원본 DB)
   app2 .12  worker                          data2 .12  MANAGER
   backup .20 (swarm 밖 · NFS)               ops   .13  MANAGER
                                             devops .20 (swarm 밖 · Gitea · Harbor · runner)
            └──────── overlay (VXLAN UDP 4789 · 10.20.0.0/16) ── 두 PC 를 하나의 망처럼 ────────┘
```

| 구간 | 무엇 | 밖에서 들어오는 길 |
|---|---|---|
| 경계(edge) | gw1 · gw2 | 공유기 → gw1 80·443·3000·5601 (HAProxy), gw1·gw2 22 (bastion) |
| 클러스터 | app1 · app2 · data1 · data2 · ops | gw1 HAProxy → app1·app2 의 ingress 만. 그 밖에는 없음 |
| 운영(mgmt) | devops · backup | 팀원 → gw2 443(Harbor) · 3000(Gitea) / 백업은 클러스터 → NFS 만 |
| 서비스 망(overlay) | front · back · kafka · db · mon | swarm 안에서만. db-net 은 **internal**(인터넷 출구 없음) + **암호화** |

게이트웨이에는 서비스를 올리지 않는다 (예전 proxy·monitoring VM 은 게이트웨이 + 서비스였음). 게이트웨이가 바빠서 죽으면 그 PC 전체가 끊기기 때문이다.

## 2. 주소 계획 (IPAM) — 서로 겹치지 않게

| 대역 | 용도 | 정하는 곳 |
|---|---|---|
| 192.168.0.0/24 | 공유기 (gw1 .222 · gw2 .223) | 공유기 |
| 10.0.1.0/24 · 10.0.2.0/24 | VM (underlay) | `hosts`, `node.sh` |
| **10.20.0.0/16** | swarm overlay 주소 풀 | `swarm-bootstrap.sh --default-addr-pool` |
| 10.20.0.0/24 | ingress (routing mesh) | `swarm-bootstrap.sh` 에서 다시 만듦 |
| 10.20.10 · 20 · 30 · 40 · 50 .0/24 | front · back · kafka · db · mon | `docker-stack.yml` networks.ipam |
| 172.29.0.0/16 | docker_gwbridge (컨테이너 → 인터넷 NAT) | `node.sh` (join 전에 만듦) |
| 172.30.0.0/24 · 172.31.0.0/16 | docker0 · 로컬 브리지 | `/etc/docker/daemon.json` |

Docker 기본값은 overlay 를 **10.0.0.0/8** 에서 잘라 쓴다. 그대로 두면 VM 대역 10.0.1.0/24·10.0.2.0/24 와 겹쳐 라우팅이 깨진다 — 반드시 `--default-addr-pool` 로 옮긴다.

## 3. 포트 허용 목록 (게이트웨이 FORWARD · 노드 firewalld 공통 기준)

기본은 **차단**. 아래만 연다.

| 출발 → 도착 | 포트 | 이유 |
|---|---|---|
| swarm 노드 ↔ swarm 노드 | 7946 tcp/udp | gossip (노드 목록 · 서비스 위치) |
| swarm 노드 ↔ swarm 노드 | 4789 udp | VXLAN (overlay 데이터) |
| swarm 노드 ↔ swarm 노드 | ESP (IP 50) | 암호화 overlay (back-net · db-net) |
| swarm 노드 → **manager 3대** | 2377 tcp | 클러스터 관리 · Raft |
| gw1 → app1 · app2 | 80 · 3000 · 5601 | HAProxy → ingress |
| ops (Prometheus) → 전 VM | 9100 | node_exporter |
| swarm 노드 → backup | 2049 | 백업 NFS |
| 내부 전체 → devops | 443 · 3000 · 22 | Harbor pull · Gitea |
| devops (runner) → manager | 22 | 배포 (`deploy.sh`) |
| 팀원 PC → gw1·gw2 → 내부 | 22 | bastion 경유 SSH (`infra/ssh/config.example`) |
| 내부 → 인터넷 | 모두 | 외부 API · Gemini · Slack · SMTP (NAT) |

PC 사이(gw1 ↔ gw2)는 **NAT 하지 않는다**. swarm 은 노드의 실제 IP 로 서로를 찾기 때문이다 (`--advertise-addr`).

## 4. MTU

| 망 | MTU | 계산 |
|---|---|---|
| VM · docker_gwbridge | 1500 | – |
| overlay (front · kafka · mon · ingress) | 1450 | VXLAN 헤더 50바이트 |
| 암호화 overlay (back · db) | 1400 | VXLAN 50 + IPsec ESP 여유 |

MTU 가 안 맞으면 "작은 요청은 되는데 큰 응답만 멈추는" 증상이 난다 (예: 게임 목록 API 만 timeout).

## 5. 구축 순서

| # | 어디서 | 명령 |
|---|---|---|
| 1 | gw1 · gw2 | `sudo ./gateway.sh pc1` · `sudo ./gateway.sh pc2` |
| 2 | 내부 VM 7대 | `sudo ./node.sh <이름>` (app1 app2 data1 data2 ops backup devops) |
| 3 | gw1 | `haproxy.cfg` → `/etc/haproxy/haproxy.cfg`, `systemctl reload haproxy` |
| 4 | backup | `/BACKUP` 디스크 마운트 · `/etc/exports`: `/BACKUP 10.0.1.0/24(rw,no_root_squash) 10.0.2.0/24(rw,no_root_squash)` · `touch /BACKUP/.backup-store` |
| 5 | app1 | `./swarm-bootstrap.sh` (manager 3 · worker 2 · ingress 재생성) |
| 6 | devops | `devops/README.md` (Gitea · Harbor) |
| 7 | app1 | `deploy/setup-swarm.sh` → `deploy/deploy.sh <sha>` → `deploy/post-deploy.sh` |

확인 명령:
```bash
docker node ls                                   # 5대 Ready · manager 3대 (Leader 1 + Reachable 2)
docker network inspect gamenuri_db-net --format '{{.IPAM.Config}} {{.Options}}'
ssh data1 'ip -d link show | grep vxlan'          # 노드마다 쓰는 overlay 만 vxlan 장치가 생김
sudo tcpdump -ni enp0s3 udp port 4789            # gw 에서: PC 사이로 VXLAN 이 지나가는지
sudo tcpdump -ni enp0s3 esp                      # db-net · back-net 은 ESP 로 보여야 함 (평문 X)
```
