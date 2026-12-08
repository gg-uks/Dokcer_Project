"""종합 점검 결과를 사람이 읽기 쉬운 Slack 메시지로 만든다.

🟢 겜누리 정상 작동 중              ← 한눈에 결론
판단 · AI 해석                      ← 무엇이 문제인지, 왜, 무엇을 할지
CPU 🟢 | 메모리 🔴 | 디스크 🟢 | 네트워크 🟢  ← 4대 리소스 (노드별 값은 아래 작은 글씨)
요청 경로 🟢 프론트 → 🟢 백엔드 5/5 → 🔴 MariaDB 쓰기 …
데이터 경로 🟢 Kafka 3/3 → 🟢 밀린 메시지 → 🟢 Connect
많이 쓰는 컨테이너 · 먼저 확인할 것 · 점검 시각
☐ 조치 체크박스 · [선택한 조치 실행] [무시] [🔄 다시 점검]
"""

from datetime import datetime, timedelta, timezone

from ai_monitor.diagnose import ICON, LIMITS, NA, Diagnosis, Item

KST = timezone(timedelta(hours=9))


def _chain(items: list[Item]) -> str:
    return "  →  ".join(f"{ICON[i.status]} {i.name}" for i in items)


def _problems(items: list[Item]) -> list[str]:
    return [f"{ICON[i.status]} {i.name}: {i.summary}" for i in items if i.status != NA]


def _ai_lines(ai: dict | None) -> list[str]:
    if not ai:
        return []
    lines = [f"*AI 해석* ({ai.get('severity_ko', '')}) {ai.get('cause', '')}"]
    if ai.get("impact"):
        lines.append(f"*영향* {ai['impact']}")
    acts = [str(a) for a in ai.get("actions") or [] if "확인 필요" not in str(a)][:3]
    if acts:
        lines.append("*권장 조치* " + " / ".join(acts))
    return lines


def _verdict(d: Diagnosis) -> str:
    if d.findings:
        return "\n".join(f"{n}. {f}" for n, f in enumerate(d.findings, 1))
    return "모든 항목이 기준 안에 있습니다. 조치할 것이 없습니다."


def _now() -> str:
    return datetime.now(KST).strftime("%m-%d %H:%M KST")


def title_for(d: Diagnosis, prefix: str = "겜누리") -> str:
    return f"{ICON[d.status]} {prefix} {d.headline}"


def blocks(d: Diagnosis, title: str, alert: str = "", ai: dict | None = None) -> list[dict]:
    out: list[dict] = [{"type": "header", "text": {"type": "plain_text", "text": title[:150]}}]
    if alert:
        out.append({"type": "section", "text": {"type": "mrkdwn", "text": alert[:2900]}})
    judge = "*판단*\n" + _verdict(d)
    if ai_lines := _ai_lines(ai):
        judge += "\n\n" + "\n".join(ai_lines)
    out.append({"type": "section", "text": {"type": "mrkdwn", "text": judge[:2900]}})
    out.append({"type": "divider"})

    out.append(
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": "*4대 리소스* (노드 중 가장 높은 값)"},
            "fields": [
                {"type": "mrkdwn", "text": f"*{i.name}* {ICON[i.status]}\n{i.summary}"[:1900]}
                for i in d.resources
            ],
        }
    )
    details = [f"{i.name}: {i.detail}" for i in d.resources if i.detail]
    limits = " · ".join(f"{k} 🟡{w:.0%} 🔴{c:.0%}" for k, (w, c) in LIMITS.items())
    out.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": ("\n".join(details) + "\n" if details else "") + f"기준: {limits}",
                }
            ],
        }
    )

    if d.request_path:
        text = "*요청 경로* (사용자 화면 → API → 저장소)\n" + _chain(d.request_path)
        text += "\n" + "\n".join(_problems(d.request_path))
        out.append({"type": "section", "text": {"type": "mrkdwn", "text": text[:2900]}})
    if d.data_path:
        text = "*데이터 경로* (수집 → Kafka → 정제 → 저장)\n" + _chain(d.data_path)
        text += "\n" + "\n".join(_problems(d.data_path))
        out.append({"type": "section", "text": {"type": "mrkdwn", "text": text[:2900]}})

    usage = []
    if d.top_mem:
        usage.append("메모리: " + ", ".join(d.top_mem))
    if d.top_cpu:
        usage.append("CPU: " + ", ".join(d.top_cpu))
    if d.oom:
        usage.append("⚠️ 최근 30분 OOM 재시작: " + ", ".join(d.oom))
    if usage:
        out.append(
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": "*많이 쓰는 컨테이너*\n" + "\n".join(usage)},
            }
        )
    if d.checks:
        text = "*먼저 확인할 것*\n" + "\n".join(f"• `{c}`" for c in d.checks[:4])
        out.append({"type": "section", "text": {"type": "mrkdwn", "text": text}})
    out.append(
        {
            "type": "context",
            "elements": [
                {"type": "mrkdwn", "text": f"점검 {_now()} · Prometheus 지표 + /api/health"}
            ],
        }
    )
    return out


def text(d: Diagnosis, title: str, alert: str = "", ai: dict | None = None) -> str:
    """웹훅 · 로그용 (블록을 못 쓰는 곳). 같은 내용을 줄글로."""
    lines = [f"*{title}*"]
    if alert:
        lines.append(alert)
    lines += ["*판단*", _verdict(d), *_ai_lines(ai)]
    lines.append(
        "*4대 리소스* " + " | ".join(f"{i.name} {ICON[i.status]} {i.summary}" for i in d.resources)
    )
    if d.request_path:
        lines.append("*요청 경로* " + _chain(d.request_path))
        lines += _problems(d.request_path)
    if d.data_path:
        lines.append("*데이터 경로* " + _chain(d.data_path))
    if d.top_mem:
        lines.append("*메모리 상위* " + ", ".join(d.top_mem))
    lines.append(f"_점검 {_now()}_")
    return "\n".join(lines)
