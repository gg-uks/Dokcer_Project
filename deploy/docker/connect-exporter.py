#!/usr/bin/env python3
"""Kafka Connect 작업 상태를 Prometheus 지표로 내보낸다 (:9400/metrics).

infra/kafka/connect-status-exporter.sh(node_exporter textfile)를 컨테이너용으로 옮긴 것.
지표 이름이 같아서 infra/monitoring/rules/kafka.rules.yml 경보를 그대로 쓴다.
"""

import json
import os
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

URL = os.environ.get("KAFKA_CONNECT_URL", "http://kafka-connect:8083").rstrip("/")
_last_ok = 0.0


def collect() -> str:
    global _last_ok
    out: list[str] = []
    try:
        with urllib.request.urlopen(f"{URL}/connectors?expand=status", timeout=10) as r:
            data = json.load(r)
        _last_ok = time.time()
    except Exception:  # noqa: BLE001 — Connect 가 죽어도 exporter 는 살아 있어야 경보가 뜬다
        data = {}
    out.append("# TYPE kafka_connect_task_failed gauge")
    out.append("# TYPE kafka_connect_tasks gauge")
    out.append("# TYPE kafka_connect_connector_running gauge")
    for name, v in sorted(data.items()):
        tasks = v["status"]["tasks"]
        failed = sum(1 for t in tasks if t["state"] == "FAILED")
        out.append(f'kafka_connect_task_failed{{connector="{name}"}} {failed}')
        states: dict[str, int] = {}
        for t in tasks:
            states[t["state"]] = states.get(t["state"], 0) + 1
        for st, n in sorted(states.items()):
            out.append(f'kafka_connect_tasks{{connector="{name}",state="{st}"}} {n}')
        running = 1 if v["status"]["connector"]["state"] == "RUNNING" else 0
        out.append(f'kafka_connect_connector_running{{connector="{name}"}} {running}')
    out.append("# TYPE kafka_connect_status_last_success_timestamp_seconds gauge")
    out.append(f"kafka_connect_status_last_success_timestamp_seconds {int(_last_ok)}")
    return "\n".join(out) + "\n"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        body = collect().encode() if self.path == "/metrics" else b"ok\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        pass


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 9400), Handler).serve_forever()
