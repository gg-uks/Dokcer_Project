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


def set_ai(key: str, ai: dict | None) -> None:
    """감지 뒤 몇 초 늦게 온 AI 원인을 그 장애 기록에 채운다."""
    data = _all()
    if ai and (iid := data["open"].get(key)):
        data["items"][iid]["ai_cause"] = ai.get("cause", "")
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


def close_matching(prefix: str, job_rx: str, text: str) -> list[str]:
    """열린 장애 중 key 가 `prefix + 서비스` 이고 서비스가 job_rx 에 맞는 것을 조용히 닫는다.

    정해진 때만 돌고 끝나는 작업은 이제 멈춤으로 안 보지만, 그 전에 열린 기록은 start 이벤트가
    안 와서 영원히 '처리 중'으로 남는다. 시작할 때 한 번 정리한다 (Slack · 보고서 없음).
    """
    data = _all()
    closed = []
    keys = [k for k in data["open"] if k.startswith(prefix) and re.search(job_rx, k[len(prefix) :])]
    for key in keys:
        iid = data["open"].pop(key)
        if inc := data["items"].get(iid):
            inc["ended_at"] = time.time()
            inc["events"].append({"t": inc["ended_at"], "kind": "복구", "text": text[:300]})
        closed.append(key)
    if closed:
        _save()
    return closed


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


# 경보 이름 → 현황판에 보일 짧은 한국어 (없으면 경보 이름 그대로)
ALERT_KO = {
    "JobMissed": "정해진 작업 안 돎",
    "DevopsServiceDown": "CI/CD 서버 응답 없음",
    "EntryVipDown": "입구 VIP 응답 없음",
    "AiMonitorAiFailing": "AI 판단 실패",
    "AiMonitorDown": "ai-monitor 다운",
    "AlertmanagerToAiMonitorFailing": "경보 전달 실패",
    "BackendDegraded": "백엔드 일부 다운",
    "BackendHigh5xx": "백엔드 5xx 급증",
    "BackendServiceDown": "백엔드 서비스 다운",
    "BackendSlow": "백엔드 응답 느림",
    "BackupFailed": "백업 실패",
    "BackupNeverReported": "백업 기록 없음",
    "BackupStale": "백업 26시간 없음",
    "CertExpiringCritical": "인증서 3일 내 만료",
    "CertExpiringSoon": "인증서 14일 내 만료",
    "ContainerCrashLog": "비정상 종료 로그",
    "ContainerOOMKilled": "메모리 초과 재시작",
    "ElasticsearchClusterRed": "ES 클러스터 red",
    "ElasticsearchDiskHigh": "ES 디스크 부족",
    "ElasticsearchDown": "ES 다운",
    "ElasticsearchHeapHigh": "ES 힙 부족",
    "EntryDown": "사용자 입구 응답 없음",
    "FrontDown": "프론트 nginx 응답 없음",
    "ApiRouteDown": "/api 전달 실패",
    "ServiceDownSingle": "서비스 컨테이너 없음",
    "TargetDown": "수집 대상 응답 없음",
    "ErrorLogSpike": "에러 로그 급증",
    "KafkaBrokerDown": "Kafka 브로커 다운",
    "KafkaConnectStatusStale": "Connect 상태 끊김",
    "KafkaConnectTaskFailed": "Connect 작업 실패",
    "KafkaConsumerLagHigh": "Kafka 처리 지연",
    "KafkaExporterDown": "Kafka 지표 끊김",
    "KafkaHostDiskLow": "Kafka 디스크 부족",
    "KafkaServiceNotActive": "Kafka 서비스 중지",
    "KafkaUnderReplicatedPartitions": "Kafka 복제 부족",
    "KafkaWritesBlocked": "Kafka 쓰기 막힘",
    "MariaDBConnectionsHigh": "MariaDB 연결 과다",
    "MariaDBDown": "MariaDB 다운",
    "MariaDBReplicationBroken": "DB 복제 끊김",
    "MariaDBReplicationLag": "DB 복제 지연",
    "MongoDBDown": "MongoDB 다운",
    "MongoReplicaSetUnhealthy": "Mongo 복제 이상",
    "MonstacheSyncGap": "검색 동기화 밀림",
    "NodeCpuHigh": "노드 CPU 과부하",
    "NodeDiskCritical": "노드 디스크 위험",
    "NodeDiskLow": "노드 디스크 부족",
    "NodeDown": "노드 다운",
    "NodeMemoryLow": "노드 메모리 부족",
    "RawTopicNoData": "수집 멈춤",
    "RawTopicNoDataWeekly": "주간 수집 멈춤",
    "SLOAvailabilityBurnFast": "오류 예산 급소진",
    "SLOAvailabilityBurnSlow": "오류 예산 소진",
    "SLOLatencyBurnFast": "지연 예산 급소진",
    "SLOLatencyBurnSlow": "지연 예산 소진",
    "ServiceReplicasMissing": "복제 수 부족",
    "ValkeyDown": "Valkey 다운",
    "ValkeyMemoryHigh": "Valkey 메모리 부족",
    "WebHigh5xx": "웹 5xx 급증",
}
OK_TEXT = "정상 작동 중"  # diagnose.Diagnosis.headline 이 정상일 때


def _target(inc: dict) -> str:
    """무엇에 대한 장애인지 짧게.

    '⚠️ 경보 ErrorLogSpike ×2 · 주의 필요 — 백엔드' → '에러 로그 급증'
    '🔴 겜누리 이상 감지 — 백엔드, CPU'            → '백엔드, CPU'
    """
    title = inc.get("title", "")
    if m := re.search(r"경보 (\S+)", title):
        return ALERT_KO.get(m.group(1), m.group(1))[:40]
    if "—" in title:
        return title.split("—", 1)[1].strip()[:40]
    return re.sub(r"[🚨⚠️🔴🟡🟢✅]", "", title).strip()[:40]


def _content(inc: dict) -> str:
    """판단 첫 줄 → 없으면 제목의 상태 부분. '정상 작동 중' 은 내용으로 쓰지 않는다.

    (경보는 왔는데 자원 · 경로 점검이 정상이면 제목 끝이 '정상 작동 중' 이라 헷갈린다)
    """
    for f in inc.get("findings") or []:
        if f and OK_TEXT not in f:
            return re.sub(r"^요청 경로 [①②③] |^데이터 경로 [①②③] ", "", f)[:80]
    title = inc.get("title", "")
    tail = title.split("·", 1)[1].strip() if "·" in title else title
    if OK_TEXT in tail or not tail:
        return "경보만 발생 — 자원 · 경로 점검은 이상 없음"
    return tail[:80]


def open_count() -> int:
    """지금 '처리 중'인 장애 수 (관제 현황판 배너 · /metrics)."""
    return len(_all()["open"])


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
