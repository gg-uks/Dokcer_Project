#!/usr/bin/env python3
"""Render candidate Compose or Swarm deployment from the existing service catalog."""

import argparse
import copy
import os
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "targets"
DOMAIN = ("user", "game", "price", "review", "event")
NAMES = ("front", "back", "kafka", "db", "mon", "egress")
# VM 주소: 강의실 LAN 192.168.0.240~249 (12/11 구성, docs/workbook/김준영/WORKBOOK-vm-구축.md)
# node0 = Compose(Single) 전용. app1 과 IP 가 같아 둘 중 하나만 켠다
NODE0 = "192.168.0.244"
# node0 의 node_exporter 는 egress-net 게이트웨이(172.20.<egress 순번>.1)에만 연다 → LAN 에 9100
# 노출 안 됨.
# Prometheus 컨테이너가 egress-net 에 있어 여기로 닿는다. 아래 networks 의 subnet · gateway 규칙과
# 같은 계산.
NODE0_EXPORTER = f"172.20.{NAMES.index('egress')}.1"
# Single 의 Slack 조치(재시작) — ai-monitor 는 Docker 소켓을 직접 갖지 않고 이 프록시를 거친다.
# 지문(digest)으로 고정: 같은 태그로 다른 이미지가 들어오지 못하게. 바꿀 때는 Harbor 취약점 결과
# 확인 후
SOCKET_PROXY_IMAGE = (
    # dockerhub 에서 받아 gamenuri 로 옮김 (자동 검사 · 차단 적용)
    "${REGISTRY}/gamenuri/socket-proxy:1.0.0"
    "@sha256:61e9b90f544813b7f2d5b63ecc927679a4e5da06a2929d092843c6ee5ff3c0c1"
)
# Swarm 의 컨테이너 멈춤 감지용 프록시 망 (render 가 overlay 로 만든다). Single 의 sock-net 은
# 172.20.9.0/24
SWARM_SOCK_SUBNET = "10.11.9.0/24"
# Slack 버튼으로 재시작해도 되는 서비스 (DB · Kafka 브로커 · 모니터링은 뺀다)
ACTION_SERVICES_SINGLE = (
    "user-svc",
    "game-svc",
    "price-svc",
    "review-svc",
    "event-svc",
    "frontend",
    "frontend2",
    "refiner",
    "kafka-connect",
    "es-users-sync",
    "monstache",
)
NODES = {
    "mgr1": "192.168.0.241",
    "mgr2": "192.168.0.242",
    "mgr3": "192.168.0.243",
    "app1": "192.168.0.244",
    "app2": "192.168.0.245",
    "data1": "192.168.0.246",
    "data2": "192.168.0.247",
    "data3": "192.168.0.248",
    "mon1": "192.168.0.249",
    "devops": "192.168.0.240",
    # v2 설계의 게이트웨이(gw-a 192.168.56.126 · gw-b .254) · 백업 VM(backup .56.20)은 12/11 구성에
    # 아직 없다.
    # 목록에 두면 NodeDown 이 영원히 떠서 뺐다 — 실제로 만들 때 여기에 다시 넣는다.
}
# 사용자 입구 VIP (강의실 LAN · keepalived) — 1. 인프라 설계도
# Swarm 입구는 지금 app1 의 HAProxy(PR #181) 이다. .243 은 mgr3 의 주소라 감시하면 항상 refused.
VIPS = {"swarm": "192.168.0.244", "single": "192.168.0.244"}
# devops VM 의 CI/CD — 바깥 확인(blackbox) 주소. 실제 포트 · 경로가 다르면 여기만 고친다
DEVOPS_PROBES = {
    "Gitea": "https://192.168.0.240:3000/api/healthz",
    "Harbor": "https://192.168.0.240:8443/api/v2.0/health",
}
# 다시 만들 수 없는 상태 데이터 → 호스트 폴더 /DATA/<이름> (infra/backup/README.md 3장, G1)
#   폴더는 배포 전에 prepare-data-dirs.sh 가 만든다 (없으면 컨테이너가 뜨지 않는다)
#   Swarm 은 서비스가 PIN 으로 고정된 노드에만 만든다. collector-state 는 수집기가 app1 · app2 중
#   아무 데서나 떠 노드마다 따로 생기므로 Swarm 에서는 named volume 그대로 둔다
SWARM_BIND = (
    "mariadb-pr-data",
    "mariadb-re-data",
    "mongodb-pr-data",
    "mongo-se1-data",
    "mongo-se2-data",
    "refiner-state",
)
COMPOSE_BIND = SWARM_BIND + ("collector-state",)
# 볼륨 → 그 볼륨을 쓰는 (노드 고정) 서비스 — prepare-data-dirs.sh 가 노드별 폴더를 정할 때 쓴다
BIND_SERVICE = {
    "mariadb-pr-data": "mariadb-pr",
    "mariadb-re-data": "mariadb-re",
    "mongodb-pr-data": "mongodb-pr",
    "mongo-se1-data": "mongo-se1",
    "mongo-se2-data": "mongo-se2",
    "refiner-state": "refiner",
    "collector-state": "collector",
}

PIN = {
    "kafka1": "data1",
    "kafka2": "data2",
    "kafka3": "data3",
    "kafka4": "app1",
    "kafka5": "app2",
    "mariadb-pr": "data1",
    "mariadb-re": "data3",
    "mongodb-pr": "data1",
    "mongo-se1": "data2",
    "mongo-se2": "data3",
    "valkey": "data1",
    "elasticsearch": "data2",
    "monstache": "data2",
    "es-users-sync": "data2",
    "backup": "data3",
    "kafka-exporter": "data2",
    "connect-exporter": "data2",
    "mysqld-exporter-pr": "data1",
    "mysqld-exporter-re": "data3",
    "mongodb-exporter": "data2",
    "kibana": "mon1",
    "prometheus": "mon1",
    "alertmanager": "mon1",
    "ai-monitor": "mon1",
    "loki": "mon1",
    "portainer": "mon1",
    "elasticsearch-exporter": "data2",  # ES 옆
    "valkey-exporter": "data1",  # Valkey 옆
    "pushgateway": "mon1",
    "blackbox-exporter": "mon1",
    # 상태 볼륨(refiner-state)이 노드에 묶인다 — 옮겨 가면 지난 가격을 잃는다.
    # backup 과 같은 노드(data3)여야 매일 백업이 상태 파일을 DB 덤프와 같은 폴더에 넣는다 (12/15)
    "refiner": "data3",
}
GLOBAL_ALL = {"alloy", "portainer-agent"}  # 노드마다 1개 (manager 포함 · 로그 · 에이전트)
EGRESS = {
    "user-svc",
    "game-svc",
    "price-svc",
    "review-svc",
    "backend-alerts",
    "ai-monitor",
    "alertmanager",
    "prometheus",
    "blackbox-exporter",  # 게이트웨이(HAProxy) IP 로 HTTPS 확인 — 내부 overlay 밖
}


# 이미지별 태그 변수 ${BACKEND_TAG:?…}
#   → Compose 에서는 비어 있으면 TAG 를 쓰게 ${BACKEND_TAG:-${TAG:?…}}
# docker compose 는 중첩 기본값을 읽지만 docker stack 은 못 읽는다.
# Swarm 은 deploy.sh 가 변수를 채운다.
IMAGE_TAG = re.compile(r"\$\{([A-Z_]+_TAG):\?[^}]*\}")
TAG_REQUIRED = "${TAG:?TAG 를 지정 (예 sha 7자 · 1.0.0). 이미지별로는 BACKEND_TAG=1.0.1 처럼}"


def data_dir(vol):
    return "/DATA/" + vol.removesuffix("-data")


def bind_dirs(mode):
    """(볼륨, 호스트 폴더, 노드) — 노드는 Swarm 의 PIN, Compose 는 node0. prepare-data-dirs.sh 용"""
    if mode == "compose":
        return [(v, data_dir(v), "node0") for v in COMPOSE_BIND]
    return [(v, data_dir(v), PIN[BIND_SERVICE[v]]) for v in SWARM_BIND]


def compose_image(image):
    return IMAGE_TAG.sub(lambda m: "${" + m.group(1) + ":-" + TAG_REQUIRED + "}", image)


def add_net(service, name):
    networks = service.setdefault("networks", [])
    if name not in networks:
        if isinstance(networks, dict):
            networks[name] = {}
        else:
            networks.append(name)


def render(mode):
    raw = yaml.safe_load((ROOT / "docker-stack.yml").read_text())
    # YAML aliases share objects; copy each service independently before mutation.
    services = {name: copy.deepcopy(svc) for name, svc in raw["services"].items()}
    out = {
        key: copy.deepcopy(value)
        for key, value in raw.items()
        if not key.startswith("x-") and key != "services"
    }
    out["services"] = services
    services.pop("swarm-cronjob")
    compose = mode == "compose"
    if compose:
        # 노드 1대: 에이전트 없이 Portainer 가 로컬 Docker 를 직접 본다 · Alloy 는 1개
        services.pop("portainer-agent")
        services["portainer"]["command"] = ["-H", "unix:///var/run/docker.sock"]
        services["portainer"].setdefault("volumes", []).insert(
            0, "/var/run/docker.sock:/var/run/docker.sock"
        )
        services["alloy"].pop("hostname", None)
        services["alloy"]["environment"]["ALLOY_NODE"] = "node0"
    jobs = {}
    for name, svc in services.items():
        dep = svc.setdefault("deploy", {})
        labels = dep.pop("labels", [])
        for label in labels:
            if label.startswith("swarm.cronjob.schedule="):
                jobs[name] = label.split("=", 1)[1]
        if name in EGRESS or name.startswith("collector-"):
            add_net(svc, "egress-net")
        # Keep the current application dependencies until per-domain code audit.
        if name.endswith("-svc"):
            command = svc.get("command", [])
            if "--forwarded-allow-ips" in command:
                command[command.index("--forwarded-allow-ips") + 1] = (
                    "172.20.1.0/24" if compose else "10.11.1.0/24"
                )
        svc.pop("ports", None)
        if (
            name.endswith("-svc")
            or name in {"refiner", "ai-monitor"}
            or name.startswith("collector-")
        ):
            svc["cap_drop"] = ["ALL"]
            if compose:
                svc["security_opt"] = ["no-new-privileges:true"]
        if compose:
            if "image" in svc:
                svc["image"] = compose_image(svc["image"])
            svc.pop("deploy", None)
            limits = dep.get("resources", {}).get("limits", {})
            if "memory" in limits:
                svc["mem_limit"] = limits["memory"]
            if "cpus" in limits:
                svc["cpus"] = limits["cpus"]
            if dep.get("replicas", 1) == 0:
                svc["profiles"] = ["jobs"]
                svc["restart"] = "no"
            else:
                svc["restart"] = "unless-stopped"
            env = svc.get("environment", {})
            if "SERVER_NAME" in env:
                env["SERVER_NAME"] = name
            if "KAFKA_HEAP_OPTS" in env:
                controller = env.get("KAFKA_PROCESS_ROLES") == "controller"
                env["KAFKA_HEAP_OPTS"] = "-Xms128m -Xmx192m" if controller else "-Xms384m -Xmx384m"
                svc["mem_limit"] = "384m" if controller else "1g"
            if name == "elasticsearch":
                env["ES_JAVA_OPTS"] = "-Xms768m -Xmx768m"
                svc["mem_limit"] = "2g"
            if name == "cadvisor":
                svc["volumes"] = [v for v in svc["volumes"] if not v.startswith("/dev/disk")]
            # Compose file-backed secrets ignore uid/gid/mode; use separately
            # provisioned host files with the actual numeric owner/mode.
            for secret in svc.get("secrets", []):
                if isinstance(secret, dict) and "uid" in secret:
                    source = secret["source"]
                    secret.setdefault("target", source)
                    secret["source"] = source + "_restricted"
                    for key in ("uid", "gid", "mode"):
                        secret.pop(key, None)
        else:
            if name in PIN:
                dep["placement"] = {"constraints": ["node.hostname == " + PIN[name]]}
            elif name in GLOBAL_ALL:
                dep.pop("placement", None)
            elif name == "cadvisor":
                dep["placement"] = {"constraints": ["node.role == worker"]}
            else:
                dep["placement"] = {"constraints": ["node.labels.role == app"]}
                if dep.get("replicas", 1) > 1:
                    dep["placement"]["max_replicas_per_node"] = 1
                    dep["placement"]["preferences"] = [{"spread": "node.labels.zone"}]
                    # With two eligible nodes and max one task each, start-first
                    # cannot reliably schedule an extra task.
                    dep.setdefault("update_config", {})["order"] = "stop-first"

    for idx, name in enumerate(NAMES):
        key = name + "-net"
        subnet = f"172.20.{idx}.0/24" if compose else f"10.11.{idx}.0/24"
        ipam = {"subnet": subnet}
        # docker stack(파일 형식 3.x)은 ipam 에 gateway 를 못 받는다. overlay 는 .1 을 알아서 쓴다
        if compose:
            ipam["gateway"] = subnet.replace(".0/24", ".1")
        net = {
            "driver": "bridge" if compose else "overlay",
            "ipam": {"config": [ipam]},
        }
        if name in {"back", "kafka", "db", "mon"}:
            net["internal"] = True
        if not compose:
            encrypted = name in {"back", "kafka", "db", "mon"}
            net["driver_opts"] = {"com.docker.network.driver.mtu": "1400" if encrypted else "1450"}
            if encrypted:
                net["driver_opts"]["encrypted"] = "true"
        out["networks"][key] = net
    # Front is the sole application publish; operator UIs are private.
    if compose:
        services["frontend"]["ports"] = [NODE0 + ":8081:80"]
        services["frontend2"] = copy.deepcopy(services["frontend"])
        services["frontend2"]["ports"] = [NODE0 + ":8082:80"]
        # Slack 조치: ai-monitor ─(sock-net: 둘만, 인터넷 안 됨)─▶ socket-proxy ─▶ docker.sock(읽기
        # 전용)
        # 프록시가 통과시키는 것: 버전 · 컨테이너 목록/상세(읽기) · 컨테이너 재시작. 나머지는 거절.
        # 어떤 서비스를 재시작할지는 ai-monitor 가 ACTION_SERVICES 로 다시 막는다.
        out["networks"]["sock-net"] = {
            "driver": "bridge",
            "internal": True,
            "ipam": {"config": [{"subnet": "172.20.9.0/24", "gateway": "172.20.9.1"}]},
        }
        try:
            docker_gid = os.stat("/var/run/docker.sock").st_gid  # node0 의 docker 그룹 번호
        except OSError:
            docker_gid = 0  # 소켓이 없는 곳에서 render 만 할 때
        # 아래 끝의 $$ 는 $ 하나 — docker stack 은 $ 하나를 변수로 읽다 실패한다
        api = r"^/(v1\.[0-9]+/)?"
        services["socket-proxy"] = {
            "image": SOCKET_PROXY_IMAGE,
            "command": [
                "-listenip=0.0.0.0",
                "-allowfrom=ai-monitor",
                f"-allowGET={api}(_ping|version|events|containers/json|containers/[a-zA-Z0-9_.-]+/json)$$",
                f"-allowHEAD={api}_ping$$",
                f"-allowPOST={api}containers/[a-zA-Z0-9_.-]+/(restart|start)$$",
            ],
            "user": f"65534:{docker_gid}",
            "read_only": True,
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "volumes": ["/var/run/docker.sock:/var/run/docker.sock:ro"],
            "networks": ["sock-net"],
            "mem_limit": "32m",
            "restart": "unless-stopped",
        }
        # 컨테이너 안 PID 1 은 종료 신호(SIGTERM)를 무시한다 → docker stop · 배포마다 10초 기다렸다
        # 강제 종료.
        # 우리 Python 이미지는 작은 init 을 PID 1 로 두어 신호를 넘긴다 (멈추는 데 1초 안팎)
        for svc in services.values():
            if re.search(
                r"/gamenuri/(backend|refiner|ai-monitor|collector|ops-tools):", svc.get("image", "")
            ):
                svc["init"] = True
        add_net(services["ai-monitor"], "sock-net")
        services["ai-monitor"]["environment"].update(
            {
                "ACTION_MODE": "compose",
                "ACTION_COMPOSE_PROJECT": "gamenuri-compose",
                "ACTION_SERVICES": ",".join(ACTION_SERVICES_SINGLE),
                "DOCKER_HOST": "tcp://socket-proxy:2375",
                "AI_ENVIRONMENT": (
                    "Single(node0) Docker Compose 프로젝트 gamenuri-compose "
                    "(컨테이너 이름 = gamenuri-compose-<서비스>-1, 확인 명령 예: "
                    "docker ps -a --filter name=gamenuri-compose-refiner, "
                    "docker logs --tail 50 gamenuri-compose-refiner-1)"
                ),
            }
        )
        # 사용자 입구(HTTPS) — 사용자 → haproxy → frontend · frontend2. 설정은 haproxy.compose.cfg,
        # 인증서는 deploy/.tls/gamenuri.store.pem (git 제외). 같은 80 · 443 을 쓰는 VM 의 haproxy 는
        # 먼저 멈춘다.
        services["haproxy"] = {
            "image": "${HUB}/library/haproxy:3.2.28-alpine",
            "ports": [NODE0 + ":80:80", NODE0 + ":443:443"],
            "networks": ["front-net"],
            "volumes": [
                "./haproxy.compose.cfg:/usr/local/etc/haproxy/haproxy.cfg:ro",
                "../.tls/gamenuri.store.pem:/etc/haproxy/certs/gamenuri.store.pem:ro",
            ],
            "depends_on": ["frontend", "frontend2"],
            "restart": "unless-stopped",
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "mem_limit": "64m",
            "logging": copy.deepcopy(services["frontend"]["logging"]),
        }
        services["ai-monitor"]["ports"] = [
            "127.0.0.1:8001:8000"
        ]  # 관제상황판 (node0 에서 SSH 터널)
        services["kibana"]["ports"] = ["127.0.0.1:5601:5601"]
        services["portainer"]["ports"] = ["127.0.0.1:9443:9443"]
        out.pop("version", None)
        out["secrets"] = {name: {"file": "../.secrets-compose/" + name} for name in out["secrets"]}
        for name in ("mongo_keyfile", "es_elastic_password"):
            out["secrets"][name + "_restricted"] = {
                "file": "../.secrets-compose/" + name + "_restricted"
            }
        for config in out["configs"].values():
            config.pop("name", None)
    else:
        services["frontend"]["ports"] = [
            {"target": 80, "published": 8080, "protocol": "tcp", "mode": "host"}
        ]
        # Only mon1 can publish operator UIs; firewall limits their source.
        for name, port in (("kibana", 5601), ("portainer", 9443)):
            services[name]["ports"] = [
                {"target": port, "published": port, "protocol": "tcp", "mode": "host"}
            ]
        # 관제상황판 http://<mon1>:8001/noc (관리자 대역만 · 쓰기 요청은 ai-monitor 가 내부망만
        # 받음)
        services["ai-monitor"]["ports"] = [
            {"target": 8000, "published": 8001, "protocol": "tcp", "mode": "host"}
        ]
        # 컨테이너(task)가 멈추는 순간을 1초 안에 알기 위한 읽기 전용 프록시
        # (ai-monitor/ai_monitor/swarm_events.py)
        # ai-monitor(mon1, worker) ─(sock-net: 둘만 · 암호화 · 인터넷 안 됨)─▶ socket-proxy(manager)
        # ─▶ docker.sock(읽기 전용)
        # Swarm 의 task 목록은 manager 에게만 묻는다. 통과시키는 것은 GET 몇 개뿐이고 쓰기(POST ·
        # DELETE)는 없다.
        # 재시작 · 개수 조절(ACTION_MODE=swarm)은 서비스 update 하나만 프록시로 연다.
        # 프록시는 요청 내용을 못 거른다. 어떤 서비스에 쓸지는 ai-monitor 의
        # ACTION_SERVICES 가 막는다.
        # 켜는 것은 .env 의 AI_ACTION_MODE=swarm (기본 off)
        out["networks"]["sock-net"] = {
            "driver": "overlay",
            "internal": True,
            "ipam": {"config": [{"subnet": SWARM_SOCK_SUBNET}]},
            "driver_opts": {"com.docker.network.driver.mtu": "1400", "encrypted": "true"},
        }
        try:
            docker_gid = os.stat(
                "/var/run/docker.sock"
            ).st_gid  # render 를 돌린 manager 의 docker 그룹 번호
        except OSError:
            docker_gid = 0  # 소켓이 없는 곳에서 render 만 할 때
        # 아래 끝의 $$ 는 $ 하나 — docker stack 은 $ 하나를 변수로 읽다 실패한다
        api = r"^/(v1\.[0-9]+/)?"
        services["socket-proxy"] = {
            "image": SOCKET_PROXY_IMAGE,
            "command": [
                "-listenip=0.0.0.0",
                f"-allowfrom={SWARM_SOCK_SUBNET}",  # sock-net 에는 이 프록시와 ai-monitor 둘뿐
                f"-allowGET={api}(_ping|version|services(/[a-zA-Z0-9_.-]+)?|tasks)$$",
                # Slack 체크박스 조치(재시작 · 개수 조절)는 서비스 update 하나만 연다 (Single 의
                # containers/…/restart 와 같은 방식). 만들기 · 지우기 · exec · 컨테이너는 없다
                f"-allowPOST={api}services/[a-zA-Z0-9_.-]+/update$$",
                f"-allowHEAD={api}_ping$$",
            ],
            "user": f"65534:{docker_gid}",
            "read_only": True,
            "cap_drop": ["ALL"],
            "volumes": ["/var/run/docker.sock:/var/run/docker.sock:ro"],
            "networks": ["sock-net"],
            "logging": copy.deepcopy(services["ai-monitor"]["logging"]),
            "deploy": {
                "replicas": 1,
                "placement": {"constraints": ["node.role == manager"]},
                "resources": {"limits": {"memory": "32M"}},
                "restart_policy": {"condition": "any", "delay": "5s"},
            },
        }
        add_net(services["ai-monitor"], "sock-net")
        services["ai-monitor"]["environment"].update(
            {"DOCKER_HOST": "tcp://socket-proxy:2375", "SWARM_EVENTS": "true"}
        )
    # 백업은 두 환경 모두 호스트 폴더에 쌓는다 → 호스트에서 바로 다른 서버로 복사할 수 있다
    # (node0: devops 가 당겨 감 · infra/backup/devops/). 폴더 · .backup-store 표식은 사람이 먼저
    # 만든다
    out["volumes"]["backup-store"] = {
        "driver": "local",
        "driver_opts": {"type": "none", "o": "bind", "device": "/srv/gamenuri/backup"},
    }
    # 상태 데이터는 호스트 폴더 /DATA/<이름> (G1). named volume 은 `docker volume rm` · `prune` 한
    # 번에 사라지지만
    # bind 볼륨은 지워도 폴더가 남는다. node0 은 이름을 바꿔(…-bind) 옛 named volume 과 부딪히지
    # 않게 했다 (12/16 이전)
    for vol in COMPOSE_BIND if compose else SWARM_BIND:
        out["volumes"][vol] = {
            "driver": "local",
            "driver_opts": {"type": "none", "o": "bind", "device": data_dir(vol)},
        }
        if compose:
            out["volumes"][vol] = {
                "name": "gamenuri-compose_" + vol + "-bind",
                **out["volumes"][vol],
            }
    for config in out["configs"].values():
        config["file"] = "../" + config["file"].removeprefix("./")
    # Prometheus targets must match the target topology; DNS tasks.* only for Swarm.
    prom = yaml.safe_load((ROOT / "config/prometheus/prometheus.yml").read_text())
    for job in prom["scrape_configs"]:
        if job["job_name"] == "node":
            hosts = {"node0": NODE0_EXPORTER} if compose else NODES
            job["static_configs"] = [
                {"targets": [ip + ":9100"], "labels": {"instance": name}}
                for name, ip in hosts.items()
            ]
        if (
            job["job_name"] == "blackbox-https"
        ):  # HAProxy 입구 — Swarm: app1 의 HAProxy, Single: node0 의 HAProxy
            gws = (
                [NODE0] if compose else [NODES["app1"]]
            )  # Swarm: 게이트웨이 VM 이 없어 app1 의 HAProxy
            job["static_configs"] = [{"targets": ["https://" + ip + "/" for ip in gws]}]
        if job["job_name"] in ("blackbox-front", "blackbox-router"):  # 프론트 nginx 2대
            # Single: node0 의 frontend · frontend2 (8081 · 8082), Swarm: app 노드의 frontend (8080,
            # host 모드)
            path = "/nginx-health" if job["job_name"] == "blackbox-front" else "/api/health"
            if compose:
                fronts = [f"{NODE0}:{p}" for p in (8081, 8082)]
            else:
                fronts = [f"{NODES[n]}:8080" for n in ("app1", "app2")]
            job["static_configs"] = [{"targets": ["http://" + a + path for a in fronts]}]
        if job["job_name"] == "blackbox-vip":  # 이 환경의 입구 VIP 만 (Swarm .243 · Single .244)
            own = "single" if compose else "swarm"
            job["static_configs"] = [
                {
                    "targets": ["https://" + ip + "/"],
                    "labels": {
                        "name": ("Swarm" if k == "swarm" else "Single")
                        + " 입구 VIP ."
                        + ip.split(".")[-1],
                        "own": str(k == own).lower(),
                    },
                }
                for k, ip in VIPS.items()
                if k == own  # 꺼진 다른 환경 VIP 는 안 봄 (매번 실패 → 오류 로그만 쌓임)
            ]
        if job["job_name"] == "blackbox-devops":
            job["static_configs"] = [
                {"targets": [url], "labels": {"name": name}} for name, url in DEVOPS_PROBES.items()
            ]
        if compose and job["job_name"] == "cadvisor":
            job.pop("dns_sd_configs", None)
            job["static_configs"] = [{"targets": ["cadvisor:8080"]}]
        if compose and job["job_name"] == "backend":
            job.pop("dns_sd_configs", None)
            job.pop("relabel_configs", None)
            job["static_configs"] = [
                {"targets": [d + "-svc:8000"], "labels": {"service": d, "env": "single"}}
                for d in DOMAIN
            ]
    prom_file = TARGET / ("prometheus-" + mode + ".generated.yml")
    out["configs"]["prometheus_yml"]["file"] = "./" + prom_file.name
    return out, prom, jobs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["compose", "swarm"])
    args = parser.parse_args()
    out, prom, jobs = render(args.mode)
    path = TARGET / (args.mode + ".generated.yml")
    path.write_text(yaml.safe_dump(out, sort_keys=False, allow_unicode=True), encoding="utf-8")
    (TARGET / ("prometheus-" + args.mode + ".generated.yml")).write_text(
        yaml.safe_dump(prom, sort_keys=False)
    )
    cron = [
        "# Install in the designated host's crontab only after initialization.",
        "# Set host timezone to Asia/Seoul; use a single scheduler host.",
        "# 경로는 render.py 를 실행한 레포 위치 "
        "(node0: ~/game-nuri, 12/15 전에는 /opt/game-nuri/repo 고정).",
        "# node0 의 backup 은 이 줄 대신 infra/backup/node0-backup.sh (권한 정리까지 함).",
    ]
    for name, spec in jobs.items():
        cron.append(spec + " " + (TARGET / "run-job.sh").as_posix() + " " + args.mode + " " + name)
    (TARGET / (args.mode + ".generated.cron")).write_text("\n".join(cron) + "\n")
    # 노드별로 만들 /DATA 폴더 (prepare-data-dirs.sh 가 읽는다): "<노드> <폴더> <서비스>"
    (TARGET / (args.mode + ".data-dirs")).write_text(
        "".join(f"{node} {path} {BIND_SERVICE[vol]}\n" for vol, path, node in bind_dirs(args.mode))
    )
    print(path, len(out["services"]), "services")


if __name__ == "__main__":
    main()
