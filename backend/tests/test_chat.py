"""챗봇: 게임 찾기, 자료만 보여 주기, 저장한 답 재사용."""

from datetime import datetime

import httpx
import pytest
from app.core.config import BackendSettings
from app.core.errors import ApiError, unavailable
from app.db.models import PriceHistory
from app.services import chat
from sqlalchemy.orm import Session

from tests.conftest import seed


class FakeValkey(dict):
    def set(self, key, value, ex=None):
        self[key] = value

    def incr(self, key):
        self[key] = int(self.get(key, 0)) + 1
        return self[key]

    def expire(self, key, seconds):
        pass


@pytest.fixture
def fake(monkeypatch):
    store, calls = FakeValkey(), []
    monkeypatch.setattr(chat, "get_valkey", lambda: store)
    monkeypatch.setattr("app.services.prices.get_valkey", lambda: store)
    monkeypatch.setattr(chat, "_ask_ai", lambda q, d, s, c="": calls.append(q) or "답")
    monkeypatch.setattr(chat, "_interpret", lambda q, s, c="": None)  # 실제 AI를 부르지 않는다
    return calls


def _settings(key: str) -> BackendSettings:
    return BackendSettings(gemini_api_key=key, ai_model="m" if key else "")


def test_unknown_game_does_not_call_ai(env, fake) -> None:
    with Session(env[1]) as db:
        assert chat.ask(db, "없는게임 얼마야", _settings("k")).source == "none"
    assert fake == []


def test_same_question_reuses_answer(env, fake) -> None:
    with Session(env[1]) as db:
        first = chat.ask(db, "엘든 링 가격 알려줘", _settings("k"))
        second = chat.ask(db, "엘든링 가격 알려줘?", _settings("k"))
    assert (first.source, second.source, first.game_id) == ("ai", "cache", 119133)
    assert len(fake) == 1


def test_without_key_shows_data(env, fake) -> None:
    with Session(env[1]) as db:
        out = chat.ask(db, "Elden Ring 사양", _settings(""))
    assert out.source == "data"
    assert "[가격]" in out.reply


def test_api(env, fake) -> None:
    assert env[0].post("/api/chat", json={"message": ""}).status_code in (400, 422)
    out = env[0].post("/api/chat", json={"message": "zzz", "history": []})
    assert out.json()["source"] == "none"
    assert out.json()["reply"]


def test_long_history_turn_is_clipped_not_rejected(env, fake) -> None:
    history = [{"role": "assistant", "content": "가" * 9000}]
    out = env[0].post("/api/chat", json={"message": "zzz", "history": history})
    assert out.status_code == 200


@pytest.mark.parametrize(("status", "level"), [(401, "ERROR"), (404, "ERROR"), (503, "WARNING")])
def test_config_errors_are_logged_as_error(monkeypatch, caplog, status, level) -> None:
    request = httpx.Request("POST", "https://example.invalid")
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(status, request=request))
    monkeypatch.setattr(chat.time, "sleep", lambda s: None)
    with pytest.raises(ApiError):
        chat._gemini("s", "u", _settings("k"))
    assert caplog.records[-1].levelname == level


def test_collect_max_discount_and_prediction(env) -> None:
    rows = [(1, 0), (2, 50), (3, 0), (4, 30)]
    with seed(env[1]) as s:
        s.add_all(
            PriceHistory(
                game_id=119133,
                store="steam",
                edition="digital",
                platform="PC",
                item_condition="new",
                price_krw=1000 - pct,
                discount_pct=pct,
                collected_at=datetime(2026, month, 1),
            )
            for month, pct in rows
        )
    with Session(env[1]) as db:
        data = chat.collect(db, 119133)
    assert [(m["discount_pct"], m["date"]) for m in data["max_discounts"]] == [(50, "2026-02-01")]
    assert data["prediction"]["next_sale_window"]
    assert data["timing"]["reason"]


def test_short_alias_needs_whole_word() -> None:
    assert not chat._mentions("Grand Theft Auto 얼마야", "EFT")
    assert chat._mentions("EFT 얼마야", "EFT")
    assert chat._mentions("bg3할인", "BG3")


def test_ai_failure_shows_plain_data(env, fake, monkeypatch) -> None:
    def broken(q, d, s, c=""):
        raise unavailable("AI 실패")

    monkeypatch.setattr(chat, "_ask_ai", broken)
    with Session(env[1]) as db:
        out = chat.ask(db, "Elden Ring 사양", _settings("k"))
    assert (out.source, "[가격]" in out.reply) == ("data", True)
    assert out.reply.startswith(chat.AI_FAILED_NOTICE)


def test_waits_for_retry_after_but_not_too_long() -> None:
    def reply(status, retry_after=None):
        headers = {"retry-after": retry_after} if retry_after else {}
        return httpx.Response(status, headers=headers)

    assert chat._wait_seconds(reply(429, "4"), patient=True) == 4
    assert chat._wait_seconds(reply(429, "7"), patient=True) == chat.RATE_WAIT_MAX == 5
    assert chat._wait_seconds(reply(429, "300"), patient=True) == chat.RATE_WAIT_MAX
    assert chat._wait_seconds(reply(429), patient=True) == chat.RATE_WAIT_DEFAULT
    assert chat._wait_seconds(reply(429, "7"), patient=False) == 1.5
    assert chat._wait_seconds(reply(503), patient=True) == 1.5


def test_predicted_prices_apply_discount_range_to_pc_regular() -> None:
    prediction = {"discount_pct_range": {"low": 30, "high": 40}, "median_discount_pct": 35}
    items = [
        {"platform": "PS5", "item_condition": "new", "regular_krw": 99000},
        {"platform": "PC", "item_condition": "new", "regular_krw": 50000},
    ]
    assert chat.predicted_prices(prediction, items) == {
        "basis_regular_krw": 50000,
        "lowest_krw": 30000,
        "highest_krw": 35000,
        "median_krw": 32500,
    }
    assert chat.predicted_prices({**prediction, "discount_pct_range": None}, items) is None
    assert chat.predicted_prices(prediction, items[:1]) is None


def _gemini_env(monkeypatch, statuses, clock):
    """httpx.post가 statuses를 차례로 돌려주고, 가짜 시계(clock)가 sleep·호출 시간만큼 흐른다."""
    calls: list[float] = []

    def post(url, json, headers, timeout):
        calls.append(timeout)
        clock[0] += 1.0  # 호출 하나에 1초
        status = statuses.pop(0)
        body = {"candidates": [{"content": {"parts": [{"text": "답"}]}}]} if status == 200 else {}
        return httpx.Response(
            status,
            json=body,
            headers={"retry-after": "30"},
            request=httpx.Request("POST", "http://x"),
        )

    monkeypatch.setattr(chat.httpx, "post", post)
    monkeypatch.setattr(chat.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(chat.time, "sleep", lambda sec: clock.__setitem__(0, clock[0] + sec))
    return calls


def test_gemini_waits_at_most_five_seconds_per_retry(monkeypatch) -> None:
    clock = [0.0]
    calls = _gemini_env(monkeypatch, [429, 200], clock)
    chat._deadline.set(100.0)
    assert chat._gemini("s", "u", BackendSettings(gemini_api_key="k", ai_model="m")) == "답"
    assert len(calls) == 2 and clock[0] == 1 + chat.RATE_WAIT_MAX + 1  # 호출1 + 대기5 + 호출1


def test_gemini_gives_up_when_total_deadline_is_near(monkeypatch) -> None:
    clock = [0.0]
    calls = _gemini_env(monkeypatch, [429, 429, 200], clock)
    chat._deadline.set(8.0)  # 호출1 + 대기5 + 호출1 = 7초 → 남은 1초라 세 번째는 부르지 않는다
    with pytest.raises(chat.ApiError) as exc:
        chat._gemini("s", "u", BackendSettings(gemini_api_key="k", ai_model="m"))
    assert exc.value.status_code == 503
    assert len(calls) == 2 and clock[0] <= 10.0


def test_ask_sets_total_deadline(monkeypatch, env, fake) -> None:
    monkeypatch.setattr(chat.time, "monotonic", lambda: 50.0)
    with Session(env[1]) as db:
        chat.ask(db, "안녕", _settings(""))
    assert chat._deadline.get() == 50.0 + chat.TOTAL_DEADLINE == 60.0
