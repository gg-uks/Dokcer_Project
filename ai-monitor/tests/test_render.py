from ai_monitor.main import render
from ai_monitor.prom import queries_for_alert


def test_render_without_ai_shows_fallback() -> None:
    a = {
        "status": "firing",
        "labels": {"alertname": "KafkaBrokerDown", "severity": "critical"},
        "annotations": {"summary": "브로커 2대"},
    }
    text = render(a, {"Kafka 살아 있는 브로커": "2"}, None)
    assert "KafkaBrokerDown" in text and "AI 해석 없음" in text and "브로커=2" in text


def test_render_with_ai() -> None:
    a = {"status": "firing", "labels": {"alertname": "X", "severity": "warning"}, "annotations": {}}
    ai = {
        "severity_ko": "주의",
        "cause": "원인",
        "impact": "영향",
        "checks": ["c1"],
        "actions": ["a1"],
    }
    text = render(a, {}, ai)
    assert "AI 판단" in text and "`c1`" in text and "a1" in text


def test_queries_for_connect_alert() -> None:
    q = queries_for_alert({"alertname": "KafkaConnectTaskFailed", "connector": "jdbc-sink-games"})
    assert any("jdbc-sink-games" in v for v in q.values())


def test_alerts_rejects_empty_body() -> None:
    from ai_monitor.main import app
    from fastapi.testclient import TestClient

    r = TestClient(app).post("/alerts", content=b"")
    assert r.status_code == 400


def test_render_drops_placeholders_and_empty_metrics() -> None:
    a = {"status": "firing", "labels": {"alertname": "X", "severity": "warning"}, "annotations": {}}
    ai = {
        "cause": "원인",
        "impact": "영향",
        "checks": ["확인 필요"],
        "actions": ["a1", "확인 필요"],
    }
    text = render(a, {"Kafka 살아 있는 브로커": "값 없음", "요청": "전체: 3"}, ai)
    assert "*확인*" not in text and "확인 필요" not in text and "a1" in text
    assert "Kafka" not in text and "요청=전체: 3" in text


def test_request_queries_exclude_scrape_and_health() -> None:
    from ai_monitor.prom import BASE_QUERIES

    q = BASE_QUERIES["Backend 5분 5xx 비율"]
    assert "/metrics" in q and "or vector(0)" in q
