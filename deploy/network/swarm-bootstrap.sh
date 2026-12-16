#!/usr/bin/env bash
# =====================================================================
#  Swarm 클러스터 만들기 — app1 에서 1번 실행 (다른 노드에는 ssh 로 join 시킴)
#  manager 3 = app1 · data2 · ops   /   worker 2 = app2 · data1   (deploy/README.md 3장)
# =====================================================================
set -euo pipefail
LEADER_IP=10.0.1.11
# overlay 주소 풀: VM 대역(10.0.1/24 · 10.0.2/24) · 공유기(192.168.0/24) · docker 브리지(172.29~31) 와 겹치지 않게
docker swarm init \
  --advertise-addr "$LEADER_IP" --data-path-addr "$LEADER_IP" \
  --listen-addr "$LEADER_IP:2377" \
  --default-addr-pool 10.20.0.0/16 --default-addr-pool-mask-length 24 \
  --data-path-port 4789 \
  --cert-expiry 2160h \
  --task-history-limit 3

MT=$(docker swarm join-token -q manager); WT=$(docker swarm join-token -q worker)
join() { ssh "$1" "sudo docker swarm join --advertise-addr $2 --data-path-addr $2 --token $3 $LEADER_IP:2377"; }
join data2 10.0.2.12 "$MT"
join ops   10.0.2.13 "$MT"
join app2  10.0.1.12 "$WT"
join data1 10.0.2.11 "$WT"

# ingress 를 다시 만든다: 주소 고정 · MTU (VXLAN 50바이트 → 1450)
echo y | docker network rm ingress >/dev/null
sleep 3
docker network create --driver overlay --ingress --subnet 10.20.0.0/24 --gateway 10.20.0.1 \
  --opt com.docker.network.driver.mtu=1450 ingress

# Raft 스냅샷 · 자동 잠금 (manager 디스크의 Raft 키 보호 — 재부팅 시 unlock 필요하므로 키 보관)
docker swarm update --snapshot-interval 5000 --max-snapshots 3
echo "▶ autolock 을 켜려면: docker swarm update --autolock=true  (나온 키는 팀장이 보관)"
docker node ls
