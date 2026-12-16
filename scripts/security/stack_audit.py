"""도커 배포 파일 보안 점검 — 누가 언제 돌려도 같은 숫자가 나오게.

    python scripts/security/stack_audit.py                    # 원본 deploy/docker-stack.yml
    python scripts/security/stack_audit.py --render swarm     # 실제 배포되는 Swarm 결과 (render.py)
    python scripts/security/stack_audit.py --render compose   # Single(node0)
    python scripts/security/stack_audit.py --render swarm --detail   # 서비스별 표까지

기준은 docs/security.md 의 통제 항목(C-xx). 결과는 Markdown 표로 출력한다 (PR · 문서에 그대로 붙임).
비밀값은 읽지 않는다: 환경 변수는 '이름' 만 보고 값은 출력하지 않는다.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
STACK = ROOT / "deploy" / "docker-stack.yml"
SECRET_NAME = re.compile(r"(PASS|SECRET|TOKEN|API_?KEY|PRIVATE)", re.I)
# 우리가 만드는 이미지(.gitea/workflows/deploy.yml build matrix) → 실행 사용자 (Dockerfile 의 마지막 USER)
OWN_IMAGE_USER = {
    "backend": "app",
    "collector": "app",
    "refiner": "app",
    "ai-monitor": "app",
    "kafka-connect": "appuser",
    "frontend": "",  # nginx 기본 = root 로 시작
    "ops-tools": "",
    "elasticsearch": "elasticsearch",  # USER 없음 → 기반 공식 이미지(elasticsearch, uid 1000)를 따름
}


def load(render: str | None) -> tuple[dict, str]:
    if not render:
        return yaml.safe_load(STACK.read_text(encoding="utf-8")), "deploy/docker-stack.yml (원본)"
    sys.path.insert(0, str(ROOT / "deploy" / "targets"))
    import render as r  # noqa: PLC0415 — render.py 를 그대로 써서 실제 배포 결과를 본다

    out, _prom, _jobs = r.render(render)
    return out, f"render.py {render} 결과 (실제 배포)"


def _env_names(env) -> list[str]:  # noqa: ANN001
    if isinstance(env, dict):
        return list(env)
    return [str(x).split("=", 1)[0] for x in (env or [])]


def check(name: str, svc: dict, swarm: bool) -> dict[str, bool | None]:
    vols = [
        str(v.get("source", "")) if isinstance(v, dict) else str(v)
        for v in svc.get("volumes") or []
    ]
    dep = svc.get("deploy") or {}
    limits = (dep.get("resources") or {}).get("limits") or {}
    sec = [str(x) for x in svc.get("security_opt") or []]
    image = str(svc.get("image", ""))
    plain_secret = [
        n
        for n in _env_names(svc.get("environment"))
        if SECRET_NAME.search(n) and not n.endswith("_FILE")
    ]
    own = re.search(r"/gamenuri/([a-z0-9-]+):", image)
    if svc.get("user"):
        non_root: bool | None = str(svc["user"]).split(":")[0] not in ("0", "root")
    elif own:
        non_root = bool(OWN_IMAGE_USER.get(own.group(1), ""))
    else:
        non_root = None  # 외부 이미지: 기본 실행 사용자는 VM 에서 docker exec <c> id 로 확인
    return {
        "non_root": non_root,
        "cap_drop": "ALL" in [str(c).upper() for c in svc.get("cap_drop") or []],
        # Swarm 서비스는 security_opt 를 무시 → 노드 daemon.json 의 no-new-privileges 로만 가능
        "no_new_priv": any("no-new-privileges" in x for x in sec) if not swarm else None,
        "read_only": bool(svc.get("read_only")),
        "no_docker_sock": not any("docker.sock" in v for v in vols),
        "not_privileged": not svc.get("privileged"),
        "limits": bool(limits.get("memory")) or bool(svc.get("mem_limit")),
        "healthcheck": bool(svc.get("healthcheck"))
        and not (svc.get("healthcheck") or {}).get("disable"),
        "no_plain_secret_env": not plain_secret,
        "image_digest": "@sha256:" in image,
        "no_publish": not svc.get("ports"),
    }


LABELS = {
    "non_root": "C-01 root 아님 (우리 이미지 + user 지정)",
    "cap_drop": "C-02 cap_drop ALL",
    "no_new_priv": "C-03 no-new-privileges",
    "read_only": "C-04 read_only 파일시스템",
    "no_docker_sock": "C-05 docker.sock 연결 없음",
    "not_privileged": "C-06 privileged 아님",
    "limits": "C-07 메모리 제한",
    "healthcheck": "C-08 healthcheck",
    "no_plain_secret_env": "C-09 환경 변수에 비밀 없음 (secret 사용)",
    "image_digest": "C-10 이미지 digest 고정",
    "no_publish": "C-11 호스트 포트 안 엶",
}


def dockerfiles() -> list[tuple[str, str, str]]:
    rows = []
    for f in sorted(ROOT.glob("**/*Dockerfile*")):
        if "node_modules" in f.parts or ".git" in f.parts:
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        users = re.findall(r"^\s*USER\s+(\S+)", text, re.M)
        base = re.findall(r"^\s*FROM\s+(\S+)", text, re.M)
        rows.append(
            (str(f.relative_to(ROOT)), users[-1] if users else "", base[-1] if base else "")
        )
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--render", choices=["swarm", "compose"])
    ap.add_argument("--detail", action="store_true", help="서비스별 표도 출력")
    a = ap.parse_args()
    doc, title = load(a.render)
    swarm = a.render != "compose" and "deploy" in str(doc)
    services = doc.get("services") or {}
    res = {n: check(n, s, swarm) for n, s in services.items()}

    print(f"## 점검: {title} — 서비스 {len(res)}개\n")
    print("| 통제 | 지킴 | 비율 | 안 지킨 서비스 (앞 8개) |\n|---|---|---|---|")
    for key, label in LABELS.items():
        vals = {n: r[key] for n, r in res.items()}
        known = {n: v for n, v in vals.items() if v is not None}
        if not known:
            note = (
                "Swarm 은 서비스 단위로 못 씀 → 노드 daemon.json"
                if key == "no_new_priv"
                else "이미지 USER 확인"
            )
            print(f"| {label} | - | - | {note} |")
            continue
        ok = sum(1 for v in known.values() if v)
        bad = [n for n, v in known.items() if not v]
        print(f"| {label} | {ok}/{len(known)} | {ok * 100 // len(known)}% | {', '.join(bad[:8])} |")

    nets = doc.get("networks") or {}
    print("\n| 네트워크 | internal | 암호화 |\n|---|---|---|")
    for n, v in nets.items():
        v = v or {}
        enc = "encrypted" in (v.get("driver_opts") or {})
        print(f"| {n} | {'예' if v.get('internal') else '아니오'} | {'예' if enc else '아니오'} |")

    print("\n| Dockerfile | 마지막 USER | 기반 이미지 |\n|---|---|---|")
    for path, user, base in dockerfiles():
        print(f"| `{path}` | {user or '**없음** (기반 이미지 사용자를 따름)'} | `{base}` |")

    if a.detail:
        keys = list(LABELS)
        print("\n| 서비스 | " + " | ".join(LABELS[k].split()[0] for k in keys) + " |")
        print("|---|" + "---|" * len(keys))
        for n, r in res.items():
            cells = ["-" if r[k] is None else ("✅" if r[k] else "❌") for k in keys]
            print(f"| {n} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
