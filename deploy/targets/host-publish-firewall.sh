#!/usr/bin/env bash
# IPv4 iptables backend only. Run AFTER Docker starts. Inspect before applying.
# Scope: forwarded NEW connections to published ports on the selected LAN NIC.
# INPUT rules for SSH, Swarm, metrics and host processes are separate.
set -euo pipefail
mode="${1:?compose|swarm-app|swarm-mon}"
iface="${LAN_IF:-enp0s3}"
edge="${EDGE_IP:?set actual HAProxy source IP}"
admin="${ADMIN_CIDR:-}"
case "$mode" in
  compose) ports=(8081 8082);;
  swarm-app) ports=(8080);;
  # mon1 운영 화면: Grafana 3000 · Kibana 5601 · Portainer 9443 · 관제상황판(ai-monitor) 8001 — 관리자 대역만
  swarm-mon) ports=(3000 5601 9443 8001); [[ -n "$admin" ]] || { echo "ADMIN_CIDR required"; exit 2; };;
  *) exit 2;;
esac
iptables -S DOCKER-USER >/dev/null
chain=GAMENURI_PUBLISH
if [[ "${APPLY:-0}" != 1 ]]; then
  echo "DRY RUN: $iface $mode ports=${ports[*]} edge=$edge admin=$admin"
  echo "Apply with APPLY=1 after saving iptables-save and arranging console access."
  exit 0
fi
iptables -N "$chain" 2>/dev/null || true
iptables -F "$chain"
iptables -A "$chain" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
for port in "${ports[@]}"; do
  src="$edge"; [[ "$mode" == swarm-mon ]] && src="$admin"
  iptables -A "$chain" -i "$iface" -p tcp -s "$src" -m conntrack --ctstate NEW --ctorigdstport "$port" -j RETURN
  iptables -A "$chain" -i "$iface" -p tcp -m conntrack --ctstate NEW --ctorigdstport "$port" -j DROP
done
iptables -A "$chain" -j RETURN
iptables -C DOCKER-USER -j "$chain" 2>/dev/null || iptables -I DOCKER-USER 1 -j "$chain"
iptables -S "$chain"
