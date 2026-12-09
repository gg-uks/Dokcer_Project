"""① 장애 보고서 자동 작성 — 감지부터 복구까지 기록하고, 복구되면 AI 가 보고서를 쓴다.

  감지(경보 · 자동 감시) ─ open()      타임라인에 '감지' + 판단 · AI 원인
  악화 · 재알림          ─ event()
  Slack 조치 실행        ─ event()     누가 · 무엇을 · 결과
  복구                   ─ close()     → report(): AI 보고서(JSON) → 마크다운
                                         → 처음 경보 스레드에 게시
                                         → <데이터폴더>/incidents/<id>.md 저장
AI 가 없거나 실패해도 타임라인만으로 보고서를 만든다.
"""

import re
import time
from datetime import datetime, timedelta, timezone

from ai_monitor import llm, store

KST = timezone(timedelta(hours=9))
NAME = "incidents"


def _all() -> dict:
    return store.load(NAME, {"items": {}, "open": {}, "threads": {}})


def _save() -> None:
    data = _all()
    # 오래된 기록은 200건만 남긴다
    items = data["items"]
    if len(items) > 200:
        for old in sorted(items, key=lambda k: items[k]["started_at"])[: len(items) - 200]:
            items.pop(old, None)
    store.save(NAME, data)


def _kst(t: float) -> str:
    return datetime.fromtimestamp(t, KST).strftime("%m-%d %H:%M:%S")


def open_incident(key: str, title: str, findings: list[str], ai: dict | None) -> str:
    """같은 key 로 이미 열린 장애가 있으면 그걸 쓴다."""
    data = _all()
    if key in data["open"]:
        return data["open"][key]
    now = time.time()
    iid = datetime.fromtimestamp(now, KST).strftime("%Y%m%d-%H%M%S")
    data["items"][iid] = {
        "id": iid,
        "key": key,
        "title": title,
        "started_at": now,
        "ended_at": None,
        "thread_ts": None,
        "findings": findings[:6],
        "ai_cause": (ai or {}).get("cause", ""),
        "events": [{"t": now, "kind": "감지", "text": title}],
    }
    data["open"][key] = iid
    _save()
    return iid


def link_thread(key: str, ts: str | None) -> None:
    data = _all()
    iid = data["open"].get(key)
    if iid and ts:
        data["items"][iid]["thread_ts"] = ts
        data["threads"][ts] = iid
        _save()


def event(key: str, kind: str, text: str) -> None:
    data = _all()
    if iid := data["open"].get(key):
        data["items"][iid]["events"].append({"t": time.time(), "kind": kind, "text": text[:300]})
        _save()


def event_by_thread(ts: str, kind: str, text: str) -> None:
    """Slack 버튼(메시지 ts)으로 들어온 조치를 그 장애에 기록."""
    data = _all()
    iid = data["threads"].get(ts)
    if iid and data["items"].get(iid, {}).get("ended_at") is None:
        data["items"][iid]["events"].append({"t": time.time(), "kind": kind, "text": text[:300]})
        _save()


def close(key: str, text: str) -> dict | None:
    data = _all()
    iid = data["open"].pop(key, None)
    if not iid or iid not in data["items"]:
        _save()
        return None
    inc = data["items"][iid]
    inc["ended_at"] = time.time()
    inc["events"].append({"t": inc["ended_at"], "kind": "복구", "text": text[:300]})
    _save()
    return inc


def get(iid: str) -> dict | None:
    return _all()["items"].get(iid)


def recent(n: int = 20) -> list[dict]:
    items = _all()["items"].values()
    return sorted(items, key=lambda i: i["started_at"], reverse=True)[:n]


def _ago(t: float) -> str:
    sec = int(time.time() - t)
    if sec < 60:
        return f"{sec}초 전"
    if sec < 3600:
        return f"{sec // 60}분 전"
    if sec < 86400:
        return f"{sec // 3600}시간 전"
    return f"{sec // 86400}일 전"


def _target(inc: dict) -> str:
    """무엇에 대한 장애인지 짧게.

    '⚠️ 경보 ErrorLogSpike ×2 · 주의 필요 — 백엔드' → 'ErrorLogSpike'
    '🔴 겜누리 이상 감지 — 백엔드, CPU'            → '백엔드, CPU'
    """
    title = inc.get("title", "")
    if m := re.search(r"경보 (\S+)", title):
        return m.group(1)[:40]
    if "—" in title:
        return title.split("—", 1)[1].strip()[:40]
    return re.sub(r"[🚨⚠️🔴🟡🟢✅]", "", title).strip()[:40]


def _content(inc: dict) -> str:
    """판단 첫 줄 (없으면 제목에서 상태 부분)."""
    if inc.get("findings"):
        return re.sub(r"^요청 경로 [①②③] |^데이터 경로 [①②③] ", "", inc["findings"][0])[:80]
    title = inc.get("title", "")
    return (title.split("·", 1)[1].strip() if "·" in title else title)[:80]


def board(n: int = 15) -> list[dict]:
    """진행 중인 것 먼저, 그다음 최근 복구된 것."""
    rows = recent(50)
    rows.sort(key=lambda i: (i["ended_at"] is not None, -i["started_at"]))
    return [
        {
            "id": i["id"],
            "ago": _ago(i["started_at"]),
            "service": _target(i),
            "title": _content(i),
            "state": "처리 중" if i["ended_at"] is None else "처리 완료",
            "minutes": str(_minutes(i)),
        }
        for i in rows[:n]
    ]


# ── 보고서 ─────────────────────────────────────────────────────────

PROMPT = """{header}
아래 장애 기록으로 장애 보고서를 쓴다. 기록에 없는 사실은 만들지 않는다.
반드시 다음 JSON 하나만 출력한다:
{{"title": "한 줄 제목", "summary": "무슨 일이 있었는지 두세 문장",
  "cause": "근본 원인 (근거와 함께, 모르면 '확인 필요')",
  "impact": "영향 받은 기능 · 사용자 · 데이터와 시간",
  "prevention": ["재발 방지책 (최대 3개, 구체적으로)"],
  "followups": ["후속으로 확인할 일 (최대 3개)"]}}

[장애 기록]
제목: {title}
시작: {start} KST · 복구: {end} KST · 지속: {minutes}분
감지 당시 판단: {findings}
감지 당시 AI 원인: {ai_cause}
타임라인:
{timeline}
"""


def _minutes(inc: dict) -> int:
    return max(1, round(((inc["ended_at"] or time.time()) - inc["started_at"]) / 60))


def _timeline(inc: dict) -> str:
    return "\n".join(f"- {_kst(e['t'])} [{e['kind']}] {e['text']}" for e in inc["events"])


def to_markdown(inc: dict, ai: dict | None) -> str:
    ai = ai or {}
    lines = [
        f"# 장애 보고서 {inc['id']} — {ai.get('title') or inc['title']}",
        "",
        f"- 시작: {_kst(inc['started_at'])} KST",
        f"- 복구: {_kst(inc['ended_at']) if inc['ended_at'] else '진행 중'} KST",
        f"- 지속: {_minutes(inc)}분",
        "",
        "## 요약",
        ai.get("summary") or "(AI 없음) 아래 타임라인 참고",
        "",
        "## 원인",
        ai.get("cause") or inc.get("ai_cause") or "확인 필요",
        "",
        "## 영향",
        ai.get("impact") or "확인 필요",
        "",
        "## 감지 당시 판단",
        *[f"- {f}" for f in inc.get("findings") or ["(기록 없음)"]],
        "",
        "## 타임라인 (KST)",
        _timeline(inc),
    ]
    if ai.get("prevention"):
        lines += ["", "## 재발 방지", *[f"- {p}" for p in ai["prevention"]]]
    if ai.get("followups"):
        lines += ["", "## 후속 확인", *[f"- [ ] {p}" for p in ai["followups"]]]
    lines += ["", "_ai-monitor 가 자동 작성 · 사람이 검토 후 docs/ 에 옮긴다_"]
    return "\n".join(lines) + "\n"


async def report(inc: dict) -> tuple[str, str | None]:
    """(마크다운, 저장 경로). AI 실패 시 타임라인만으로."""
    ai = await llm.ask(
        PROMPT.format(
            header=llm.header(),
            title=inc["title"],
            start=_kst(inc["started_at"]),
            end=_kst(inc["ended_at"]) if inc["ended_at"] else "진행 중",
            minutes=_minutes(inc),
            findings=" / ".join(inc.get("findings") or []) or "없음",
            ai_cause=inc.get("ai_cause") or "없음",
            timeline=_timeline(inc),
        ),
        "summary",
    )
    md = to_markdown(inc, ai)
    return md, store.write_text(f"incidents/{inc['id']}.md", md)


def slack_text(md: str) -> str:
    """마크다운 → Slack mrkdwn (제목 굵게, 체크박스 정리)."""
    out = []
    for ln in md.splitlines():
        if ln.startswith("# "):
            out.append(f"📝 *{ln[2:]}*")
        elif ln.startswith("## "):
            out.append(f"\n*{ln[3:]}*")
        else:
            out.append(ln.replace("- [ ] ", "☐ "))
    return "\n".join(out)
