#!/usr/bin/env bash
# 이 VM 에 node_exporter(호스트 지표, :9100)를 설치하고 systemd 로 띄운다.
# Prometheus 의 job "node" 가 각 VM 의 :9100 을 긁는다 → 없으면 NodeDown("노드 응답 없음") 경보가 뜬다.
#
# 사용법 (VM 에서, sudo 가능한 계정으로):
#   bash install-node-exporter.sh                 # GitHub 에서 받아 설치
#   TARBALL=/tmp/node_exporter-1.13.1.linux-amd64.tar.gz bash install-node-exporter.sh   # 받아 둔 파일로 (인터넷이 막힌 VM)
# 여러 번 실행해도 안전하다(이미 있으면 덮어쓰고 재시작).
set -euo pipefail

VERSION="${VERSION:-1.13.1}"
ARCH="${ARCH:-linux-amd64}"
NAME="node_exporter-${VERSION}.${ARCH}"
TARBALL="${TARBALL:-}"
LISTEN="${LISTEN:-:9100}"   # 게이트웨이 VM 은 내부 주소만: LISTEN=10.0.2.1:9100

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

if [ -z "$TARBALL" ]; then
  echo "[1/5] 내려받기 ${NAME}"
  curl -fL -o "$work/${NAME}.tar.gz" \
    "https://github.com/prometheus/node_exporter/releases/download/v${VERSION}/${NAME}.tar.gz"
  TARBALL="$work/${NAME}.tar.gz"
else
  echo "[1/5] 받아 둔 파일 사용: $TARBALL"
fi

echo "[2/5] 바이너리 설치 → /usr/local/bin/node_exporter"
tar xzf "$TARBALL" -C "$work"
sudo install -m 0755 "$work/${NAME}/node_exporter" /usr/local/bin/node_exporter

echo "[3/5] 실행 계정 · textfile 폴더"
id node_exporter >/dev/null 2>&1 || \
  sudo useradd --system --no-create-home --shell /usr/sbin/nologin node_exporter
sudo mkdir -p /var/lib/node_exporter/textfile

echo "[4/5] systemd 서비스 등록"
sudo tee /etc/systemd/system/node-exporter.service >/dev/null <<EOF
[Unit]
Description=Prometheus node exporter
After=network-online.target
Wants=network-online.target

[Service]
User=node_exporter
ExecStart=/usr/local/bin/node_exporter --web.listen-address=${LISTEN} --collector.textfile.directory=/var/lib/node_exporter/textfile
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

echo "[5/5] 시작"
sudo systemctl daemon-reload
sudo systemctl enable node-exporter >/dev/null
sudo systemctl restart node-exporter
ok=0
for _ in 1 2 3 4 5 6 7 8 9 10; do   # 시작이 늦는 VM 이 있어 최대 10초 기다린다
  sleep 1
  # 파이프(head | grep -q)는 pipefail 과 만나면 정상 응답에도 실패로 나올 수 있어 파일로 받아 본다
  if curl -fs -m 3 -o "$work/m.txt" "http://localhost:${LISTEN##*:}/metrics" && grep -q '^# HELP' "$work/m.txt"; then
    ok=1; break
  fi
done
if [ "$ok" = 1 ]; then
  echo "OK — $(hostname) :${LISTEN##*:} 응답 확인"
else
  echo "실패 — sudo journalctl -u node-exporter -n 20 --no-pager 로 확인" >&2
  exit 1
fi
