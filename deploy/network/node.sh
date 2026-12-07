#!/usr/bin/env bash
# =====================================================================
#  모든 내부 VM 기준 설정 (swarm 노드 5대 + backup + devops)  — Rocky Linux 10
#  주소 · 호스트 · 시간 · 커널 · 방화벽 · Docker Engine 을 같은 모양으로 맞춘다 (노드 표준화)
#  사용: sudo ./node.sh <호스트이름>        예) sudo ./node.sh app1
# =====================================================================
set -euo pipefail
NAME="${1:?사용법: $0 <호스트이름>}"
DIR="$(cd "$(dirname "$0")" && pwd)"
IP=$(awk -v n="$NAME" '$2==n {print $1}' "$DIR/hosts")
[[ -n "$IP" ]] || { echo "$NAME 이 hosts 에 없음" >&2; exit 1; }
GW="${IP%.*}.1"; IF=enp0s3; DNS="${DNS:-8.8.8.8 1.1.1.1}"

# 1) 주소 · 이름 (infra/network/internal-vm.sh 와 같은 방식)
hostnamectl set-hostname "$NAME"
nmcli con mod "$IF" ipv4.method manual ipv4.addresses "$IP/24" ipv4.gateway "$GW" ipv4.dns "$DNS" ipv6.method disabled
nmcli con up "$IF"
cp /etc/hosts "/etc/hosts.bak.$(date +%Y%m%d-%H%M)"
{ grep -E '^(127\.|::1)' /etc/hosts; grep -vE '^\s*(#|$)' "$DIR/hosts" | sed 's/\s*#.*//'; } > /etc/hosts.new
mv /etc/hosts.new /etc/hosts

# 2) 시간 동기화 — 게이트웨이를 NTP 서버로 (Raft · TLS 는 시계가 틀어지면 노드가 떨어져 나간다)
dnf install -y chrony
sed -i 's/^pool .*/# &/' /etc/chrony.conf
grep -q "^server $GW" /etc/chrony.conf || echo "server $GW iburst" >> /etc/chrony.conf
systemctl enable --now chronyd; systemctl restart chronyd

# 3) 커널
cat > /etc/sysctl.d/90-swarm.conf <<SYS
net.ipv4.ip_forward = 1
net.bridge.bridge-nf-call-iptables = 1
vm.max_map_count = 262144
vm.swappiness = 1
fs.file-max = 1048576
SYS
modprobe br_netfilter; echo br_netfilter > /etc/modules-load.d/br_netfilter.conf
sysctl --system >/dev/null

[[ $NAME == backup || $NAME == devops ]] && SWARM=no || SWARM=yes

# 4) Docker Engine (공식 저장소)
dnf -y install dnf-plugins-core
dnf config-manager --add-repo https://download.docker.com/linux/rhel/docker-ce.repo
dnf -y install docker-ce docker-ce-cli containerd.io docker-compose-plugin
mkdir -p /etc/docker
cat > /etc/docker/daemon.json <<JSON
{
  "bip": "172.30.0.1/24",
  "default-address-pools": [{ "base": "172.31.0.0/16", "size": 24 }],
  "log-driver": "json-file",
  "log-opts": { "max-size": "20m", "max-file": "5" },
  "live-restore": false,
  "metrics-addr": "0.0.0.0:9323",
  "userland-proxy": false
}
JSON
# live-restore 는 swarm 모드와 함께 쓸 수 없다 · docker0/로컬 브리지는 172.30~31 로 옮겨 192.168.0.0/24 · 10.0.x 와 충돌 방지
systemctl enable --now docker

# 5) docker_gwbridge 를 미리 만든다 (swarm join 전에!) — 기본값 172.18.x 대신 정해진 대역
if [[ $SWARM == yes ]] && ! docker network inspect docker_gwbridge >/dev/null 2>&1; then
  docker network create --subnet 172.29.0.0/16 --gateway 172.29.0.1 \
    --opt com.docker.network.bridge.name=docker_gwbridge \
    --opt com.docker.network.bridge.enable_icc=false \
    --opt com.docker.network.bridge.enable_ip_masquerade=true \
    --opt com.docker.network.driver.mtu=1500 docker_gwbridge
fi

# 6) 호스트 방화벽 — firewalld 켬 (내부망이라도 노드끼리 필요한 포트만)
dnf install -y firewalld; systemctl enable --now firewalld
firewall-cmd --permanent --new-zone=cluster 2>/dev/null || true
for src in 10.0.1.0/24 10.0.2.0/24; do firewall-cmd --permanent --zone=cluster --add-source=$src; done
firewall-cmd --permanent --zone=cluster --add-service=ssh
firewall-cmd --permanent --zone=cluster --add-port=9100/tcp          # node_exporter
if [[ $SWARM == yes ]]; then
  firewall-cmd --permanent --zone=cluster --add-port=2377/tcp        # (manager 만 쓰지만 승격 대비 전 노드 열어 둠)
  firewall-cmd --permanent --zone=cluster --add-port=7946/tcp --add-port=7946/udp --add-port=4789/udp
  firewall-cmd --permanent --zone=cluster --add-protocol=esp
  firewall-cmd --permanent --zone=cluster --add-port=80/tcp --add-port=3000/tcp --add-port=5601/tcp   # ingress ← gw1 HAProxy
fi
case $NAME in
  backup) dnf install -y nfs-utils; firewall-cmd --permanent --zone=cluster --add-service=nfs ;;
  devops) firewall-cmd --permanent --zone=cluster --add-port=443/tcp --add-port=3000/tcp --add-port=2222/tcp ;;
esac
firewall-cmd --reload

# 7) node_exporter 는 infra/monitoring/node-exporter.service 그대로 (호스트 설치) · Fluent Bit 도 호스트 설치
echo "✔ $NAME ($IP) 준비 완료 — swarm 노드면 swarm-bootstrap.sh 로 가입"
docker info --format 'Docker {{.ServerVersion}} · cgroup {{.CgroupVersion}}'
chronyc tracking | head -3
