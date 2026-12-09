"""①~⑥ AI 추가 기능 — AI 없이(키 없음)도 동작하는지, 규칙 · 가리기 · 형식이 맞는지."""

import asyncio

import pytest
from ai_monitor import incidents, logs, ops, pipeline, qa
from ai_monitor.config import get_settings


@pytest.fixture(autouse=True)
def compose(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACTION_MODE", "compose")
    monkeypatch.setenv("ACTION_SERVICES", "api,refiner,collector,price-svc")
    get_settings.cache_clear()


# ① 장애 보고서 ──────────────────────────────────────────────────────


def test_incident_timeline_and_report_without_ai() -> None:
    iid = incidents.open_incident("watch", "🔴 백엔드", ["백엔드 응답 없음: api"], None)
    assert incidents.open_incident("watch", "다시", [], None) == iid  # 같은 key 는 하나
    incidents.link_thread("watch", "111.222")
    incidents.event_by_thread("111.222", "조치", "U1 실행: api 재시작")
    inc = incidents.close("watch", "✅ 정상 복구 — 백엔드")
    assert inc and [e["kind"] for e in inc["events"]] == ["감지", "조치", "복구"]
    md, path = asyncio.run(incidents.report(inc))
    assert "# 장애 보고서" in md and "U1 실행: api 재시작" in md and "백엔드 응답 없음" in md
    assert path and path.endswith(f"incidents/{iid}.md")
    assert "📝 *장애 보고서" in incidents.slack_text(md)
    assert incidents.recent()[0]["id"] == iid


# ② 로그 가리기 ──────────────────────────────────────────────────────


def test_log_mask_and_pick() -> None:
    text = "\n".join(
        [
            "INFO 요청 처리 완료",
            "2026-12-09 ERROR db 연결 실패 host=10.4.2.11 user=kim@example.com password=hunter2",
            "2026-12-09 ERROR db 연결 실패 host=10.4.2.12 user=lee@example.com password=x",
            "WARN Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789 timeout",
            "Traceback (most recent call last):",
        ]
    )
    picked = logs.pick_errors(text, 30)
    joined = "\n".join(picked)
    assert "INFO" not in joined  # 오류 줄만
    for secret in ("10.4.2.11", "kim@example.com", "hunter2", "abcdefghijklmnop"):
        assert secret not in joined
    assert "(×2)" in joined  # 같은 오류는 합친다
    assert picked[-1].startswith("Traceback")


def test_log_collect_skips_off_mode_and_db(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(logs, "_read", lambda svc, since: "ERROR boom")
    assert "ERROR boom" in asyncio.run(logs.collect(["api", "mariadb"]))
    assert "mariadb" not in asyncio.run(logs.collect(["mariadb"]))  # 허용 목록 밖은 안 읽음
    monkeypatch.setenv("ACTION_MODE", "off")
    get_settings.cache_clear()
    assert asyncio.run(logs.collect(["api"])) == ""


# ③ 데이터 파이프라인 ─────────────────────────────────────────────────


def _fake_prom(values: dict[str, list[dict]]):  # noqa: ANN202
    async def instant(_client, query: str) -> list[dict]:  # noqa: ANN001
        for key, result in values.items():
            if key in query:
                return result
        return []

    return instant


def _t(topic: str, v: float) -> dict:
    return {"metric": {"topic": topic}, "value": [0, str(v)]}


def test_pipeline_detects_stop_drop_and_refine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pipeline.prom,
        "instant",
        _fake_prom(
            {
                "offset 1d": [_t("raw.price", 500), _t("raw.console", 300), _t("raw.igdb", 3)],
                'topic!="refined.unmatched"': [_t("", 0)],  # 이 줄이 먼저 (아래와 겹침)
                'topic="refined.unmatched"': [_t("", 10)],
                'raw\\\\..+"}[1h]))': [_t("raw.price", 0), _t("raw.console", 20)],
            }
        ),
    )
    found = asyncio.run(pipeline.kafka_checks())
    keys = {a.key: a for a in found}
    assert keys["collect-stop:raw.price"].level == "crit"
    assert keys["collect-drop:raw.console"].level == "warn"
    assert "collect-stop:raw.igdb" not in keys  # 어제도 거의 없던 토픽은 비교 안 함
    assert "refine-stop" in keys
    assert any(p.target == "collector" for p in keys["collect-stop:raw.price"].proposals)
    # 같은 이상은 6시간 안에 다시 알리지 않는다
    assert len(pipeline.new_only(found)) == len(found)
    assert pipeline.new_only(found) == []
    text, blocks = pipeline.render(found, None)
    assert "🔴 데이터 파이프라인 이상" in text and blocks[0]["type"] == "header"


def test_pipeline_no_exporter_is_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail(*_a):  # noqa: ANN002, ANN202
        raise RuntimeError("no prometheus")

    monkeypatch.setattr(pipeline.prom, "instant", fail)
    assert asyncio.run(pipeline.kafka_checks()) == []


# ④ 질문 응답 ────────────────────────────────────────────────────────


def test_qa_only_runs_catalog_queries() -> None:
    assert qa.build_query("rm -rf", "now", 0) is None
    assert qa.build_query("cpu", "now", 0) == qa.QUERIES["cpu"][1]
    q = qa.build_query("latency_p95", "1h", 12)
    assert q.startswith("max_over_time((") and q.endswith("[1h:5m] offset 12h)")


def test_qa_without_ai_answers_with_status(monkeypatch: pytest.MonkeyPatch) -> None:
    from ai_monitor import diagnose

    async def fake_run() -> diagnose.Diagnosis:
        return diagnose.Diagnosis(resources=[diagnose.Item("CPU", diagnose.OK, "최대 20%")])

    monkeypatch.setattr(diagnose, "run", fake_run)
    out = asyncio.run(qa.answer("<@U123> 지금 괜찮아?"))
    assert "AI 없이" in out and "CPU" in out


def test_qa_daily_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QA_DAILY_LIMIT", "0")
    get_settings.cache_clear()
    assert "한도" in asyncio.run(qa.answer("질문"))


# ⑤ 배포 전후 · ⑥ 용량 ───────────────────────────────────────────────


def test_deploy_compare_formatting(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_value(_client, query: str) -> float:  # noqa: ANN001
        return 0.2 if "offset" in query else 0.5

    monkeypatch.setattr(ops, "_value", fake_value)
    text, blocks, proposals = asyncio.run(ops.deploy_report("price-svc", "abc123"))
    assert "배포 확인 price-svc abc123" in text and "▲150%" in text
    assert proposals == []  # AI 판단 없으면 버튼 없음
    q = ops.compare_queries("price-svc", 10)["p95 응답 시간(초)"]
    assert 'service=~"price|price-svc"' in q
    item = ops.record_deploy("price-svc", "abc123")
    assert item["service"] == "price-svc"


def test_capacity_report_without_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    async def instant(_client, query: str) -> list[dict]:  # noqa: ANN001
        if "deriv" in query:
            return [{"metric": {"instance": "data2"}, "value": [0, "12"]}]
        return [{"metric": {"instance": "data2"}, "value": [0, "0.7"]}]

    monkeypatch.setattr(ops.prom, "instant", instant)
    text, blocks = asyncio.run(ops.capacity_report())
    assert "data2 12일" in text and "주간 용량 보고" in blocks[0]["text"]["text"]


def test_qa_format_readable() -> None:
    r = [
        {"metric": {"container_label_com_docker_compose_service": "api"}, "value": [0, "1.267e9"]},
        {"metric": {}, "value": [0, "5e8"]},
    ]
    out = qa._fmt(r, "컨테이너별 메모리(바이트) 상위")
    assert "api: 1.27GB" in out and "전체: 500MB" in out
    assert "75.0%" in qa._fmt(
        [{"metric": {"instance": "dev-vm"}, "value": [0, "0.75"]}], "CPU 사용률"
    )


def test_incident_board_rows() -> None:
    incidents.open_incident(
        "watch", "🔴 겜누리 이상 감지 — 백엔드", ["백엔드 응답 없음: api"], None
    )
    rows = incidents.board()
    assert rows[0]["state"] == "처리 중" and rows[0]["service"] == "백엔드"
    assert rows[0]["title"].startswith("백엔드 응답 없음") and rows[0]["ago"].endswith("전")
    incidents.close("watch", "복구")
    assert incidents.board()[0]["state"] == "처리 완료"


def test_logs_from_loki(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOKI_URL", "http://loki:3100")
    monkeypatch.setenv("ACTION_MODE", "off")  # Loki 가 있으면 조치 모드와 상관없이 읽는다
    get_settings.cache_clear()

    async def fake(svc: str, since: int) -> str:
        return "ERROR db down password=[가림]"

    monkeypatch.setattr(logs, "_read_loki", fake)
    monkeypatch.setenv("ACTION_SERVICES", "api")
    get_settings.cache_clear()
    assert "ERROR db down" in asyncio.run(logs.collect(["api"]))


def test_incident_board_alert_title() -> None:
    incidents.open_incident("alert:fp1", "⚠️ 경보 ErrorLogSpike ×2 · 주의 필요 — 백엔드", [], None)
    row = incidents.board()[0]
    assert row["service"] == "에러 로그 급증" and row["title"] == "주의 필요 — 백엔드"


def test_board_alert_target_korean_and_no_ok_text() -> None:
    from ai_monitor import incidents

    ok = {"title": "⚠️ 경보 ErrorLogSpike · 정상 작동 중", "findings": ["정상 작동 중"]}
    assert incidents._target(ok) == "에러 로그 급증"
    assert "정상 작동 중" not in incidents._content(ok)
    with_summary = {"title": "⚠️ 경보 ContainerCrashLog · x", "findings": ["api 비정상 종료"]}
    assert incidents._target(with_summary) == "비정상 종료 로그"
    assert incidents._content(with_summary) == "api 비정상 종료"
    assert incidents._target({"title": "⚠️ 경보 NewAlert · y"}) == "NewAlert"
