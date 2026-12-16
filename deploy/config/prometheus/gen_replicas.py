"""docker-stack.yml → Prometheus 기록 규칙: 서비스별 '떠 있어야 하는 개수' · 작업 실행 주기 · Kafka 브로커 수.

    python3 deploy/config/prometheus/gen_replicas.py   # docker-stack.yml 을 바꾸면 다시 실행

ServiceReplicasMissing 경보가 이 값과 cAdvisor 가 본 실행 중 컨테이너 수를 비교한다.
빼는 것: 노드마다 1개(global) · swarm-cronjob 이 돌리는 1회성 작업(replicas 0) ·
render.py 가 배포 때 지우는 서비스(swarm-cronjob — 예약은 호스트 크론탭이 대신한다).
작업(replicas 0 + swarm.cronjob.schedule)은 '실행 간격의 최댓값(초)'을 따로 남긴다 → JobMissed 경보 · 관제상황판.
"""

import itertools

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]  # deploy/
OUT = Path(__file__).parent / "rules" / "replicas.rules.yml"
# deploy/targets/render.py 가 스택에서 지우는 서비스 — 안 뜨는 게 정상이라 '모자람' 경보 기준에서 뺀다
NOT_DEPLOYED = {"swarm-cronjob"}


def expected() -> dict[str, int]:
    services = yaml.safe_load((ROOT / "docker-stack.yml").read_text(encoding="utf-8"))["services"]
    out = {}
    for name, svc in services.items():
        dep = svc.get("deploy") or {}
        if dep.get("mode") == "global" or name in NOT_DEPLOYED:
            continue
        n = dep.get("replicas", 1)
        if n > 0:
            out[name] = n
    return out


def _field(spec: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in spec.split(","):
        rng, _, step = part.partition("/")
        if rng == "*":
            a, b = lo, hi
        elif "-" in rng:
            a, b = (int(x) for x in rng.split("-"))
        else:
            a = b = int(rng)
        out.update(range(a, b + 1, int(step or 1)))
    return out


def interval_seconds(cron: str) -> int:
    """cron 5필드 → 일주일 동안 연속한 두 실행 사이의 가장 긴 간격(초). 요일 0=일요일."""
    m, h, dom, mon, dow = cron.split()
    if dom != "*" or mon != "*":
        raise ValueError(f"일 · 월 지정은 지원 안 함: {cron}")
    mins, hours = _field(m, 0, 59), _field(h, 0, 23)
    days = {d % 7 for d in _field(dow, 0, 7)}
    times = sorted(
        d * 1440 + hh * 60 + mm for d, hh, mm in itertools.product(days, hours, mins)
    )
    gaps = [b - a for a, b in itertools.pairwise(times)] + [times[0] + 7 * 1440 - times[-1]]
    return max(gaps) * 60


def jobs() -> dict[str, int]:
    services = yaml.safe_load((ROOT / "docker-stack.yml").read_text(encoding="utf-8"))["services"]
    out = {}
    for name, svc in services.items():
        labels = (svc.get("deploy") or {}).get("labels") or []
        for lb in labels:
            if lb.startswith("swarm.cronjob.schedule="):
                out[name] = interval_seconds(lb.split("=", 1)[1])
    return out


def kafka_brokers() -> int:
    text = (ROOT / "docker-stack.yml").read_text(encoding="utf-8")
    services = yaml.safe_load(text)["services"]
    return sum(
        1
        for name, svc in services.items()
        if name.startswith("kafka")
        and "broker" in str((svc.get("environment") or {}).get("KAFKA_PROCESS_ROLES", ""))
    )


def main() -> None:
    rules = [
        {
            "record": "gamenuri:service_replicas_expected",
            "expr": f"vector({n})",
            "labels": {"service": name},
        }
        for name, n in sorted(expected().items())
    ]
    job_rules = [
        {
            "record": "gamenuri:job_interval_seconds",
            "expr": f"vector({sec})",
            "labels": {"service": name},
        }
        for name, sec in sorted(jobs().items())
    ]
    kafka = [{"record": "gamenuri:kafka_brokers_expected", "expr": f"vector({kafka_brokers()})"}]
    head = (
        "# 자동 생성 — 직접 고치지 말 것: python3 deploy/config/prometheus/gen_replicas.py\n"
        "# docker-stack.yml 의 서비스별 replicas (global · 1회성 작업 제외)\n"
    )
    body = yaml.safe_dump(
        {
            "groups": [
                {"name": "replicas-expected", "rules": rules},
                {"name": "jobs-expected", "rules": job_rules + kafka},
            ]
        },
        sort_keys=False,
        allow_unicode=True,
    )
    OUT.write_text(head + body, encoding="utf-8")
    print(f"{OUT.name}: 서비스 {len(rules)}개 · 작업 {len(job_rules)}개")


if __name__ == "__main__":
    main()
