# 겜누리 Network & DevSecOps 명세 (v2 후보)

## 결정 및 제약
- 기존 Python/React 기능과 DB/파이프라인 보존, 같은 이미지로 Compose 및 Swarm을 비교한다.
- 신규 설계도 기준 Ubuntu 24.04, PC-A/B, 192.168.56.x underlay, 6개 서비스망. app2는 물리 장애 분산을 위해 PC-A로 이동 (팀 승인 및 자원 확인 필요).
- Manager 3개는 2:1 배치. 물리 PC 2대만으로 양쪽 PC 장애에 모두 견디는 Raft quorum은 불가능. PC-B 장애 시 quorum 상실. HAProxy, MariaDB primary, Valkey 및 ES 단일 인스턴스도 SPOF.
- CIDR은 제안값; 실제 LAN/VPN 경로 및 VirtualBox NIC 충돌 여부 확인 후 확정. 성능 수치는 아직 미측정.

## IPAM
| Zone | Compose bridge | Swarm overlay | Internal | MTU Swarm |
|---|---|---|---|---|
| front | 172.20.0.0/24 | 10.11.0.0/24 | no | 1450 |
| back | 172.20.1.0/24 | 10.11.1.0/24 | yes | 1400 encrypted |
| kafka | 172.20.2.0/24 | 10.11.2.0/24 | yes | 1400 encrypted |
| db | 172.20.3.0/24 | 10.11.3.0/24 | yes | 1400 encrypted |
| mon | 172.20.4.0/24 | 10.11.4.0/24 | yes | 1400 encrypted |
| egress | 172.20.5.0/24 | 10.11.5.0/24 | no | 1450 |
각 서비스망 gateway .1, MTU는 실측 후 확정. ingress는 10.11.254.0/24 예약, host publish 사용. docker0 172.17.0.0/16 및 docker_gwbridge 172.18.0.0/16 후보 (실제 inspect 확인), 자동 로컬 bridge pool은 별도 충돌 없는 대역으로 지정.
VM 망은 VirtualBox host-only 192.168.56.0/24를 PC별 /25로 나눈다: PC-A 192.168.56.0/25 (gw-a .126, Windows 어댑터 .1), PC-B 192.168.56.128/25 (gw-b .254, Windows 어댑터 .129). 마스크 255.255.255.128, host-only DHCP 끔. PC 간 정적 라우팅(gw-a: 192.168.56.128/25 via 192.168.0.243 · gw-b: 192.168.56.0/25 via 192.168.0.242), 상호 NAT 금지.
강의실 LAN (4팀 192.168.0.240~249): PC-A Windows .240 · PC-B Windows .241 · gw-a .242 · gw-b .243(Swarm 입구) · .244(Single 입구, gw-b 보조 주소) · .245~.249 예비. 공유기 주소 미확정.
Single(node0)과 Swarm은 동시에 운영한다: 입구 IP 분리, node0은 Swarm에 join하지 않음.
| Host | IP | PC | Role |
|---|---|---|---|
| node0 | 192.168.56.138 | B | Compose only (Swarm과 동시 운영 · 입구 192.168.0.244) |
| mgr1 | 192.168.56.139 | B | manager drain |
| mgr2 | 192.168.56.140 | B | manager drain |
| mgr3 | 192.168.56.11 | A | manager drain |
| app1 | 192.168.56.149 | B | app worker |
| app2 | 192.168.56.22 | A | app worker |
| data1 | 192.168.56.159 | B | data worker |
| data2 | 192.168.56.160 | B | data worker |
| data3 | 192.168.56.31 | A | data worker |
| mon1 | 192.168.56.41 | A | monitoring worker |
| devops | 192.168.56.10 | A | Harbor/Gitea/CI |
| backup | 192.168.56.20 | A | SSH backup |

## Firewall allowlist (new connection, established/related return permitted)
| Source | Destination | Protocol/port | Purpose |
|---|---|---|---|
| user | edge HAProxy 192.168.0.243 (Swarm) · 192.168.0.244 (Single) | TCP 443; optional 80 redirect | public web |
| HAProxy 192.168.56.254 | node0 192.168.56.138 | TCP 8081,8082 | Compose |
| HAProxy 192.168.56.254 | app1 192.168.56.149 · app2 192.168.56.22 | TCP 8080 | Swarm host publish |
| admin CIDR | bastion | TCP 22 | management |
| bastion | selected VM | TCP 22 | SSH |
| CI runner | manager | TCP 22 | deploy |
| nodes / CI | Harbor | TCP 8443 proposed | image pull/push |
| authorized team | Gitea | TCP 3000 or TLS proxy 443 | source control |
| Swarm node IPs | managers | TCP 2377 | control plane |
| Swarm node IPs | Swarm node IPs | TCP/UDP 7946 | gossip |
| Swarm node IPs | Swarm node IPs | UDP 4789; IP proto 50 ESP | VXLAN/encryption |
| mon1 or node0 | node exporters | TCP 9100 | host metrics |
| administrator via bastion | mon1 | TCP 3000,5601 | operator UI only |
| data3 or node0 | backup VM | TCP 22 | rsync SSH |
| hosts | designated DNS/NTP | TCP/UDP 53, UDP 123 | infra |
| authorized egress | approved API/registry endpoints | TCP 443 | external APIs |
| alerts scheduler | approved SMTP | TCP 587 | mail (verify provider) |

Gateway FORWARD default deny; node INPUT role-specific default deny. Same-PC traffic does not traverse gateway: apply node firewall too. Docker forwarded publish traffic may bypass UFW; use DOCKER-USER with conntrack original destination and validate both IPv4/IPv6. Candidate script limits specific IPv4 forwarded publish ports only, not a complete firewall. Disable IPv6 or implement equivalent IPv6 policy deliberately. No direct public DB/Kafka/exporter access. UDP 4789 and ESP must never be open to untrusted LAN. Egress network alone does not enforce destination allowlist; use a controlled proxy/firewall and account for DNS changes.

## Internal service flow (no host publish)
| Source | Destination | TCP |
|---|---|---|
| Frontend | five domain APIs | 8000 |
| API / scheduler | MariaDB | 3306 |
| API | Valkey / ES | 6379 / 9200 |
| Event / collector / refiner / Connect | Kafka | 9092 |
| Kafka | controllers | 9093 |
| connect-apply | Connect | 8083 |
| Connect | MariaDB / Mongo / ES | 3306 / 27017 / 9200 |
| Replica / members | MariaDB primary / Mongo members | 3306 / 27017 |
| Monstache | Mongo / ES | 27017 / 9200 |
| Prometheus | API / cAdvisor / AI monitor | 8000 / 8080 / 8000 |
| Prometheus | Kafka / Connect / DB exporters | 9308 / 9400 / 9104 / 9216 |
| Grafana / API metrics | Prometheus | 9090 |
| Prometheus | Alertmanager | 9093 |
| Alertmanager | AI monitor | 8000 |
| Kibana | ES | 9200 |

Shared back/db/mon networks are coarse-grained, not per-port ACL. A multi-homed service may reach every peer on those networks. Reduce per-domain networks and DB grants after dependency audit. Kafka currently PLAINTEXT (encrypted overlay does not authenticate Kafka clients); SASL_SSL/ACL and ES TLS are follow-up migration items.

## Security controls and test evidence
| Control | Status / acceptance |
|---|---|
| Network segmentation | rendered candidate; positive/negative curl/nc tests pending |
| Host firewall | candidate published-port script; full node/gateway rules pending WAN/NIC approval |
| Secrets | Swarm secrets existing; Compose file generation added; test file permissions and secret rotation |
| Image security | existing CI Trivy; add unfixed findings and approval policy, SBOM, Cosign digest verification before production |
| Registry | verify TLS CA, private project, split push/pull robot, retention and immutable tags |
| Runtime | Python cap_drop; Compose no-new-privileges; test per-service filesystem and AppArmor |
| Scheduler | host cron single controller; no general scheduler container socket; cAdvisor remains privileged-observability risk |
| Backup | data3 local bind + host rsync; test actual remote copy, checksums, restore and RPO/RTO |
| HA | task/manager/physical PC failover individually; record quorum, downtime, unavailable functions |
| Performance | iperf3 underlay/bridge/overlay/ESP; k6 RPS/p95/errors at same load; Kafka lag and DB replica lag |

Baseline evidence: capture docker compose config --quiet, docker stack config, docker network inspect, ip route, iptables-save, ss -lntup, k6 and iperf3 outputs without secrets. Do not claim tests passed before actual VM execution. Docker Compose and Swarm have distinct secret, restart, scheduler and update semantics. Existing main code remains usable; this branch is a candidate.

CI runner에는 배포 대상 manager의 검증된 SSH host key를 known_hosts에 미리 등록한다. 기존 CI는 기존 토폴로지 배포 경로를 유지하며 v2 자동 배포는 검증 및 팀 승인 후 전환한다. Docker build context에서 .secrets 및 .secrets-compose를 제외한다.
