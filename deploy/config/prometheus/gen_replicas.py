"""docker-stack.yml 의 replicas → Prometheus 기록 규칙 (서비스별 '떠 있어야 하는 개수').

    python3 deploy/config/prometheus/gen_replicas.py   # docker-stack.yml 을 바꾸면 다시 실행

ServiceReplicasMissing 경보가 이 값과 cAdvisor 가 본 실행 중 컨테이너 수를 비교한다.
빼는 것: 노드마다 1개(global) · swarm-cronjob 이 돌리는 1회성 작업(replicas 0).
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]  # deploy/
OUT = Path(__file__).parent / "rules" / "replicas.rules.yml"


def expected() -> dict[str, int]:
    services = yaml.safe_load((ROOT / "docker-stack.yml").read_text(encoding="utf-8"))["services"]
    out = {}
    for name, svc in services.items():
        dep = svc.get("deploy") or {}
        if dep.get("mode") == "global":
            continue
        n = dep.get("replicas", 1)
        if n > 0:
            out[name] = n
    return out


def main() -> None:
    rules = [
        {
            "record": "gamenuri:service_replicas_expected",
            "expr": f"vector({n})",
            "labels": {"service": name},
        }
        for name, n in sorted(expected().items())
    ]
    head = (
        "# 자동 생성 — 직접 고치지 말 것: python3 deploy/config/prometheus/gen_replicas.py\n"
        "# docker-stack.yml 의 서비스별 replicas (global · 1회성 작업 제외)\n"
    )
    body = yaml.safe_dump(
        {"groups": [{"name": "replicas-expected", "rules": rules}]},
        sort_keys=False,
        allow_unicode=True,
    )
    OUT.write_text(head + body, encoding="utf-8")
    print(f"{OUT.name}: 서비스 {len(rules)}개")


if __name__ == "__main__":
    main()
