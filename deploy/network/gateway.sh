#!/usr/bin/env bash
# =====================================================================
#  게이트웨이 VM (gw1 · gw2) — 라우팅 · NAT · 방화벽(기본 차단 + 허용 목록) · bastion
#  infra/network/gateway.sh 를 Swarm 구성에 맞게 고친 것. 실행 전 스냅샷.
#  사용: sudo ./gateway.sh pc1   (gw1)   /   sudo ./gateway.sh pc2   (gw2)
#  어댑터: enp0s3 = 브리지(공유기 192.168.0.0/24) · enp0s8 = 내부 네트워크(pc1-net / pc2-net)
# =====================================================================
set -euo pipefail
case "${1:-}" in
  pc1) NAME=gw1; WAN_IP=192.168.0.222; LAN_IP=10.0.1.1; MY=10.0.1.0/24; OTHER=10.0.2.0/24; OTHER_GW=192.168.0.223 ;;
  pc2) NAME=gw2; WAN_IP=192.168.0.223; LAN_IP=10.0.2.1; MY=10.0.2.0/24; OTHER=10.0.1.0/24; OTHER_GW=192.168.0.222 ;;
  *) echo "사용법: $0 pc1|pc2" >&2; exit 1 ;;
esac
WAN=enp0s3; LAN=enp0s8; ROUTER=192.168.0.1; DNS="${DNS:-8.8.8.8 1.1.1.1}"
SWARM_NODES_A="10.0.1.11,10.0.1.12"; SWARM_NODES_B="10.0.2.11,10.0.2.12,10.0.2.13"
MANAGERS="10.0.1.11,10.0.2.12,10.0.2.13"
TEAM_LAN="${TEAM_LAN:-192.168.0.0/24}"   # 팀원 PC 가 있는 공유기 대역 (SSH · 웹 접속 허용 범위)

hostnamectl set-hostname "$NAME"
DIR="$(cd "$(dirname "$0")" && pwd)"
cp /etc/hosts "/etc/hosts.bak.$(date +%Y%m%d-%H%M)"     # HAProxy 가 app1 · app2 이름을 쓴다
{ grep -E '^(127\.|::1)' /etc/hosts; grep -vE '^\s*(#|$)' "$DIR/hosts" | sed 's/\s*#.*//'; } > /etc/hosts.new
mv /etc/hosts.new /etc/hosts
nmcli con mod "$WAN" ipv4.method manual ipv4.addresses "$WAN_IP/24" ipv4.gateway "$ROUTER" \
  ipv4.dns "$DNS" ipv4.routes "$OTHER $OTHER_GW" ipv6.method disabled
nmcli con mod "$LAN" ipv4.method manual ipv4.addresses "$LAN_IP/24" ipv4.gateway "" ipv4.dns "" ipv6.method disabled
nmcli con up "$WAN"; nmcli con up "$LAN"

cat > /etc/sysctl.d/90-gateway.conf <<SYS
net.ipv4.ip_forward = 1
net.ipv4.conf.all.rp_filter = 2
net.ipv4.conf.all.accept_redirects = 0
net.ipv4.conf.all.send_redirects = 0
SYS
sysctl --system >/dev/null

systemctl disable --now firewalld 2>/dev/null || true; systemctl mask firewalld
dnf install -y iptables-nft-services chrony
systemctl enable --now chronyd     # Raft · TLS 인증서 검증은 시간이 맞아야 한다 (노드들은 게이트웨이를 NTP 로 씀)
grep -q "^allow 10.0.0.0/16" /etc/chrony.conf || echo "allow 10.0.0.0/16" >> /etc/chrony.conf
systemctl restart chronyd

# ---------------------------------------------------------------- 방화벽 (처음부터 다시 씀)
iptables -F; iptables -t nat -F; iptables -X
iptables -P INPUT DROP; iptables -P FORWARD DROP; iptables -P OUTPUT ACCEPT

# INPUT: 게이트웨이 자신
iptables -A INPUT -i lo -j ACCEPT
iptables -A INPUT -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
iptables -A INPUT -p icmp -j ACCEPT
iptables -A INPUT -p tcp --dport 22 -s "$TEAM_LAN" -j ACCEPT          # bastion (팀원 PC → 게이트웨이)
iptables -A INPUT -p tcp --dport 22 -s 10.0.0.0/16 -j ACCEPT
iptables -A INPUT -p udp --dport 123 -s "$MY" -j ACCEPT               # NTP
iptables -A INPUT -p tcp --dport 9100 -s 10.0.2.13 -j ACCEPT          # node_exporter ← Prometheus(ops)
if [[ $NAME == gw1 ]]; then                                            # HAProxy 공개 포트 (gw1 만)
  iptables -A INPUT -p tcp -m multiport --dports 80,443,3000,5601 -j ACCEPT
  iptables -A INPUT -p tcp --dport 8404 -s "$TEAM_LAN" -j ACCEPT       # HAProxy stats
fi

# FORWARD: 내부망 ↔ 밖, 내부망 ↔ 상대 PC
iptables -A FORWARD -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
iptables -A FORWARD -i "$LAN" -o "$WAN" -s "$MY" ! -d "$OTHER" -j ACCEPT    # 인터넷 (외부 API · Gemini · Slack · 패키지)
# --- swarm 노드 간 (양쪽 PC) : 필요한 것만 ---
for SRC in "$SWARM_NODES_A" "$SWARM_NODES_B"; do
  iptables -A FORWARD -s "$SRC" -d "$SWARM_NODES_A,$SWARM_NODES_B" -p tcp --dport 7946 -j ACCEPT   # gossip
  iptables -A FORWARD -s "$SRC" -d "$SWARM_NODES_A,$SWARM_NODES_B" -p udp --dport 7946 -j ACCEPT
  iptables -A FORWARD -s "$SRC" -d "$SWARM_NODES_A,$SWARM_NODES_B" -p udp --dport 4789 -j ACCEPT   # VXLAN
  iptables -A FORWARD -s "$SRC" -d "$SWARM_NODES_A,$SWARM_NODES_B" -p esp -j ACCEPT                # 암호화 overlay
  iptables -A FORWARD -s "$SRC" -d "$MANAGERS" -p tcp --dport 2377 -j ACCEPT                        # 관리(Raft)
done
# --- 운영 트래픽 ---
iptables -A FORWARD -s 10.0.0.0/16 -d 10.0.2.20 -p tcp -m multiport --dports 443,3000,22 -j ACCEPT  # Harbor · Gitea
iptables -A FORWARD -s 10.0.2.20 -d "$MANAGERS" -p tcp --dport 22 -j ACCEPT                         # CI → manager (deploy)
iptables -A FORWARD -s 10.0.2.13 -d 10.0.0.0/16 -p tcp --dport 9100 -j ACCEPT                       # Prometheus → node_exporter
iptables -A FORWARD -s "$SWARM_NODES_A,$SWARM_NODES_B" -d 10.0.1.20 -p tcp --dport 2049 -j ACCEPT   # NFS 백업
iptables -A FORWARD -s "$SWARM_NODES_A,$SWARM_NODES_B" -d 10.0.0.0/16 -p icmp -j ACCEPT
iptables -A FORWARD -s "$TEAM_LAN" -d 10.0.0.0/16 -p tcp --dport 22 -j ACCEPT                       # bastion 경유 SSH
iptables -A FORWARD -s "$TEAM_LAN" -d 10.0.2.20 -p tcp -m multiport --dports 443,3000 -j ACCEPT     # 팀원 → Gitea · Harbor 웹
iptables -A FORWARD -j LOG --log-prefix "GW-DROP " --log-level 4 -m limit --limit 5/min

# NAT: 밖으로 나갈 때만 (상대 PC 내부망은 출발지 IP 유지 → swarm 이 노드 IP 를 그대로 봄)
iptables -t nat -A POSTROUTING -s "$MY" ! -d "$OTHER" -o "$WAN" -j MASQUERADE
if [[ $NAME == gw2 ]]; then   # 팀원 PC → devops 웹 (https://192.168.0.223 → Harbor, :3000 → Gitea)
  iptables -t nat -A PREROUTING -i "$WAN" -p tcp -m multiport --dports 443,3000 -j DNAT --to-destination 10.0.2.20
fi

iptables-save > /etc/sysconfig/iptables
systemctl enable --now iptables
iptables -S | head -50
