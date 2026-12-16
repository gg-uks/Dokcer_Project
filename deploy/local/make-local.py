#!/usr/bin/env python3
"""운영 스택(deploy/docker-stack.yml)에서 PC 1대용 테스트 스택을 만든다.

    python3 deploy/local/make-local.py      → docker-stack.local.yml · docker-stack.local-lite.yml

바꾸는 것만 바꾼다 (서비스 · 네트워크 · secret · config 구조는 운영과 같음):
  - 노드 고정 라벨 제거 (노드 1대) · node.role 조건만 남김
  - replicas 2 → 1 · 리소스 예약 제거 · 메모리 한도와 JVM 힙 축소
  - 백업 NFS 볼륨 → 일반 로컬 볼륨
  - lite: Kibana · Grafana · DB exporter · cAdvisor · Loki · Alloy · Portainer 제외 (약 2GB 절약)
운영 스택을 고친 뒤에는 이 스크립트를 다시 실행한다.
"""

import copy
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "docker-stack.yml"

LIMITS = {  # 서비스: 메모리 한도 (로컬)
    "frontend": "96M",
    **{f"{d}-svc": "256M" for d in ("user", "game", "price", "review", "event")},  # 도메인 API
    "refiner": "192M",
    "kafka-connect": "768M",
    "kafka1": "900M",
    "kafka2": "900M",
    "kafka3": "900M",
    "kafka4": "320M",
    "kafka5": "320M",
    "mariadb-pr": "400M",
    "mariadb-re": "400M",
    "mongodb-pr": "450M",
    "mongo-se1": "450M",
    "mongo-se2": "450M",
    "valkey": "128M",
    "elasticsearch": "1300M",
    "kibana": "768M",
    "prometheus": "384M",
    "loki": "384M",
    "alloy": "160M",
    "portainer": "128M",
    "portainer-agent": "64M",
    "elasticsearch-exporter": "64M",
    "valkey-exporter": "32M",
    "pushgateway": "64M",
}
LITE_DROP = {
    "kibana",
    "grafana",
    "mysqld-exporter-pr",
    "mysqld-exporter-re",
    "mongodb-exporter",
    "elasticsearch-exporter",
    "valkey-exporter",
    "cadvisor",
    "loki",
    "alloy",
    "portainer",
    "portainer-agent",
}


class Dumper(yaml.SafeDumper):
    pass


def _str(d: yaml.SafeDumper, s: str) -> yaml.ScalarNode:
    return d.represent_scalar("tag:yaml.org,2002:str", s, style='"' if "\n" not in s else "|")


Dumper.add_representer(str, _str)


def localize(stack: dict, lite: bool) -> dict:
    s = copy.deepcopy({k: v for k, v in stack.items() if not k.startswith("x-")})
    for name in list(s["services"]):
        if lite and name in LITE_DROP:
            del s["services"][name]
            continue
        svc = s["services"][name]
        dep = svc.setdefault("deploy", {})
        pl = dep.get("placement", {})
        keep = [c for c in pl.get("constraints", []) if c.startswith("node.role")]
        dep["placement"] = {"constraints": keep} if keep else {}
        if not dep["placement"]:
            dep.pop("placement")
        if dep.get("replicas", 1) > 1:
            dep["replicas"] = 1
        res = dep.get("resources", {})
        res.pop("reservations", None)
        if name in LIMITS:
            res["limits"] = {"memory": LIMITS[name]}
        if not res:
            dep.pop("resources", None)
        env = svc.get("environment")
        if isinstance(env, dict):
            if "KAFKA_HEAP_OPTS" in env:
                ctrl = env.get("KAFKA_PROCESS_ROLES") == "controller"
                env["KAFKA_HEAP_OPTS"] = "-Xms128m -Xmx192m" if ctrl else "-Xms384m -Xmx384m"
            if "ES_JAVA_OPTS" in env:
                env["ES_JAVA_OPTS"] = "-Xms768m -Xmx768m"
        cmd = svc.get("command")
        if isinstance(cmd, list) and "--wiredTigerCacheSizeGB" in cmd:
            cmd[cmd.index("--wiredTigerCacheSizeGB") + 1] = "0.25"
        if name == "cadvisor":  # Docker Desktop VM 에는 /dev/disk 가 없다
            svc["volumes"] = [v for v in svc["volumes"] if not v.startswith("/dev/disk")]
        if name == "kibana":
            svc["environment"]["NODE_OPTIONS"] = "--max-old-space-size=512"
    s["volumes"]["backup-store"] = {}
    # 로컬은 replicas 를 줄이고 서비스를 빼므로 '복제 수 부족' 경보는 끈다
    s["configs"]["rules_replicas"]["file"] = "./config/prometheus/replicas.off.yml"
    # 게이트웨이(HAProxy)가 없으니 입구 확인(blackbox)도 뺀다 — 있으면 '입구 응답 없음' 이 늘 울린다
    s["services"].pop("blackbox-exporter", None)
    # 상대 경로는 스택 파일 기준 → deploy/local/ 에서 deploy/config/ 로
    for cfg in s["configs"].values():
        cfg["file"] = "../" + cfg["file"].removeprefix("./")
    return s


def main() -> None:
    base = yaml.safe_load(BASE.read_text(encoding="utf-8"))
    head = (
        "# 자동 생성 파일 — 고치지 말 것.\n"
        "# 원본: deploy/docker-stack.yml · 생성: deploy/local/make-local.py\n"
        "# PC 1대(Docker Desktop · 단일 노드 swarm) 테스트용\n"
    )
    for lite, fname in ((False, "docker-stack.local.yml"), (True, "docker-stack.local-lite.yml")):
        out = localize(base, lite)
        text = yaml.dump(out, Dumper=Dumper, sort_keys=False, allow_unicode=True, width=10000)
        (HERE / fname).write_text(head + text, encoding="utf-8")
        print(f"{fname}: 서비스 {len(out['services'])}개")


if __name__ == "__main__":
    main()
