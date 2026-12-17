#!/usr/bin/env python3
"""부하 테스트 결과 분석: Locust CSV + node0 기록 CSV -> 마크다운 표.

읽기만 한다 (서버·Docker 에 접속하지 않는다). 표준 라이브러리만 쓴다.

필요한 파일 (모두 --dir 안에, 파일 이름은 접두어로 찾는다):
  <stages>_stats_history.csv   단계 상승 시험의 Locust 결과 (--csv <stages> --csv-full-history)
  <limits>_stats_history.csv   한계 시험 동안 PC 에서 돌린 Locust 결과 (선택)
  <node>_limits.csv            find-limits.sh 의 기록 (선택)
  <node>_containers.csv        record-resources.sh 의 컨테이너 CPU·메모리
  <node>_vm.csv                record-resources.sh 의 VM CPU·메모리·load
  <node>_state.csv             record-resources.sh 의 상태·재시작·OOM

예)
  python scripts/load/analyze-results.py --dir C:/Users/hi/load-results \\
      --stages night_stages --limits night_limits --node night --out night_report.md

주의:
  - 시각은 PC 와 node0 의 시계가 맞다는 전제로 epoch 로 맞춘다 (NTP 동기화 확인).
  - Locust history 의 p50/p95 는 최근 구간 값이다. 단계 안에서 p50 은 중앙값,
    p95 는 최댓값을 쓰므로 근사치다. 요청 수·실패율은 누적값의 차이라 정확하다.
  - 사용자가 타임아웃에 걸려 대기하는 구간은 요청 수가 줄어든다. 처리 능력으로 읽지 않는다.
"""

from __future__ import annotations

import argparse
import csv
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
PRICE_SUFFIXES = ("/prices", "/history", "/lowest", "/timing", "/prediction", "/deals")
UNITS = {"B": 1 / 1048576, "KiB": 1 / 1024, "MiB": 1.0, "GiB": 1024.0}
LEAD = 3  # 한계 시험 단계 경계 보정(초)

Row = dict[str, str]


def read_csv(path: Path) -> list[Row]:
    if not path.exists():
        print(f"[건너뜀] 파일 없음: {path.name}", file=sys.stderr)
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def num(text: str | None) -> float | None:
    try:
        return float(text) if text not in (None, "", "N/A") else None
    except ValueError:
        return None


def to_mb(text: str) -> float:
    """'149.2MiB / 512MiB' 또는 '149.2MiB' -> MB 숫자 (앞부분만)."""
    m = re.match(r"\s*([\d.]+)\s*(B|KiB|MiB|GiB)", text)
    return float(m[1]) * UNITS[m[2]] if m else 0.0


def clock(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, KST).strftime("%H:%M:%S")


def table(headers: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


def fmt(value: float | None, digits: int = 0) -> str:
    return "-" if value is None else f"{value:,.{digits}f}"


# ---------------------------------------------------------------- Locust history
def ts(r: Row) -> int:
    return int(r["Timestamp"])


def window(rows: list[Row], start: int, end: int) -> list[Row]:
    return [r for r in rows if start <= ts(r) < end]


def summarize(agg: list[Row], start: int, end: int) -> dict[str, float] | None:
    w = window(agg, start, end)
    if len(w) < 2:
        return None
    first, last = w[0], w[-1]
    n_last, n_first = int(last["Total Request Count"]), int(first["Total Request Count"])
    f_last, f_first = int(last["Total Failure Count"]), int(first["Total Failure Count"])
    n, fails = n_last - n_first, f_last - f_first
    total_ms = float(last["Total Average Response Time"]) * n_last
    total_ms -= float(first["Total Average Response Time"]) * n_first
    p50 = [v for r in w if (v := num(r["50%"])) is not None]
    p95 = [v for r in w if (v := num(r["95%"])) is not None]
    return {
        "n": n,
        "fail": fails,
        "avg": total_ms / max(n, 1),
        "p50": statistics.median(p50) if p50 else 0.0,
        "p95": max(p95) if p95 else 0.0,
        "rps": n / max(end - start, 1),
        "users": max(int(r["User Count"]) for r in w),
    }


def price_range(rows: list[Row], start: int, end: int) -> str:
    """가격 API 6개의 p50 범위 (API별 중앙값의 최소~최대)."""
    per_api: dict[str, list[float]] = defaultdict(list)
    for r in window(rows, start, end):
        if r["Name"].endswith(PRICE_SUFFIXES) and (v := num(r["50%"])) is not None:
            per_api[r["Name"]].append(v)
    meds = [statistics.median(v) for v in per_api.values()]
    return f"{min(meds):,.0f}~{max(meds):,.0f}" if meds else "-"


def start_time(rows: list[Row]) -> int | None:
    for r in rows:
        if r["Name"] == "Aggregated" and int(r["User Count"]) > 0:
            return ts(r)
    return None


# ---------------------------------------------------------------- 섹션
def section_stages(rows: list[Row], users: list[int], seconds: int) -> tuple[str, int | None]:
    agg = [r for r in rows if r["Name"] == "Aggregated"]
    t0 = start_time(rows)
    if t0 is None:
        return "", None
    body = []
    for i, u in enumerate(users):
        a, b = t0 + i * seconds, t0 + (i + 1) * seconds
        s = summarize(agg, a, b)
        if s is None:
            continue
        body.append(
            [
                f"{u}명",
                clock(a),
                fmt(s["n"]),
                fmt(s["fail"]),
                f"{100 * s['fail'] / max(s['n'], 1):.1f}%",
                fmt(s["rps"], 1),
                fmt(s["avg"]),
                fmt(s["p50"]),
                fmt(s["p95"]),
                price_range(rows, a, b),
            ]
        )
    head = [
        "단계",
        "시작(KST)",
        "요청",
        "실패",
        "실패율",
        "초당",
        "평균ms",
        "p50",
        "p95",
        "가격API p50 범위",
    ]
    return "## 단계 시험\n\n" + table(head, body), t0


def section_api(rows: list[Row], t0: int, users: list[int], seconds: int, at: int) -> str:
    if at not in users:
        return ""
    i = users.index(at)
    a, b = t0 + i * seconds, t0 + (i + 1) * seconds
    names = sorted({r["Name"] for r in rows if r["Name"] != "Aggregated"})
    body = []
    for n in names:
        w = [r for r in window(rows, a, b) if r["Name"] == n]
        if len(w) < 2:
            continue
        req = int(w[-1]["Total Request Count"]) - int(w[0]["Total Request Count"])
        fail = int(w[-1]["Total Failure Count"]) - int(w[0]["Total Failure Count"])
        p50 = [v for r in w if (v := num(r["50%"])) is not None]
        p95 = [v for r in w if (v := num(r["95%"])) is not None]
        body.append(
            [
                n,
                fmt(statistics.median(p50) if p50 else None),
                fmt(max(p95) if p95 else None),
                fmt(req),
                f"{100 * fail / max(req, 1):.1f}%",
            ]
        )
    return f"## API별 ({at}명 단계)\n\n" + table(["API", "p50ms", "p95ms", "요청", "실패율"], body)


def restarts_at(state: list[Row], name: str, epoch: int) -> int:
    value = 0
    for r in state:
        if r["name"] == name and int(r["epoch"]) <= epoch:
            value = int(r["restart_count"])
    return value


def section_limits(limits: list[Row], state: list[Row], locust: list[Row]) -> str:
    if not limits:
        return ""
    agg = [r for r in locust if r["Name"] == "Aggregated"]
    order: list[str] = []
    for r in limits:
        if r["step"] not in order:
            order.append(r["step"])
    name = limits[0]["container"]
    last_epoch = int(limits[-1]["epoch"]) + 10
    body = []
    prev_restarts = restarts_at(state, name, int(limits[0]["epoch"]) - 1)
    for k, step in enumerate(order):
        rs = [r for r in limits if r["step"] == step]
        # 첫 기록은 한계를 바꾼 뒤 docker stats 를 도는 시간만큼 늦다 -> 경계를 3초 앞당긴다
        a = int(rs[0]["epoch"]) - LEAD
        b = (
            int(next(r["epoch"] for r in limits if r["step"] == order[k + 1])) - LEAD
            if (k + 1 < len(order))
            else last_epoch
        )
        mem = [to_mb(r["mem_usage"]) for r in rs if r["state"] == "running"]
        cpu = [v for r in rs if (v := num(r["cpu_pct"].strip("%"))) is not None]
        end_restarts = restarts_at(state, name, b - 1)
        s = summarize(agg, a, b) if agg else None
        oom = any(
            r["oom_killed"] == "true"
            for r in state
            if r["name"] == name and a <= int(r["epoch"]) < b
        )
        limit = rs[0]["mem_limit_mb"] if rs[0]["mem_limit_mb"] != "0" else rs[0]["cpu_limit"]
        body.append(
            [
                step,
                limit,
                f"{clock(a)}~{clock(b)}",
                fmt(max(mem) if mem else None),
                fmt(max(cpu) / 100 if cpu else None, 2),
                fmt(end_restarts - prev_restarts),
                "예" if oom else "아니오",
                fmt(s["n"]) if s else "-",
                f"{100 * s['fail'] / max(s['n'], 1):.1f}%" if s else "-",
                fmt(s["p95"]) if s else "-",
            ]
        )
        prev_restarts = end_restarts
    head = [
        "단계",
        "한계(MB 또는 코어)",
        "시각(KST)",
        "최대 메모리MB",
        "최대 CPU코어",
        "재시작",
        "OOM기록",
        "요청",
        "실패율",
        "p95ms",
    ]
    note = (
        "\n\n- 재시작이 있는 단계의 p95 는 빠른 502 가 섞여 낮게 나온다. 비교하지 않는다.\n"
        "- `oom_killed` 는 컨테이너가 다시 뜨면 초기화되므로 재시작 횟수를 우선해서 본다."
    )
    return f"## 한계 시험 ({name})\n\n" + table(head, body) + note


def section_resources(
    containers: list[Row],
    state: list[Row],
    t0: int,
    users: list[int],
    seconds: int,
    cpu_at: int,
    top: int,
) -> str:
    if not containers:
        return ""
    idle_a, idle_b = t0 - 70, t0 - 10
    cpu_i = users.index(cpu_at) if cpu_at in users else 0
    cpu_a, cpu_b = t0 + cpu_i * seconds, t0 + (cpu_i + 1) * seconds
    all_end = t0 + len(users) * seconds
    ok_end = cpu_b
    by_name: dict[str, list[Row]] = defaultdict(list)
    for r in containers:
        by_name[r["name"]].append(r)
    stat = []
    for name, rows in by_name.items():

        def mem_of(lo: int, hi: int, rows: list[Row] = rows) -> list[float]:
            return [to_mb(r["mem_usage"]) for r in rows if lo <= int(r["epoch"]) < hi]

        def cpu_of(lo: int, hi: int, rows: list[Row] = rows) -> list[float]:
            return [
                v / 100
                for r in rows
                if lo <= int(r["epoch"]) < hi and (v := num(r["cpu_pct"].strip("%"))) is not None
            ]

        cpu = cpu_of(cpu_a, cpu_b)
        idle = mem_of(idle_a, idle_b)
        mem_all = mem_of(t0, all_end)
        limit = rows[-1]["mem_usage"].split("/")[-1].strip()
        stat.append(
            (
                max(cpu, default=0.0),
                [
                    name.replace("gamenuri-compose-", ""),
                    limit,
                    fmt(statistics.median(idle) if idle else None),
                    fmt(max(mem_of(t0, ok_end), default=None)),
                    fmt(max(mem_all, default=None)),
                    fmt(statistics.mean(cpu) if cpu else None, 2),
                    fmt(max(cpu, default=None), 2),
                ],
            )
        )
    stat.sort(key=lambda x: -x[0])
    body = [row for _, row in stat[:top]]
    head = [
        "컨테이너",
        "한계",
        "평상시MB",
        f"~{cpu_at}명 최대MB",
        "전체 최대MB",
        f"{cpu_at}명 평균CPU코어",
        f"{cpu_at}명 최대CPU코어",
    ]
    text = f"## 컨테이너 자원 (CPU 최대 상위 {top}개)\n\n" + table(head, body)
    text += (
        "\n\n- 평상시 = 단계 시험 시작 직전 60초 (부하 없는 구간). CPU 코어 = CPU% / 100.\n"
        "- 한계 칸은 docker stats 의 메모리 한계 (CPU 한계는 collect-env.sh 의 "
        "_env_containers.csv 에서 본다)."
    )
    bad = defaultdict(lambda: [10**9, 0, False, 0])
    for r in state:
        b = bad[r["name"]]
        rc = int(r["restart_count"])
        b[0], b[1] = min(b[0], rc), max(b[1], rc)
        b[2] = b[2] or r["oom_killed"] == "true"
        b[3] += r["status"] != "running"
    issues = [
        [
            n.replace("gamenuri-compose-", ""),
            f"{v[0]} -> {v[1]}",
            "예" if v[2] else "아니오",
            fmt(v[3]),
        ]
        for n, v in bad.items()
        if v[1] != v[0] or v[2] or v[3]
    ]
    text += "\n\n## 재시작·OOM·비실행 (전체 기록)\n\n"
    text += (
        table(["컨테이너", "재시작 횟수", "OOM 기록", "비실행 표본 수"], issues)
        if issues
        else "재시작·OOM·비실행 컨테이너 없음."
    )
    return text


def section_vm(vm: list[Row], t0: int, users: list[int], seconds: int) -> str:
    if not vm:
        return ""
    body = []
    for i, u in enumerate(users):
        w = [r for r in vm if t0 + i * seconds <= int(r["epoch"]) < t0 + (i + 1) * seconds]
        if not w:
            continue
        cpu = [float(r["vm_cpu_used_pct"]) for r in w]
        mem = [float(r["vm_mem_used_mb"]) for r in w]
        body.append(
            [
                f"{u}명",
                fmt(statistics.median(cpu)),
                fmt(max(cpu)),
                f"{max(mem):,.0f} / {float(w[0]['vm_mem_total_mb']):,.0f}",
                fmt(max(float(r["load1"]) for r in w), 2),
            ]
        )
    return "## VM (node)\n\n" + table(
        ["단계", "CPU% 중앙", "CPU% 최대", "메모리 최대 / 전체 MB", "load1 최대"], body
    )


def main() -> int:
    p = argparse.ArgumentParser(description="부하 테스트 결과를 마크다운 표로 만든다.")
    p.add_argument("--dir", default=".", help="CSV 가 있는 폴더")
    p.add_argument("--stages", required=True, help="단계 시험 Locust 접두어 (예: night_stages)")
    p.add_argument("--limits", help="한계 시험 Locust 접두어 (예: night_limits)")
    p.add_argument("--node", required=True, help="node0 기록 접두어 (예: night)")
    p.add_argument("--stage-users", default="5,25,50,100,200,400")
    p.add_argument("--stage-seconds", type=int, default=600)
    p.add_argument("--api-stage", type=int, default=50, help="API별 표를 만들 단계의 사용자 수")
    p.add_argument("--cpu-stage", type=int, default=50, help="평균·최대 CPU 를 볼 단계")
    p.add_argument("--top", type=int, default=12, help="컨테이너 표에 넣을 개수")
    p.add_argument("--out", help="마크다운으로 저장할 파일 (없으면 화면에 출력)")
    a = p.parse_args()

    d = Path(a.dir)
    users = [int(x) for x in a.stage_users.split(",")]
    stages = read_csv(d / f"{a.stages}_stats_history.csv")
    limits_locust = read_csv(d / f"{a.limits}_stats_history.csv") if a.limits else []
    limits = read_csv(d / f"{a.node}_limits.csv")
    state = read_csv(d / f"{a.node}_state.csv")
    containers = read_csv(d / f"{a.node}_containers.csv")
    vm = read_csv(d / f"{a.node}_vm.csv")

    parts = [f"# 부하 시험 결과 ({datetime.now(KST):%Y-%m-%d %H:%M} 생성)"]
    parts.append(section_limits(limits, state, limits_locust))
    if stages:
        text, t0 = section_stages(stages, users, a.stage_seconds)
        parts.append(text)
        if t0 is not None:
            parts.append(section_api(stages, t0, users, a.stage_seconds, a.api_stage))
            parts.append(
                section_resources(containers, state, t0, users, a.stage_seconds, a.cpu_stage, a.top)
            )
            parts.append(section_vm(vm, t0, users, a.stage_seconds))
    report = "\n\n".join(x for x in parts if x) + "\n"
    if a.out:
        Path(a.out).write_text(report, encoding="utf-8")
        print(f"저장: {a.out}")
    else:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
