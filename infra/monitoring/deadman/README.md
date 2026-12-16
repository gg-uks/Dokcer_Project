# 바깥 감시 (dead man's switch)

Prometheus · Alertmanager · ai-monitor 는 모두 **mon1** 한 대에 있다. mon1 이 통째로 꺼지면 경보를 보낼 주체도
같이 죽어서 아무 알림이 오지 않는다 (Watchdog 도 mon1 안에서 돈다). 그래서 **Swarm 밖 VM(devops)** 에서
1분마다 mon1 을 바깥에서 확인하고, 3분 연속 실패하면 Slack 에 직접 알린다.

확인하는 것 (기본값): mon1 의 node-exporter `:9100/metrics` · 관제상황판(ai-monitor) `:8001/health`
(둘 다 호스트에 열려 있는 포트. Prometheus · ai-monitor 는 overlay 안이라 바깥에서 못 본다)

## 설치 (devops VM, root)
```bash
install -d -m 700 /etc/gamenuri
cat > /etc/gamenuri/deadman.env <<'ENV'
SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...   # 경보 채널 webhook (레포에 넣지 않음)
MON_HOST=192.168.56.41
ENV
chmod 600 /etc/gamenuri/deadman.env
cp infra/monitoring/deadman/gamenuri-deadman.{service,timer} /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now gamenuri-deadman.timer
```
레포 경로가 `/opt/game-nuri/repo` 가 아니면 `.service` 의 `ExecStart` 를 고친다.

## 시험
```bash
DEADMAN_ENV=/etc/gamenuri/deadman.env MON_HOST=192.0.2.1 FAIL_LIMIT=1 \
  STATE_DIR=/tmp/deadman-test infra/monitoring/deadman/deadman.sh   # 없는 주소 → Slack 에 알림 1건
journalctl -t gamenuri-deadman -n 5
```
방화벽: devops(192.168.0.240) → mon1 의 9100 · 3000 이 열려 있어야 한다 (설계도 3. Swarm 의 허용 목록에 9100 · 3000 있음).
